from __future__ import annotations

import io
import base64
import datetime as dt
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
import urllib.error
import zipfile
from unittest.mock import patch
from types import SimpleNamespace

from gitron.core import (GITronError, commits, connect, create_project, dependency_groups,
                         delete_project, export_plan, extract_archive, import_plan_json, move_commit_day,
                         project, set_project_state, simple_pdf, update_commit)
from gitron.worker import _materialize, _repo_for, git, run_due, verify_remote
from gitron.auth import environment as auth_environment
from gitron.llm import OpenAIPlanner, ProviderPlanner, SUMMARY_SCHEMA, ast_manifest
from gitron.__main__ import activate_project, install_desktop_launcher, install_timer
from gitron.web import Handler, dashboard, project_page
from gitron.workflow import extract_workflow
from gitron.core import verify_git_replay
from gitron.semantics import align_profiles, build_profiles, offline_message
from gitron.calendar import calendar_days, session_times
from gitron.syntax import script_snapshots


def archive(files: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return output.getvalue()


def workflow() -> bytes:
    return simple_pdf(["1. Project setup", "2. Core implementation", "3. Integration tests"])


class GITronTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env = patch.dict(os.environ, {"GITRON_DATA_DIR": self.temp.name,
                                   "GIT_AUTHOR_NAME": "GITron Test", "GIT_AUTHOR_EMAIL": "test@example.com",
                                   "GIT_COMMITTER_NAME": "GITron Test", "GIT_COMMITTER_EMAIL": "test@example.com"})
        env.start()
        self.addCleanup(env.stop)

    def test_archive_rejects_traversal_and_skips_secrets(self) -> None:
        with self.assertRaises(GITronError):
            extract_archive(archive({"../escape.txt": b"bad"}), pathlib.Path(self.temp.name) / "bad")
        files, skipped, executable = extract_archive(archive({"app.py": b"print(1)\n", ".env": b"SECRET=yes"}),
                                                     pathlib.Path(self.temp.name) / "good")
        self.assertEqual(files, {"app.py": b"print(1)\n"})
        self.assertEqual(skipped, [".env"])
        self.assertEqual(executable, set())
        accepted, _, _ = extract_archive(archive({".env.example": b"TOKEN=replace-me\n"}),
                                         pathlib.Path(self.temp.name) / "template")
        self.assertIn(".env.example", accepted)
        with self.assertRaisesRegex(GITronError, "Potential credential"):
            extract_archive(archive({"config.txt": b"token=ghp_" + b"A" * 25}),
                            pathlib.Path(self.temp.name) / "secret")
        with patch("gitron.core.MAX_EXPANDED", 16):
            kept, ignored, _ = extract_archive(
                archive({"node_modules/large.js": b"x" * 1000, "app.py": b"print(1)\n"}),
                pathlib.Path(self.temp.name) / "vendor")
        self.assertEqual(kept, {"app.py": b"print(1)\n"})
        self.assertEqual(ignored, ["node_modules/large.js"])
        with patch("gitron.core.MAX_SINGLE_FILE", 8), self.assertRaisesRegex(GITronError, "100 MiB"):
            extract_archive(archive({"large.bin": b"x" * 9}),
                            pathlib.Path(self.temp.name) / "oversize")

    def test_cycle_is_single_group(self) -> None:
        files = {"a.py": b"import b\n", "b.py": b"import a\n", "main.py": b"import a\n"}
        groups, cycles = dependency_groups(files)
        self.assertEqual(groups[0], ["a.py", "b.py"])
        self.assertEqual(groups[1], ["main.py"])
        self.assertEqual(len(cycles), 1)

    def test_multiline_typescript_import_and_path_alias(self) -> None:
        files = {"tsconfig.json": b'{"compilerOptions":{"baseUrl":".","paths":{"@/*":["src/*"]}}}',
                 "src/util.ts": b"export const answer = 42;\n",
                 "src/app.ts": b"import {\n answer\n} from '@/util';\nconsole.log(answer);\n"}
        groups, _ = dependency_groups(files)
        positions = {name: index for index, group in enumerate(groups) for name in group}
        self.assertLess(positions["src/util.ts"], positions["src/app.ts"])

    def test_typescript_slice_keeps_filename_for_syntax_check(self) -> None:
        content = b"".join(f"const value{i} = {i};\n".encode() for i in range(6))
        nodes = []
        offset = 0
        for i in range(6):
            line = f"const value{i} = {i};\n".encode()
            symbol = SimpleNamespace(start_byte=offset + 6, end_byte=offset + 12)
            nodes.append(SimpleNamespace(type="lexical_declaration", end_byte=offset + len(line),
                                         named_children=[], child_by_field_name=lambda _field, s=symbol: s))
            offset += len(line)

        def parse(filename: str, _source: bytes):
            self.assertEqual(filename, "example.ts")
            return SimpleNamespace(root_node=SimpleNamespace(has_error=False, named_children=nodes))

        with patch("gitron.syntax.parse_tree", side_effect=parse):
            snapshots = script_snapshots("example.ts", content, minimum_lines=0)
        self.assertEqual(len(snapshots), 2)
        self.assertTrue(all(snapshot != content for snapshot in snapshots))

    def test_tree_sitter_slicing_and_replay_gate_cover_go(self) -> None:
        content = b"package demo\n" + b"".join(f"func step{i}() {{}}\n".encode() for i in range(6))
        nodes = []
        offset = len(b"package demo\n")
        for i in range(6):
            line = f"func step{i}() {{}}\n".encode()
            symbol = SimpleNamespace(start_byte=offset + 5, end_byte=offset + 10)
            nodes.append(SimpleNamespace(type="function_declaration", end_byte=offset + len(line),
                                         named_children=[], child_by_field_name=lambda _field, s=symbol: s))
            offset += len(line)

        def parsed(_filename: str, _source: bytes):
            return SimpleNamespace(root_node=SimpleNamespace(has_error=False, named_children=nodes))

        with patch("gitron.syntax.parse_tree", side_effect=parsed):
            self.assertEqual(len(script_snapshots("module.go", content, minimum_lines=0)), 2)

        root = pathlib.Path(self.temp.name) / "go-replay"
        (root / "blobs").mkdir(parents=True)
        partial = b"package demo\nfunc broken( {\n"
        digest = hashlib.sha256(partial).hexdigest()
        (root / "blobs" / digest).write_bytes(partial)
        steps = [("Core", [{"path": "module.go", "type": "WRITE-PARTIAL", "blob": digest,
                            "executable": False}], "feat(module): scaffold parser")]
        invalid = SimpleNamespace(root_node=SimpleNamespace(has_error=True))
        with patch("gitron.syntax.parse_tree", return_value=invalid), \
                self.assertRaisesRegex(GITronError, "Invalid intermediate script syntax"):
            verify_git_replay(root, steps, {"module.go": content}, set())

    def test_pdf_merges_bookmarks_with_typographic_subheadings(self) -> None:
        pages = [[("1. Setup", 18, True),
                  ("Create the configuration and environment templates.", 10, False),
                  ("1.1 Database schema", 15, True),
                  ("Define OrderRecord and the orders table before API routes.", 10, False),
                  ("2. API integration", 18, True),
                  ("Expose /api/v1/orders through the OrderController.", 10, False)]]
        with patch("gitron.workflow._pages", return_value=(pages, [(1, "1. Setup", 1),
                                                                 (1, "2. API integration", 1)], [])):
            sections, _warnings = extract_workflow(b"%PDF-test")
        self.assertEqual([section["title"] for section in sections],
                         ["1. Setup", "Database schema", "2. API integration"])
        self.assertEqual(sections[1]["hierarchy_level"], 2)
        self.assertIn("OrderRecord", sections[1]["body_text"])
        self.assertAlmostEqual(sum(section["effort_weight"] for section in sections), 1)

    def test_pymupdf_path_keeps_prose_and_markdown_tables(self) -> None:
        def line(value, size, bold=False):
            return {"spans": [{"text": value, "size": size,
                               "font": "Demo-Bold" if bold else "Demo-Regular"}]}

        class FakePage:
            def get_text(self, mode, **_kwargs):
                self.assert_mode(mode)
                return {"blocks": [{"lines": [line("1. Setup", 18, True),
                                               line("Configure the application and database.", 10),
                                               line("1.1 Data model", 15, True),
                                               line("Create OrderRecord records in the orders table.", 10)]}]}

            @staticmethod
            def assert_mode(mode):
                if mode != "dict":
                    raise AssertionError(mode)

            def find_tables(self):
                return SimpleNamespace(tables=[SimpleNamespace(extract=lambda: [
                    ["Table", "Purpose"], ["orders", "Store OrderRecord rows"]])])

        class FakeDocument:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def get_toc(self):
                return [(1, "1. Setup", 1)]

            def __iter__(self):
                return iter([FakePage()])

        with patch.dict(sys.modules, {"pymupdf": SimpleNamespace(open=lambda **_kwargs: FakeDocument())}):
            sections, _warnings = extract_workflow(b"%PDF-mock")
        self.assertEqual([section["title"] for section in sections], ["1. Setup", "Data model"])
        self.assertIn("OrderRecord records", sections[1]["body_text"])
        self.assertIn("| orders | Store OrderRecord rows |", sections[1]["body_text"])

    def test_pdf_summary_selects_architectural_actions_from_body(self) -> None:
        pdf = simple_pdf(["1. Checkout workflow", "This chapter introduces the product.",
                          "First create OrderRecord and validate inventory reservations.",
                          "Then expose /api/orders and store completed checkout events."])
        sections, _warnings = extract_workflow(pdf)
        summary = sections[0]["architectural_summary"]
        self.assertIn("OrderRecord", summary)
        self.assertIn("/api/orders", summary)

    def test_draft_edits_and_json_import_keep_subject_and_window_rules(self) -> None:
        pid = create_project("Window rules", archive({"orders.py": b"def reserve():\n    return 1\n",
                                                      "README.md": b"# Orders\n"}), workflow(),
                             "2026-10-19", 4, "Asia/Kolkata", planner="offline",
                             weekday_window="08:00-09:30")
        with connect() as db:
            rows = commits(db, pid)
            with self.assertRaisesRegex(GITronError, "Conventional Commit"):
                update_commit(db, pid, rows[0]["id"], message="update code")
            with self.assertRaisesRegex(GITronError, "already appears"):
                update_commit(db, pid, rows[0]["id"], message=rows[1]["message"])
            with self.assertRaisesRegex(GITronError, "coding window"):
                update_commit(db, pid, rows[0]["id"], scheduled_at="2026-10-19T19:00:00+05:30")
            move_commit_day(db, pid, rows[0]["id"], 1)
            moved = next(row for row in commits(db, pid) if row["id"] == rows[0]["id"])
            self.assertLess(dt.datetime.fromisoformat(moved["scheduled_at"]).hour, 10)
            blueprint = json.loads(export_plan(db, pid, "json")[0])
        blueprint["commits"][0]["message"] = "update code"
        with self.assertRaisesRegex(GITronError, "Invalid imported phase or commit message"):
            import_plan_json(json.dumps(blueprint).encode())

    def test_json_import_rejects_cross_language_dependency_inversion(self) -> None:
        files = {"pkg/model/model.go": b"package model\ntype Order struct { ID string }\n",
                 "cmd/main.go": b'package main\nimport "example/pkg/model"\nfunc main() {}\n'}
        pid = create_project("Go service", archive(files), workflow(), "2026-10-19", 4,
                             "Asia/Kolkata", planner="offline")
        with connect() as db:
            blueprint = json.loads(export_plan(db, pid, "json")[0])
        rows = blueprint["commits"]
        self.assertEqual(len(rows), 2)
        rows[0]["actions"], rows[1]["actions"] = rows[1]["actions"], rows[0]["actions"]
        with self.assertRaisesRegex(GITronError, "before an imported dependency"):
            import_plan_json(json.dumps(blueprint).encode())

    def test_pyproject_manifest_grows_from_valid_minimal_toml(self) -> None:
        source = (b'[project]\nname = "checkout"\nversion = "0.1.0"\n'
                  b'requires-python = ">=3.11"\ndependencies = ["fastapi"]\n'
                  b'[tool.pytest.ini_options]\naddopts = "-q"\n')
        pid = create_project("Checkout manifest", archive({"pyproject.toml": source}), workflow(),
                             "2026-10-19", 1, "Asia/Kolkata", planner="offline")
        with connect() as db:
            rows = commits(db, pid)
        self.assertEqual([row["actions"][0]["type"] for row in rows], ["WRITE-PARTIAL", "CREATE-FULL"])
        blobs = pathlib.Path(self.temp.name) / "projects" / pid / "blobs"
        self.assertEqual(tomllib.loads((blobs / rows[0]["actions"][0]["blob"]).read_text())["project"]["name"],
                         "checkout")
        self.assertEqual((blobs / rows[1]["actions"][0]["blob"]).read_bytes(), source)

    def test_cross_language_profiles_order_internal_imports(self) -> None:
        files = {
            "pkg/model/model.go": b"package model\ntype Order struct { ID string }\n",
            "cmd/main.go": b'package main\nimport "example/pkg/model"\nfunc main() {}\n',
            "src/parser.rs": b"pub fn parse_order() {}\n",
            "src/main.rs": b"mod parser;\nfn main() { parser::parse_order(); }\n",
            "src/com/demo/Order.java": b"package com.demo; public class Order {}\n",
            "src/com/demo/App.java": b"package com.demo;\nimport com.demo.Order;\npublic class App {}\n",
        }
        profiles = build_profiles(files, set())
        self.assertIn("pkg/model/model.go", profiles["cmd/main.go"]["internal_dependencies"])
        self.assertIn("src/parser.rs", profiles["src/main.rs"]["internal_dependencies"])
        self.assertIn("src/com/demo/Order.java", profiles["src/com/demo/App.java"]["internal_dependencies"])
        groups, _ = dependency_groups(files, profiles)
        positions = {name: index for index, group in enumerate(groups) for name in group}
        for source, dependent in (("pkg/model/model.go", "cmd/main.go"),
                                  ("src/parser.rs", "src/main.rs"),
                                  ("src/com/demo/Order.java", "src/com/demo/App.java")):
            self.assertLess(positions[source], positions[dependent])

    def test_same_day_order_executable_mode_and_python_slice(self) -> None:
        output = io.BytesIO()
        long_module = ("# module\n" * 90 + "\n".join(f"def function_{i}():\n    return {i}\n" for i in range(4))).encode()
        with zipfile.ZipFile(output, "w") as zf:
            script = zipfile.ZipInfo("run.sh")
            script.create_system = 3
            script.external_attr = 0o100755 << 16
            zf.writestr(script, b"#!/bin/sh\necho hello\n")
            zf.writestr("module.py", long_module)
            zf.writestr("README.md", b"Example\n")
        pid = create_project("Modes", output.getvalue(), workflow(), "2099-01-01", 1, "Asia/Kolkata", planner="offline")
        with connect() as db:
            rows = commits(db, pid)
        stamps = [row["scheduled_at"] for row in rows]
        self.assertEqual(stamps, sorted(stamps))
        self.assertTrue(any(action["type"] == "WRITE-PARTIAL" for row in rows for action in row["actions"]))
        self.assertTrue(any(action["path"] == "run.sh" and action["executable"]
                            for row in rows for action in row["actions"]))

    def test_three_stage_python_slicing_and_selected_working_days(self) -> None:
        module = ("# header\n" * 90 + "\n".join(f"def part_{i}():\n    return {i}\n" for i in range(9))).encode()
        pid = create_project("Stages", archive({"module.py": module}), workflow(),
                             "2099-01-01", 14, "Asia/Kolkata", planner="offline", working_days=tuple(range(6)))
        with connect() as db:
            rows = commits(db, pid)
        repeat = create_project("Stages again", archive({"module.py": module}), workflow(),
                                "2099-01-01", 14, "Asia/Kolkata", planner="offline", working_days=tuple(range(6)))
        with connect() as db:
            repeated = commits(db, repeat)
        self.assertEqual([row["actions"][0]["type"] for row in rows],
                         ["WRITE-PARTIAL", "MODIFY", "MODIFY", "CREATE-FULL"])
        self.assertTrue(all(dt.datetime.fromisoformat(row["scheduled_at"]).weekday() != 6 for row in rows))
        self.assertEqual([row["scheduled_at"] for row in rows], [row["scheduled_at"] for row in repeated])

    def test_large_tree_is_grouped_without_losing_files(self) -> None:
        files = {f"asset_{i:02d}.txt": str(i).encode() for i in range(40)}
        pid = create_project("Assets", archive(files), workflow(), "2099-01-01", 1, "Asia/Kolkata", planner="offline")
        with connect() as db:
            rows = commits(db, pid)
        self.assertLessEqual(len(rows), 30)
        self.assertEqual({action["path"] for row in rows for action in row["actions"]}, set(files))

    def test_plan_replay_push_and_exports(self) -> None:
        remote = pathlib.Path(self.temp.name) / "remote.git"
        subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
        source = {"pyproject.toml": b"[project]\nname='sample'\n", "helper.py": b"VALUE = 42\n",
                  "app.py": b"from helper import VALUE\nprint(VALUE)\n", "README.md": b"Sample\n"}
        pid = create_project("Sample", archive(source), workflow(), "2020-01-01", 4, "Asia/Kolkata", str(remote), planner="offline")
        with connect() as db:
            item = project(db, pid)
            rows = commits(db, pid)
            self.assertEqual(item["status"], "DRAFT")
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[0]["actions"][0]["path"], "pyproject.toml")
            self.assertEqual(export_plan(db, pid, "pdf")[0][:8], b"%PDF-1.4")
            blueprint = json.loads(export_plan(db, pid, "json")[0])
            self.assertIn("Reconstructed", blueprint["provenance"])
            for row in blueprint["commits"]:
                for action in row["actions"]:
                    self.assertTrue(base64.b64decode(blueprint["blobs_base64"][action["blob"]]))
            malicious = json.loads(json.dumps(blueprint))
            malicious["commits"][0]["actions"][0]["path"] = ".git/config"
            with self.assertRaisesRegex(GITronError, "filtered path"):
                import_plan_json(json.dumps(malicious).encode())
            imported = import_plan_json(json.dumps(blueprint).encode())
            with connect() as import_db:
                self.assertEqual(project(import_db, imported)["status"], "DRAFT")
                self.assertEqual(len(commits(import_db, imported)), len(rows))
            set_project_state(db, pid, "ACTIVE")
        result = run_due(pid)
        self.assertEqual(len(result), 4)
        with connect() as db:
            self.assertEqual(project(db, pid)["status"], "COMPLETED")
            pushed_rows = commits(db, pid)
            self.assertTrue(all(row["status"] == "PUSHED" and row["catchup"] for row in pushed_rows))
            self.assertEqual(db.execute("SELECT count(*) FROM execution_logs WHERE project_id=?", (pid,)).fetchone()[0], 4)
        checkout = pathlib.Path(self.temp.name) / "checkout"
        subprocess.run(["git", "clone", "--branch", "main", str(remote), str(checkout)], check=True, capture_output=True)
        for name, content in source.items():
            self.assertEqual((checkout / name).read_bytes(), content)
        history = subprocess.run(["git", "-C", str(checkout), "log", "--reverse", "--format=%aI|%cI|%s"],
                                 check=True, capture_output=True, text=True).stdout.strip().splitlines()
        for line, row in zip(history, pushed_rows):
            author, committer, subject = line.split("|", 2)
            self.assertEqual(author, row["scheduled_at"])
            self.assertEqual(author, committer)
            self.assertEqual(subject, row["message"])
            body = subprocess.run(["git", "-C", str(checkout), "show", "-s", "--format=%B", row["sha"]],
                                  check=True, capture_output=True, text=True).stdout.strip()
            self.assertEqual(body, row["message"])
            self.assertNotIn("Reconstructed-from", body)
            self.assertNotIn("Planned-for", body)
        self.assertEqual(run_due(pid), [])

    def test_activation_pushes_due_commit_immediately_and_deletion_stops_plan(self) -> None:
        remote = pathlib.Path(self.temp.name) / "demo-remote.git"
        subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
        pid = create_project("Immediate demo", archive({"app.py": b"print('ready')\n"}), workflow(),
                             "2020-01-01", 1, "Asia/Kolkata", str(remote), planner="offline")
        with patch("gitron.__main__.install_timer") as timer:
            result = activate_project(pid)
        timer.assert_called_once()
        self.assertEqual(result["pushed_now"], 1)
        self.assertEqual(result["status"], "COMPLETED")
        self.assertIsNone(result["error"])
        remote_sha = subprocess.run(["git", "--git-dir", str(remote), "rev-parse", "refs/heads/main"],
                                    check=True, capture_output=True, text=True).stdout.strip()
        with connect() as db:
            self.assertEqual(commits(db, pid)[0]["sha"], remote_sha)
        verification = verify_remote(pid)
        self.assertTrue(verification["matches"])
        self.assertEqual(verification["remote_sha"], remote_sha)
        self.assertEqual(delete_project(pid), "Immediate demo")
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM projects WHERE id=?", (pid,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM commits WHERE project_id=?", (pid,)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM execution_logs WHERE project_id=?", (pid,)).fetchone()[0], 0)
        self.assertFalse((pathlib.Path(self.temp.name) / "projects" / pid).exists())
        self.assertFalse((pathlib.Path(self.temp.name) / "repos" / pid).exists())
        self.assertTrue(remote.is_dir())
        self.assertEqual(subprocess.run(["git", "--git-dir", str(remote), "rev-parse", "refs/heads/main"],
                                        check=True, capture_output=True, text=True).stdout.strip(), remote_sha)

    def test_activation_explains_preexisting_remote_commit_before_starting_timer(self) -> None:
        remote = pathlib.Path(self.temp.name) / "occupied-remote.git"
        outside = pathlib.Path(self.temp.name) / "outside"
        subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
        subprocess.run(["git", "init", "-b", "main", str(outside)], check=True, capture_output=True)
        (outside / ".env.example").write_text("TOKEN=replace-me\n")
        subprocess.run(["git", "-C", str(outside), "add", ".env.example"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(outside), "commit", "-m", "build(env): define configuration"],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", str(outside), "push", str(remote), "main"],
                       check=True, capture_output=True)
        pid = create_project("Occupied remote", archive({"app.py": b"print('ready')\n"}), workflow(),
                             "2020-01-01", 1, "Asia/Kolkata", str(remote), planner="offline")
        with patch("gitron.__main__.install_timer") as timer:
            result = activate_project(pid)
        timer.assert_not_called()
        self.assertEqual(result["status"], "DRAFT")
        self.assertEqual(result["pushed_now"], 0)
        self.assertIn("already has commit", result["error"])
        self.assertIn("empty branch or repository", result["error"])
        with connect() as db:
            self.assertEqual(commits(db, pid)[0]["status"], "PENDING")
        self.assertFalse((pathlib.Path(self.temp.name) / "repos" / pid).exists())

    def test_timer_failure_keeps_draft_and_explains_activation_failure(self) -> None:
        remote = pathlib.Path(self.temp.name) / "demo-remote.git"
        subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
        pid = create_project("Timer failure", archive({"app.py": b"print('ready')\n"}), workflow(),
                             "2020-01-01", 1, "Asia/Kolkata", str(remote), planner="offline")
        with patch("gitron.__main__.install_timer", side_effect=GITronError("Background timer could not start: bus unavailable")):
            with self.assertRaisesRegex(GITronError, "bus unavailable"):
                activate_project(pid)
        with connect() as db:
            self.assertEqual(project(db, pid)["status"], "DRAFT")
            self.assertEqual(commits(db, pid)[0]["status"], "PENDING")

    def test_install_timer_reports_user_bus_error(self) -> None:
        failure = subprocess.CalledProcessError(1, ["systemctl", "--user", "daemon-reload"],
                                                stderr="Failed to connect to user bus")
        with patch.object(pathlib.Path, "home", return_value=pathlib.Path(self.temp.name)), \
             patch("gitron.__main__.subprocess.run", side_effect=failure), \
             self.assertRaisesRegex(GITronError, "Failed to connect to user bus"):
            install_timer()

    def test_delete_active_plan_removes_future_work_without_remote_deletion(self) -> None:
        remote = pathlib.Path(self.temp.name) / "future-remote.git"
        subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
        pid = create_project("Ongoing plan", archive({"main.py": b"print('later')\n"}), workflow(),
                             "2099-01-01", 1, "Asia/Kolkata", str(remote), planner="offline")
        with connect() as db:
            set_project_state(db, pid, "ACTIVE")
        self.assertEqual(delete_project(pid), "Ongoing plan")
        self.assertEqual(run_due(), [])
        self.assertTrue(remote.exists())

    def test_move_rejects_dependency_inversion(self) -> None:
        files = {"helper.py": b"VALUE=1\n", "app.py": b"from helper import VALUE\nprint(VALUE)\n"}
        pid = create_project("Move", archive(files), workflow(), "2099-01-01", 5,
                             "Asia/Kolkata", planner="offline")
        with connect() as db:
            rows = commits(db, pid)
            helper = next(row for row in rows if row["actions"][0]["path"] == "helper.py")
            with self.assertRaisesRegex(GITronError, "dependency"):
                move_commit_day(db, pid, helper["id"], 5)

    def test_external_fast_forward_continues_automatically(self) -> None:
        remote = pathlib.Path(self.temp.name) / "remote.git"
        subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
        pid = create_project("Sample", archive({"one.txt": b"1", "two.txt": b"2"}), workflow(),
                             "2099-01-01", 2, "Asia/Kolkata", str(remote), planner="offline")
        with connect() as db:
            set_project_state(db, pid, "ACTIVE")
        self.assertEqual(len(run_due(pid, force_next=True)), 1)
        other = pathlib.Path(self.temp.name) / "other"
        subprocess.run(["git", "clone", "--branch", "main", str(remote), str(other)], check=True, capture_output=True)
        (other / "outside.txt").write_text("external")
        subprocess.run(["git", "-C", str(other), "add", "outside.txt"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(other), "commit", "-m", "external"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(other), "push"], check=True, capture_output=True)
        self.assertEqual(len(run_due(pid, force_next=True)), 1)
        with connect() as db:
            self.assertEqual(project(db, pid)["status"], "COMPLETED")
        self.assertEqual(subprocess.check_output(["git", "--git-dir", str(remote),
                                                 "show", "main:outside.txt"]), b"external")

    def test_unrecorded_local_commit_recovers_without_trailer(self) -> None:
        remote = pathlib.Path(self.temp.name) / "remote.git"
        subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
        pid = create_project("Recovery", archive({"app.py": b"print('ok')\n"}), workflow(),
                             "2020-01-01", 1, "Asia/Kolkata", str(remote), planner="offline")
        with connect() as db:
            item = project(db, pid)
            row = commits(db, pid)[0]
            set_project_state(db, pid, "ACTIVE")
        repo = _repo_for(item)
        _materialize(repo, pid, row["actions"])
        git("-c", "commit.gpgsign=false", "commit", "-m", row["message"], cwd=repo,
            extra_env={"GIT_AUTHOR_DATE": row["scheduled_at"], "GIT_COMMITTER_DATE": row["scheduled_at"]})
        self.assertEqual(len(run_due(pid)), 1)
        with connect() as db:
            self.assertEqual(commits(db, pid)[0]["status"], "PUSHED")

    def test_web_upload_review_and_export(self) -> None:
        self.assertIn(b"New project", dashboard(Handler.csrf))
        self.assertNotIn(b"<form", dashboard(Handler.csrf))
        self.assertIn(b"Commit plan JSON", dashboard(Handler.csrf, new=True))
        boundary = "gitron-test-boundary"
        fields = {"csrf": Handler.csrf.encode(), "name": b"Web sample", "start_date": b"2020-01-01",
                  "days": b"2", "timezone": b"Asia/Kolkata", "branch": b"main",
                  "archive": archive({"app.py": b"print('ok')\n"}), "workflow": workflow()}
        body = b"".join(b"--" + boundary.encode() + b"\r\nContent-Disposition: form-data; name=\"" +
                        key.encode() + b"\"\r\n\r\n" + value + b"\r\n" for key, value in fields.items())
        body += b"--" + boundary.encode() + b"--\r\n"
        handler = Handler.__new__(Handler)
        handler.headers = {"Content-Type": "multipart/form-data; boundary=" + boundary,
                           "Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        parsed = handler._fields()
        handler._check_csrf(parsed)
        pid = create_project(parsed["name"].decode(), parsed["archive"], parsed["workflow"],
                             parsed["start_date"].decode(), int(parsed["days"]), parsed["timezone"].decode(),
                             planner="offline")
        rendered = project_page(pid, Handler.csrf)
        self.assertIn(b"Web sample", rendered)
        self.assertIn(b"Delete plan", rendered)
        with connect() as db:
            self.assertIn(b"app.py", export_plan(db, pid, "json")[0])

    def test_openai_planning_uses_ast_metadata_and_validates_three_nodes(self) -> None:
        files = {"app.py": b"import os\ndef run(value):\n    return value\n",
                 "README.md": b"Instructions\n"}
        manifest = ast_manifest("app.py", files["app.py"])
        self.assertEqual(manifest["declarations"][0]["name"], "run")
        self.assertNotIn("return value", json.dumps(manifest))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}):
            planner = OpenAIPlanner(model="test-model")
        calls = []

        def fake_request(task, payload, schema):
            calls.append((task, payload, schema))
            indices = [row["group_index"] for row in payload.get("groups", payload.get("summaries", []))]
            if schema["name"] == "ast_summaries":
                return {"summaries": [{"group_index": i, "purpose": "Application logic"} for i in indices]}
            if schema["name"] == "phase_assignments":
                return {"assignments": [{"group_index": i, "phase": "Core implementation"} for i in indices]}
            if schema["name"] == "phase_budgets":
                return {"budgets": [{"group_index": i, "weight": 2} for i in range(len(payload["milestones"]))]}
            return {"commits": [{"group_index": i, "message": f"feat(app-{i}): expose run entry point",
                                 "split_file": False} for i in indices]}

        with patch.object(planner, "_request", side_effect=fake_request):
            recommendations = planner.plan([["app.py"], ["README.md"]], files,
                                           ["Project setup", "Core implementation"], 2)
        self.assertEqual(len(calls), 3)
        self.assertEqual(recommendations[0]["message"], "feat(app-0): expose run entry point")
        self.assertEqual(recommendations[1]["phase"], "Core implementation")
        with patch.object(planner, "_request", side_effect=fake_request):
            self.assertEqual(planner.phase_weights(["Project setup", "Core implementation"], 10, 2), [2, 2])

    def test_openai_request_uses_structured_output_without_storing_key(self) -> None:
        planner = OpenAIPlanner(api_key="test-key", model="test-model")
        response = {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": '{"summaries":[{"group_index":0,"purpose":"entry point"}]}'},
        ]}]}
        with patch("gitron.llm.urllib.request.urlopen", return_value=io.BytesIO(json.dumps(response).encode())) as call:
            value = planner._request("Summarize", {"groups": [{"group_index": 0}]}, SUMMARY_SCHEMA)
        request = call.call_args.args[0]
        body = json.loads(request.data)
        self.assertEqual(body["text"]["format"]["type"], "json_schema")
        self.assertFalse(body["store"])
        self.assertNotIn("test-key", request.data.decode())
        self.assertEqual(value["summaries"][0]["purpose"], "entry point")

    def test_provider_requests_use_matching_api_and_parse_validated_json(self) -> None:
        result = '{"summaries":[{"group_index":0,"purpose":"entry point"}]}'
        responses = {
            "anthropic": {"content": [{"type": "text", "text": result}], "stop_reason": "end_turn"},
            "gemini": {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": result}]}}]},
            "groq": {"choices": [{"finish_reason": "stop", "message": {"content": result}}]},
            "deepseek": {"choices": [{"finish_reason": "stop", "message": {"content": result}}]},
        }
        for provider, response in responses.items():
            with self.subTest(provider=provider):
                planner = ProviderPlanner(provider, api_key="private-test-key", model="test-model")
                with patch("gitron.llm.urllib.request.urlopen",
                           return_value=io.BytesIO(json.dumps(response).encode())) as call:
                    rows = planner._validated_request("Summarize", {"groups": [{"group_index": 0}]},
                                                      SUMMARY_SCHEMA, "summaries", {0})
                request = call.call_args.args[0]
                self.assertEqual(rows[0]["purpose"], "entry point")
                self.assertNotIn("private-test-key", request.data.decode())
                self.assertEqual(json.loads(request.data)["model"] if provider != "gemini" else
                                 request.full_url.split("/models/")[1].split(":")[0], "test-model")
                if provider == "gemini":
                    self.assertEqual(request.headers["X-goog-api-key"], "private-test-key")
                else:
                    self.assertEqual(request.headers["Authorization"], "Bearer private-test-key")

    def test_gemini_flash_uses_bounded_thinking_and_skips_thought_parts(self) -> None:
        planner = ProviderPlanner("gemini", api_key="private-test-key", model="gemini-2.5-flash")
        response = {"candidates": [{"finishReason": "STOP", "content": {"parts": [
            {"text": "internal reasoning", "thought": True},
            {"text": '{"summaries":[{"group_index":0,"purpose":"entry point"}]}'},
        ]}}]}
        with patch("gitron.llm.urllib.request.urlopen",
                   return_value=io.BytesIO(json.dumps(response).encode())) as call:
            self.assertEqual(planner._request("Summarize", {"groups": []}, SUMMARY_SCHEMA)
                             ["summaries"][0]["purpose"], "entry point")
        generation = json.loads(call.call_args.args[0].data)["generationConfig"]
        self.assertEqual(generation["thinkingConfig"], {"thinkingBudget": 1024})
        self.assertEqual(generation["maxOutputTokens"], 16384)
        truncated = {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": []}}]}
        with patch("gitron.llm.urllib.request.urlopen",
                   return_value=io.BytesIO(json.dumps(truncated).encode())):
            with self.assertRaisesRegex(GITronError, "truncated"):
                planner._request("Summarize", {"groups": []}, SUMMARY_SCHEMA)

    def test_failed_gemini_plan_leaves_no_incomplete_project(self) -> None:
        with patch.object(ProviderPlanner, "_request", side_effect=GITronError("Gemini invalid response")):
            with self.assertRaisesRegex(GITronError, "Gemini invalid response"):
                create_project("Gemini attempt", archive({"app.py": b"print(1)\n"}), workflow(),
                               "2026-10-27", 2, "Asia/Kolkata", planner="gemini",
                               api_key="private-test-key", model="gemini-2.5-flash")
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM projects").fetchone()[0], 0)
        self.assertEqual(list((pathlib.Path(self.temp.name) / "projects").iterdir()), [])

    def test_gemini_invalid_subject_uses_local_semantic_fallback(self) -> None:
        def fake_response(_planner, _task, payload, schema):
            self.assertEqual(schema["name"], "combined_recommendations")
            return {"commits": [{"group_index": row["group_index"], "message": "add file",
                                 "phase": payload["milestones"][1], "split_file": False,
                                 "stage_messages": ["update code"], "body": ""}
                                for row in payload["groups"]]}
        files = archive({"orders.py": b"class OrderService:\n    def reserve(self, sku):\n        return bool(sku)\n"})
        with patch.object(ProviderPlanner, "_request", fake_response):
            pid = create_project("Orders", files, workflow(), "2026-10-27", 3,
                                 "Asia/Kolkata", planner="gemini", api_key="private-test-key",
                                 model="gemini-2.5-flash")
        with connect() as db:
            item, rows = project(db, pid), commits(db, pid)
        self.assertTrue(any("Local semantic messages replaced" in warning for warning in item["warnings"]))
        self.assertTrue(all(row["message"].startswith("feat(") for row in rows))

    def test_gemini_uses_one_request_per_six_groups(self) -> None:
        files = {f"module_{index}.py": f"def feature_{index}():\n    return {index}\n".encode()
                 for index in range(15)}
        groups = [[name] for name in files]
        planner = ProviderPlanner("gemini", api_key="private-test-key", model="gemini-2.5-flash")
        sections = [{"effort_weight": 0.25}, {"effort_weight": 0.75}]
        self.assertEqual(planner.phase_weights(["Setup", "Features"], 10, 15, sections=sections), [25, 75])
        def fake_response(_planner, _task, payload, schema):
            self.assertEqual(schema["name"], "combined_recommendations")
            return {"commits": [{"group_index": row["group_index"], "phase": "Features",
                                 "message": f"feat(module-{row['group_index']}): add feature_{row['group_index']}",
                                 "split_file": False, "stage_messages": [], "body": ""}
                                for row in payload["groups"]]}
        with patch.object(ProviderPlanner, "_request", autospec=True, side_effect=fake_response) as request:
            recommendations = planner.plan(groups, files, ["Setup", "Features"], 15)
        self.assertEqual(request.call_count, 3)
        self.assertEqual(len(recommendations), 15)
        self.assertEqual(len({row["message"] for row in recommendations}), 15)

    def test_gemini_retries_temporary_429_and_reports_daily_quota(self) -> None:
        planner = ProviderPlanner("gemini", api_key="private-test-key", model="gemini-2.5-flash")
        response = {"candidates": [{"finishReason": "STOP", "content": {"parts": [
            {"text": '{"summaries":[{"group_index":0,"purpose":"entry point"}]}'},
        ]}}]}
        limited = urllib.error.HTTPError("https://example.invalid", 429, "Too Many Requests",
                                         {"Retry-After": "0"}, io.BytesIO(json.dumps({"error": {
                                             "status": "RESOURCE_EXHAUSTED", "message": "Rate limit exceeded",
                                         }}).encode()))
        with patch("gitron.llm.urllib.request.urlopen",
                   side_effect=[limited, io.BytesIO(json.dumps(response).encode())]) as call, \
             patch("gitron.llm.time.sleep") as sleep, \
             patch("gitron.llm.random.uniform", return_value=0):
            value = planner._request("Summarize", {"groups": []}, SUMMARY_SCHEMA)
        self.assertEqual(value["summaries"][0]["purpose"], "entry point")
        self.assertEqual(call.call_count, 2)
        sleep.assert_called_once_with(0.0)
        limited.close()
        daily = urllib.error.HTTPError("https://example.invalid", 429, "Too Many Requests", {},
                                       io.BytesIO(json.dumps({"error": {"message": "Daily quota exceeded"}}).encode()))
        with patch("gitron.llm.urllib.request.urlopen", side_effect=daily) as call:
            with self.assertRaisesRegex(GITronError, "daily quota"):
                planner._request("Summarize", {"groups": []}, SUMMARY_SCHEMA)
        self.assertEqual(call.call_count, 1)
        daily.close()

    def test_groq_403_shows_provider_reason_without_api_key(self) -> None:
        planner = ProviderPlanner("groq", api_key="private-test-key", model="openai/gpt-oss-120b")
        denied = urllib.error.HTTPError("https://api.groq.com/openai/v1/chat/completions", 403,
                                        "Forbidden", {}, io.BytesIO(json.dumps({"error": {
                                            "message": "Model blocked for project; private-test-key",
                                            "type": "permission_error",
                                        }}).encode()))
        with patch("gitron.llm.urllib.request.urlopen", side_effect=denied):
            with self.assertRaises(GITronError) as caught:
                planner._request("Summarize", {"groups": []}, SUMMARY_SCHEMA)
        self.assertIn("model permissions", str(caught.exception))
        self.assertIn("Model blocked for project", str(caught.exception))
        self.assertNotIn("private-test-key", str(caught.exception))
        denied.close()

    @unittest.skipUnless(os.environ.get("DISPLAY"), "Tk display unavailable")
    def test_desktop_validation_failure_keeps_dialog_reusable(self):
        from gitron.desktop import GITronDesktop
        from gitron.desktop import messagebox
        app = GITronDesktop()
        app.withdraw()
        try:
            app.new_project()
            dialog = app.new_project_dialog
            self.assertIsNone(app.grab_current())
            dialog.fields["source"].set(self.temp.name)
            with patch("gitron.core.verify_and_compile_plan", side_effect=GITronError("Uncovered files")), \
                 patch.object(messagebox, "showerror"):
                dialog._create()
                deadline = time.monotonic() + 3
                while app.busy and time.monotonic() < deadline:
                    app.update()
                    time.sleep(0.01)
            self.assertFalse(app.busy)
            self.assertTrue(dialog.winfo_exists())
            self.assertFalse(dialog.create_button.instate(["disabled"]))
            self.assertIn("Uncovered files", dialog.create_status.get())
            self.assertNotIn("api_key", dialog.fields)
            app.new_project()
            self.assertIs(app.new_project_dialog, dialog)
        finally:
            app.destroy()

    def test_provider_requires_its_own_key_and_model(self) -> None:
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            with self.assertRaisesRegex(GITronError, "ANTHROPIC_API_KEY"):
                ProviderPlanner("anthropic", model="test-model")
        with self.assertRaisesRegex(GITronError, "model ID"):
            ProviderPlanner("groq", api_key="test-key")

    def test_non_openai_provider_connects_to_full_planning_pipeline(self) -> None:
        fake = [{"group_index": 0, "phase": "Core implementation",
                 "message": "feat: add application entry point", "split_file": False}]
        with patch.object(ProviderPlanner, "plan", return_value=fake) as plan, \
             patch.object(ProviderPlanner, "phase_weights", return_value=[1, 1, 1]):
            pid = create_project("Groq plan", archive({"app.py": b"print(1)\n"}), workflow(),
                                 "2099-01-01", 1, "Asia/Kolkata", planner="groq",
                                 api_key="private-test-key", model="test-model")
        plan.assert_called_once()
        with connect() as db:
            self.assertEqual(commits(db, pid)[0]["message"], fake[0]["message"])
            self.assertIn("groq/test-model", " ".join(project(db, pid)["warnings"]))
            self.assertNotIn(b"private-test-key", export_plan(db, pid, "json")[0])

    def test_openai_mode_requires_key_and_uses_model_suggestions(self) -> None:
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            with self.assertRaisesRegex(GITronError, "OPENAI_API_KEY"):
                create_project("Needs key", archive({"app.py": b"print(1)\n"}), workflow(),
                               "2099-01-01", 1, "Asia/Kolkata")
        fake = [{"group_index": 0, "phase": "Core implementation",
                 "message": "feat: add application entry point", "split_file": False}]
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}), \
             patch.object(OpenAIPlanner, "plan", return_value=fake), \
             patch.object(OpenAIPlanner, "phase_weights", return_value=[1, 1, 1]):
            pid = create_project("AI plan", archive({"app.py": b"print(1)\n"}), workflow(),
                                 "2099-01-01", 1, "Asia/Kolkata")
        with connect() as db:
            self.assertEqual(commits(db, pid)[0]["message"], fake[0]["message"])
            self.assertIn("AI planning used", " ".join(project(db, pid)["warnings"]))
            self.assertNotIn(b"test-key", export_plan(db, pid, "json")[0])

    def test_desktop_launcher_is_per_user(self) -> None:
        with patch.object(pathlib.Path, "home", return_value=pathlib.Path(self.temp.name)):
            install_desktop_launcher()
        launcher = pathlib.Path(self.temp.name) / ".local/share/applications/gitron.desktop"
        contents = launcher.read_text()
        self.assertIn("Name=GITron", contents)
        self.assertIn("-I -m gitron desktop", contents)

    def test_timer_and_keyring_askpass_contain_no_token(self) -> None:
        with patch.object(pathlib.Path, "home", return_value=pathlib.Path(self.temp.name)), \
             patch("gitron.__main__.subprocess.run"):
            install_timer()
        timer = (pathlib.Path(self.temp.name) / ".config/systemd/user/gitron.timer").read_text()
        self.assertIn("OnBootSec=20s", timer)
        self.assertIn("OnUnitActiveSec=10m", timer)
        self.assertIn("Persistent=true", timer)
        service = (pathlib.Path(self.temp.name) / ".config/systemd/user/gitron.service").read_text()
        self.assertIn(f'Environment="GITRON_DATA_DIR={self.temp.name}"', service)
        self.assertIn("-I -m gitron worker", service)
        self.assertNotIn("WorkingDirectory=", service)
        with patch("gitron.auth.has_token", return_value=True):
            env = auth_environment("project-id", "https://github.com/owner/repo.git")
        wrapper = pathlib.Path(env["GIT_ASKPASS"]).read_text()
        self.assertNotIn("fake-secret-token", wrapper)
        self.assertNotIn("fake-secret-token", str(env))

    def test_frozen_app_timer_invokes_bundle_directly(self) -> None:
        executable = pathlib.Path(self.temp.name) / "GITron"
        with patch.object(pathlib.Path, "home", return_value=pathlib.Path(self.temp.name)), \
             patch("gitron.__main__.subprocess.run"), \
             patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "executable", str(executable)):
            install_timer()
        service = (pathlib.Path(self.temp.name) / ".config/systemd/user/gitron.service").read_text()
        self.assertIn(f'ExecStart="{executable}" worker', service)
        self.assertNotIn("WorkingDirectory=", service)

    def test_full_pdf_prose_entities_and_code_alignment(self) -> None:
        pdf = simple_pdf([
            "1. Setup and configuration",
            "Define package metadata and environment templates.",
            "2. Order checkout",
            "Build OrderService, inventory reservation and the /api/v1/orders route.",
            "OrderService validates stock, calculates tax, and records ORDER_TABLE rows.",
            "Add retries, idempotency keys, and payment error handling for checkout.",
            "3. Verification",
            "Exercise order checkout with tests and document the service.",
        ])
        sections, warnings = extract_workflow(pdf)
        self.assertEqual(len(sections), 3)
        self.assertIn("inventory reservation", sections[1]["body_text"])
        self.assertIn("/api/v1/orders", sections[1]["technical_entities"])
        self.assertGreater(sections[1]["effort_weight"], sections[0]["effort_weight"])
        self.assertAlmostEqual(sum(section["effort_weight"] for section in sections), 1.0)
        files = {"orders.py": b'''"""Checkout orders and reserve stock."""\n\nclass OrderService:\n    """Reserve inventory for a checkout."""\n    def reserve(self, sku: str) -> bool:\n        """Reserve a stock keeping unit."""\n        return bool(sku)\n\ndef checkout_order():\n    return "/api/v1/orders"\n''',
                 "tests/test_orders.py": b"from orders import OrderService\ndef test_reserve():\n    assert OrderService().reserve('sku')\n"}
        profiles = build_profiles(files, set())
        self.assertEqual(profiles["orders.py"]["module_docstring"], "Checkout orders and reserve stock.")
        self.assertEqual(profiles["orders.py"]["declarations"][1]["signature"], "def reserve(self, sku: str) -> bool")
        self.assertIn("orders.py", profiles["tests/test_orders.py"]["paired_source_or_test"])
        alignment = align_profiles(profiles, sections, [["orders.py"], ["tests/test_orders.py"]])
        self.assertEqual(alignment["orders.py"], sections[1]["phase_id"])
        self.assertEqual(alignment["tests/test_orders.py"], sections[2]["phase_id"])

    def test_short_scanned_pdf_page_uses_ocr_status(self) -> None:
        pdf = simple_pdf(["scan"])
        with patch.dict(sys.modules, {"pymupdf": None}), patch("gitron.workflow._ocr_page", return_value=(
                "1. Invoice matching\nMatch InvoiceRecord rows to /api/invoices and verify totals.\n")) as ocr:
            sections, warnings = extract_workflow(pdf)
        ocr.assert_called_once()
        self.assertIn("InvoiceRecord", sections[0]["body_text"])
        self.assertTrue(any("OCR used" in warning for warning in warnings))

    def test_online_prompt_receives_dossiers_and_semantic_profiles(self) -> None:
        pdf = simple_pdf(["1. Checkout", "Reserve inventory through OrderService /api/orders."])
        sections, _ = extract_workflow(pdf)
        files = {"orders.py": b"class OrderService:\n    def reserve_stock(self):\n        return '/api/orders'\n"}
        profiles = build_profiles(files, set())
        payloads = []
        planner = OpenAIPlanner(api_key="test-key", model="test-model")
        def fake_request(_task, payload, schema):
            payloads.append(payload)
            if schema["name"] == "project_fingerprint":
                return {"fingerprint": [{"group_index": 0, "domain": "checkout",
                                         "architecture": "service", "scopes": ["orders"]}]}
            if schema["name"] == "ast_summaries":
                return {"summaries": [{"group_index": 0, "purpose": "reserve stock"}]}
            if schema["name"] == "phase_assignments":
                return {"assignments": [{"group_index": 0, "phase": "Checkout"}]}
            return {"commits": [{"group_index": 0, "message": "feat(orders): reserve checkout stock",
                                 "split_file": False, "stage_messages": [], "body": ""}]}
        with patch.object(planner, "_request", side_effect=fake_request):
            result = planner.plan([["orders.py"]], files, ["Checkout"], 3,
                                  sections=sections, profiles=profiles,
                                  alignment={"orders.py": sections[0]["phase_id"]})
        self.assertEqual(len(payloads), 4)
        self.assertEqual(result[0]["message"], "feat(orders): reserve checkout stock")
        self.assertIn("inventory", json.dumps(payloads[0]))
        self.assertIn("reserve_stock", json.dumps(payloads[1]))
        self.assertEqual(payloads[1]["groups"][0]["files"][0]["candidate_stages"][0]["action"], "CREATE-FULL")
        self.assertNotIn("return '/api/orders'", json.dumps(payloads))

    def test_offline_projects_have_distinct_narratives_and_rest_days(self) -> None:
        pdf = simple_pdf(["1. Foundation", "Prepare configuration.", "2. Logic",
                          "Implement the domain behavior.", "3. Verification", "Test expected outcomes."])
        projects = [
            ("Checkout API", {"orders.py": b"class OrderService:\n    def reserve_inventory(self, sku):\n        return sku\n",
                              "test_orders.py": b"from orders import OrderService\ndef test_reservation():\n    assert OrderService().reserve_inventory('x')\n"}),
            ("CSV CLI", {"csv_export.py": b"def export_sales(rows):\n    return ','.join(rows)\n",
                         "test_csv_export.py": b"from csv_export import export_sales\ndef test_export():\n    assert export_sales(['a']) == 'a'\n"}),
        ]
        messages = []
        for name, files in projects:
            pid = create_project(name, archive(files), pdf, "2026-10-26", 12, "Asia/Kolkata", planner="offline",
                                 rest_weekdays=(6,))
            with connect() as db:
                item, rows = project(db, pid), commits(db, pid)
            subjects = [row["message"] for row in rows]
            self.assertEqual(len(subjects), len(set(subjects)))
            self.assertTrue(all(dt.datetime.fromisoformat(row["scheduled_at"]).weekday() != 6 for row in rows))
            self.assertTrue(item["rest_days"])
            messages.append(subjects)
        self.assertFalse(set(messages[0]) & set(messages[1]))
        self.assertIn("order", " ".join(messages[0]))
        self.assertIn("csv", " ".join(messages[1]))

    def test_offline_subjects_use_routes_and_cli_decorators(self) -> None:
        files = {"orders.py": b"@app.post('/api/orders')\ndef create_order():\n    return {}\n",
                 "commands.py": b"@click.command()\ndef export_sales():\n    return 1\n"}
        profiles = build_profiles(files, set())
        subjects = [offline_message(path, "CREATE-FULL", content, b"", profiles[path], set())
                    for path, content in files.items()]
        self.assertIn("/api/orders", subjects[0])
        self.assertIn("command", subjects[1])
        self.assertTrue(all(len(subject) <= 72 for subject in subjects))

    def test_session_spacing_and_exact_multistage_replay(self) -> None:
        source = ("# checkout service\n" * 85 +
                  "\n".join(f"def checkout_step_{i}():\n    return {i}\n" for i in range(9))).encode()
        pid = create_project("Checkout stages", archive({"checkout.py": source}), workflow(),
                             "2026-10-26", 1, "Asia/Kolkata", planner="offline", rest_weekdays=())
        with connect() as db:
            rows = commits(db, pid)
        self.assertEqual(len(rows), 4)
        previous = b""
        for row in rows:
            action = row["actions"][0]
            content = (pathlib.Path(self.temp.name) / "projects" / pid / "blobs" / action["blob"]).read_bytes()
            compile(content, "checkout.py", "exec")
            self.assertTrue(content.startswith(previous))
            previous = content
        self.assertEqual(previous, source)
        moments = [dt.datetime.fromisoformat(row["scheduled_at"]) for row in rows]
        self.assertTrue(all(first < second for first, second in zip(moments, moments[1:])))
        self.assertTrue(all(dt.timedelta(minutes=10) < second - first < dt.timedelta(minutes=90)
                            for first, second in zip(moments, moments[1:])))

    def test_organic_breaks_and_crowded_sessions_stay_in_window(self) -> None:
        from zoneinfo import ZoneInfo
        start = dt.date(2026, 10, 26)
        active, rest = calendar_days(start, 65, tuple(range(6)), True, b"calendar fixture")
        weekly = [day for day in range(1, 66) if (start + dt.timedelta(days=day - 1)).weekday() == 6]
        self.assertTrue(set(weekly) <= set(rest))
        self.assertGreater(len(rest), len(weekly))
        self.assertFalse(set(active) & set(rest))
        times = session_times(start, ZoneInfo("Asia/Kolkata"), [1] * 180, [2] * 180,
                              "18:30-19:30", "10:30-18:30", b"crowded")
        moments = [dt.datetime.fromisoformat(value) for value in times]
        self.assertEqual(moments, sorted(set(moments)))
        self.assertTrue(all(moment.hour == 18 or moment.hour == 19 and moment.minute < 30
                            for moment in moments))

    def test_catchup_state_is_visible_during_worker_execution(self) -> None:
        remote = pathlib.Path(self.temp.name) / "catchup.git"
        subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
        pid = create_project("Catchup", archive({"app.py": b"print('ready')\n"}), workflow(),
                             "2020-01-01", 1, "Asia/Kolkata", str(remote), planner="offline")
        with connect() as db:
            set_project_state(db, pid, "ACTIVE")
        observed = []
        def fake_sync(db, _item, _rows, row, _repo, catchup):
            observed.append((catchup, db.execute("SELECT processing_state FROM commits WHERE id=?",
                                                 (row["id"],)).fetchone()[0]))
            sha = "a" * 40
            db.execute("UPDATE commits SET status='PUSHED',processing_state='',sha=?,catchup=1 WHERE id=?",
                       (sha, row["id"]))
            db.commit()
            return sha
        with patch("gitron.worker._sync_one", side_effect=fake_sync):
            run_due(pid)
        self.assertEqual(observed, [(True, "CATCH_UP")])
        with connect() as db:
            self.assertEqual(commits(db, pid)[0]["processing_state"], "")


if __name__ == "__main__":
    unittest.main()
