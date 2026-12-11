import ast
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from gitron import core as c
from gitron.worker import adopt_remote_fast_forward, run_due, verify_remote


class SuppliedPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        env = patch.dict(os.environ, {'GITRON_DATA_DIR': str(self.root / 'data'),
                         'GIT_AUTHOR_NAME': 'Test', 'GIT_AUTHOR_EMAIL': 'test@example.invalid',
                         'GIT_COMMITTER_NAME': 'Test', 'GIT_COMMITTER_EMAIL': 'test@example.invalid'})
        env.start()
        self.addCleanup(env.stop)

    def write(self, path, content):
        destination = self.source / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)

    def plan(self, commits):
        return {'project_name': 'Local test', 'schedule': {'start_date': '2026-01-01', 'total_days': 5,
                'rest_weekdays': [6]}, 'commits': commits}

    def rows(self, pid):
        with c.connect() as db:
            return c.commits(db, pid)

    def test_whole_file_uses_no_ast_no_provider_no_pdf_and_freezes_source(self):
        self.write('asset.bin', bytes(range(256)))
        self.write('tool.py', b'print("ready")\n')
        (self.source / 'tool.py').chmod(0o755)
        plan = self.plan([{'message': 'feat(cli): add executable tool', 'files': ['tool.py', 'asset.bin']}])
        with patch('gitron.plan_engine.ast.parse', side_effect=AssertionError('AST forbidden')), \
             patch('gitron.semantics.build_profiles', side_effect=AssertionError('index forbidden')), \
             patch('gitron.llm.ProviderPlanner._request', side_effect=AssertionError('API forbidden')), \
             patch('gitron.workflow.extract_workflow', side_effect=AssertionError('PDF forbidden')):
            pid = c.verify_and_compile_plan(self.source, plan)
        shutil.rmtree(self.source)
        row = self.rows(pid)[0]
        root = c.data_root() / 'projects' / pid
        self.assertEqual((root / 'blobs' / row['actions'][0]['blob']).read_bytes(), b'print("ready")\n')
        remote = self.root / 'remote.git'
        subprocess.run(['git', 'init', '--bare', str(remote)], check=True, capture_output=True)
        with c.connect() as db:
            c.set_remote(db, pid, str(remote))
            c.set_project_state(db, pid, 'ACTIVE')
        self.assertEqual(len(run_due(pid)), 1)
        log = subprocess.check_output(['git', '--git-dir', str(remote), 'log', 'main', '--format=%aI%n%cI%n%B']).decode()
        self.assertEqual(log.splitlines()[:2], [row['scheduled_at']] * 2)
        self.assertNotIn('Planned-for', log)
        self.assertIn('100755', subprocess.check_output(['git', '--git-dir', str(remote), 'ls-tree', 'main', 'tool.py']).decode())

    def test_adopt_external_fast_forward_then_continue_scheduled_commits(self):
        self.write('first.py', b'print("first")\n')
        self.write('README.md', b'# Final documentation\n')
        plan = self.plan([
            {'id': 'first', 'message': 'feat(core): add first module', 'files': ['first.py']},
            {'id': 'docs', 'message': 'docs(readme): describe the completed project',
             'files': ['README.md'], 'after': ['first']},
        ])
        plan['schedule']['start_date'] = '2099-01-01'
        remote = self.root / 'remote.git'
        subprocess.run(['git', 'init', '--bare', str(remote)], check=True, capture_output=True)
        pid = c.verify_and_compile_plan(self.source, plan, remote=str(remote))
        with c.connect() as db:
            c.set_project_state(db, pid, 'ACTIVE')
        self.assertEqual(len(run_due(pid, force_next=True)), 1)
        first_sha = self.rows(pid)[0]['sha']
        outside = self.root / 'outside'
        subprocess.run(['git', 'clone', '--branch', 'main', str(remote), str(outside)],
                       check=True, capture_output=True)
        (outside / 'README.md').write_text('# Remote placeholder\n')
        subprocess.run(['git', '-C', str(outside), 'add', 'README.md'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(outside), 'commit', '-m', 'docs: add remote placeholder'],
                       check=True, capture_output=True)
        subprocess.run(['git', '-C', str(outside), 'push'], check=True, capture_output=True)
        self.assertFalse(verify_remote(pid)['matches'])
        adopted = adopt_remote_fast_forward(pid)
        self.assertEqual(adopted['added_files'], ['README.md'])
        verified = verify_remote(pid)
        self.assertTrue(verified['matches'])
        self.assertEqual(verified['last_pushed_sha'], first_sha)
        self.assertEqual(verified['expected_remote_sha'], adopted['remote_sha'])
        self.assertEqual(len(run_due(pid, force_next=True)), 1)
        with c.connect() as db:
            self.assertEqual(c.project(db, pid)['status'], 'COMPLETED')
        final = subprocess.check_output(['git', '--git-dir', str(remote), 'show', 'main:README.md'])
        self.assertEqual(final, b'# Final documentation\n')

    def test_external_fast_forward_keeps_manual_edits_and_remaining_plan(self):
        self.write('first.py', b'print("first")\n')
        self.write('README.md', b'# Final documentation\n')
        plan = self.plan([
            {'id': 'first', 'message': 'feat(core): add first module', 'files': ['first.py']},
            {'id': 'docs', 'message': 'docs(readme): describe the completed project',
             'files': ['README.md'], 'after': ['first']},
        ])
        plan['schedule']['start_date'] = '2099-01-01'
        remote = self.root / 'remote.git'
        subprocess.run(['git', 'init', '--bare', str(remote)], check=True, capture_output=True)
        pid = c.verify_and_compile_plan(self.source, plan, remote=str(remote))
        with c.connect() as db:
            c.set_project_state(db, pid, 'ACTIVE')
        run_due(pid, force_next=True)
        outside = self.root / 'outside'
        subprocess.run(['git', 'clone', '--branch', 'main', str(remote), str(outside)],
                       check=True, capture_output=True)
        (outside / 'first.py').write_text('print("changed outside")\n')
        subprocess.run(['git', '-C', str(outside), 'add', 'first.py'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(outside), 'commit', '-m', 'fix: change first module'],
                       check=True, capture_output=True)
        subprocess.run(['git', '-C', str(outside), 'push'], check=True, capture_output=True)
        self.assertEqual(len(run_due(pid, force_next=True)), 1)
        self.assertTrue(verify_remote(pid)['matches'])
        self.assertEqual(subprocess.check_output(['git', '--git-dir', str(remote),
                                                 'show', 'main:first.py']), b'print("changed outside")\n')
        self.assertEqual(subprocess.check_output(['git', '--git-dir', str(remote),
                                                 'show', 'main:README.md']), b'# Final documentation\n')
        self.assertEqual(len(self.rows(pid)), 2)

    def test_activation_reconciles_commit_published_before_timeout(self):
        from gitron.__main__ import activate_project
        from gitron.worker import _materialize, _repo_for, git
        self.write('first.py', b'print("first")\n')
        self.write('second.py', b'print("second")\n')
        plan = self.plan([
            {'message': 'feat(core): add first module', 'files': ['first.py']},
            {'message': 'feat(core): add second module', 'files': ['second.py']},
        ])
        remote = self.root / 'remote.git'
        subprocess.run(['git', 'init', '--bare', str(remote)], check=True, capture_output=True)
        pid = c.verify_and_compile_plan(self.source, plan, remote=str(remote))
        with c.connect() as db:
            c.set_project_state(db, pid, 'ACTIVE')
        self.assertEqual(len(run_due(pid, force_next=True)), 1)
        with c.connect() as db:
            item, second = c.project(db, pid), c.commits(db, pid)[1]
        repo = _repo_for(item)
        _materialize(repo, pid, second['actions'])
        git('-c', 'commit.gpgsign=false', 'commit', '-m', second['message'], cwd=repo,
            extra_env={'GIT_AUTHOR_DATE': second['scheduled_at'],
                       'GIT_COMMITTER_DATE': second['scheduled_at']})
        sha = git('rev-parse', 'HEAD', cwd=repo)
        git('push', 'origin', 'HEAD:refs/heads/main', cwd=repo)
        with c.connect() as db:
            db.execute("UPDATE commits SET status='COMMITTED',sha=?,error='Git command timed out' WHERE id=?",
                       (sha, second['id']))
            c.set_project_state(db, pid, 'PAUSED')
        with patch('gitron.__main__.install_timer'):
            result = activate_project(pid)
        self.assertEqual(result['status'], 'COMPLETED')
        self.assertIsNone(result['error'])
        self.assertEqual(result['pushed_now'], 1)
        self.assertEqual(self.rows(pid)[1]['sha'], sha)
        self.assertTrue(verify_remote(pid)['matches'])

    def test_paused_plan_resumes_after_manual_fast_forward(self):
        from gitron.__main__ import activate_project
        self.write('first.py', b'print("first")\n')
        self.write('second.py', b'print("second")\n')
        plan = self.plan([
            {'message': 'feat(core): add first module', 'files': ['first.py']},
            {'message': 'feat(core): add second module', 'files': ['second.py']},
        ])
        plan['schedule']['start_date'] = '2099-01-01'
        remote = self.root / 'remote.git'
        subprocess.run(['git', 'init', '--bare', str(remote)], check=True, capture_output=True)
        pid = c.verify_and_compile_plan(self.source, plan, remote=str(remote))
        with c.connect() as db:
            c.set_project_state(db, pid, 'ACTIVE')
        run_due(pid, force_next=True)
        outside = self.root / 'outside'
        subprocess.run(['git', 'clone', '--branch', 'main', str(remote), str(outside)],
                       check=True, capture_output=True)
        (outside / 'manual.txt').write_text('manual\n')
        subprocess.run(['git', '-C', str(outside), 'add', 'manual.txt'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(outside), 'commit', '-m', 'docs: add manual notes'],
                       check=True, capture_output=True)
        subprocess.run(['git', '-C', str(outside), 'push'], check=True, capture_output=True)
        with c.connect() as db:
            c.set_project_state(db, pid, 'PAUSED')
        with patch('gitron.__main__.install_timer'):
            result = activate_project(pid)
        self.assertEqual(result['status'], 'ACTIVE')
        self.assertIsNone(result['error'])
        self.assertTrue(verify_remote(pid)['matches'])
        self.assertEqual(len(run_due(pid, force_next=True)), 1)
        self.assertEqual(subprocess.check_output(['git', '--git-dir', str(remote),
                                                 'show', 'main:manual.txt']), b'manual\n')

    def test_unpublished_local_commit_replays_after_manual_push(self):
        from gitron.worker import _materialize, _repo_for, git
        self.write('first.py', b'print("first")\n')
        self.write('second.py', b'print("second")\n')
        plan = self.plan([
            {'message': 'feat(core): add first module', 'files': ['first.py']},
            {'message': 'feat(core): add second module', 'files': ['second.py']},
        ])
        plan['schedule']['start_date'] = '2099-01-01'
        remote = self.root / 'remote.git'
        subprocess.run(['git', 'init', '--bare', str(remote)], check=True, capture_output=True)
        pid = c.verify_and_compile_plan(self.source, plan, remote=str(remote))
        with c.connect() as db:
            c.set_project_state(db, pid, 'ACTIVE')
        run_due(pid, force_next=True)
        with c.connect() as db:
            item, second = c.project(db, pid), c.commits(db, pid)[1]
        repo = _repo_for(item)
        _materialize(repo, pid, second['actions'])
        git('-c', 'commit.gpgsign=false', 'commit', '-m', second['message'], cwd=repo)
        old_sha = git('rev-parse', 'HEAD', cwd=repo)
        with c.connect() as db:
            db.execute("UPDATE commits SET status='COMMITTED',sha=? WHERE id=?", (old_sha, second['id']))
        outside = self.root / 'outside'
        subprocess.run(['git', 'clone', '--branch', 'main', str(remote), str(outside)],
                       check=True, capture_output=True)
        (outside / 'manual.txt').write_text('manual\n')
        subprocess.run(['git', '-C', str(outside), 'add', 'manual.txt'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(outside), 'commit', '-m', 'docs: add manual notes'],
                       check=True, capture_output=True)
        subprocess.run(['git', '-C', str(outside), 'push'], check=True, capture_output=True)
        self.assertEqual(len(run_due(pid, force_next=True)), 1)
        new_sha = self.rows(pid)[1]['sha']
        self.assertNotEqual(new_sha, old_sha)
        self.assertEqual(subprocess.check_output(['git', '--git-dir', str(remote),
                                                 'show', 'main:manual.txt']), b'manual\n')
        self.assertEqual(subprocess.check_output(['git', '--git-dir', str(remote),
                                                 'show', 'main:second.py']), b'print("second")\n')

    def test_manual_push_after_timed_out_commit_does_not_duplicate_plan_step(self):
        from gitron.__main__ import activate_project
        from gitron.worker import _materialize, _repo_for, git
        self.write('first.py', b'print("first")\n')
        self.write('second.py', b'print("second")\n')
        plan = self.plan([
            {'message': 'feat(core): add first module', 'files': ['first.py']},
            {'message': 'feat(core): add second module', 'files': ['second.py']},
        ])
        remote = self.root / 'remote.git'
        subprocess.run(['git', 'init', '--bare', str(remote)], check=True, capture_output=True)
        pid = c.verify_and_compile_plan(self.source, plan, remote=str(remote))
        with c.connect() as db:
            c.set_project_state(db, pid, 'ACTIVE')
        run_due(pid, force_next=True)
        with c.connect() as db:
            item, second = c.project(db, pid), c.commits(db, pid)[1]
        repo = _repo_for(item)
        _materialize(repo, pid, second['actions'])
        git('-c', 'commit.gpgsign=false', 'commit', '-m', second['message'], cwd=repo)
        planned_sha = git('rev-parse', 'HEAD', cwd=repo)
        git('push', 'origin', 'HEAD:refs/heads/main', cwd=repo)
        with c.connect() as db:
            db.execute("UPDATE commits SET status='COMMITTED',sha=? WHERE id=?", (planned_sha, second['id']))
            c.set_project_state(db, pid, 'PAUSED')
        outside = self.root / 'outside'
        subprocess.run(['git', 'clone', '--branch', 'main', str(remote), str(outside)],
                       check=True, capture_output=True)
        (outside / 'manual.txt').write_text('manual\n')
        subprocess.run(['git', '-C', str(outside), 'add', 'manual.txt'], check=True, capture_output=True)
        subprocess.run(['git', '-C', str(outside), 'commit', '-m', 'docs: add manual notes'],
                       check=True, capture_output=True)
        subprocess.run(['git', '-C', str(outside), 'push'], check=True, capture_output=True)
        with patch('gitron.__main__.install_timer'):
            result = activate_project(pid)
        self.assertEqual(result['status'], 'COMPLETED')
        self.assertEqual(self.rows(pid)[1]['sha'], planned_sha)
        self.assertEqual(subprocess.check_output(['git', '--git-dir', str(remote),
                                                 'rev-list', '--count', 'main']).strip(), b'3')

    def test_gitignore_and_preserved_templates(self):
        for name in ('.env.example', '.env.sample', 'Dockerfile', 'keep.txt', 'ignored.txt', '.env', 'sub/drop.txt', 'sub/keep.txt'):
            self.write(name, b'placeholder\n')
        self.write('.gitignore', b'*.txt\n!keep.txt\n.env*\nDockerfile\n')
        frozen = c.ingest_project_source(self.source, self.root / 'freeze')
        self.assertIn('keep.txt', frozen['files'])
        self.assertIn('sub/keep.txt', frozen['files'])
        self.assertNotIn('ignored.txt', frozen['files'])
        self.assertNotIn('.env', frozen['files'])
        self.assertIn('.env.example', frozen['files'])
        self.assertIn('Dockerfile', frozen['files'])

    def test_targeted_symbols_and_exact_final(self):
        source = b'"""Orders."""\nfrom dataclasses import dataclass\n\n@dataclass\nclass Order:\n    total: int\n\ndef validate_order(order):\n    return order.total > 0\n'
        self.write('orders.py', source)
        pid = c.verify_and_compile_plan(self.source, self.plan([
            {'id': 'models', 'message': 'feat(orders): add Order model', 'files': [{'path': 'orders.py', 'symbols': ['Order']}]},
            {'message': 'feat(orders): validate totals', 'files': ['orders.py'], 'after': ['models']}]))
        rows = self.rows(pid)
        blobs = c.data_root() / 'projects' / pid / 'blobs'
        first = (blobs / rows[0]['actions'][0]['blob']).read_bytes()
        ast.parse(first)
        self.assertNotIn(b'def validate_order', first)
        self.assertEqual((blobs / rows[-1]['actions'][0]['blob']).read_bytes(), source)

    def test_auto_partition_and_bad_symbol_dependency(self):
        self.write('helpers.py', b'def a():\n    return 1\n\ndef b():\n    return 2\n\ndef c():\n    return 3\n')
        rows = [{'message': f'feat(helpers): implement stage {i}', 'files': ['helpers.py']} for i in range(3)]
        pid = c.verify_and_compile_plan(self.source, self.plan(rows))
        self.assertEqual(len({row['actions'][0]['blob'] for row in self.rows(pid)}), 3)
        self.write('helpers.py', b'def a():\n    return b()\n\ndef b():\n    return 2\n')
        with self.assertRaisesRegex(c.GITronError, 'withheld'):
            c.verify_and_compile_plan(self.source, self.plan(rows[:2]))

    def test_missing_uncovered_cycle_and_noop(self):
        self.write('main.txt', b'hello')
        self.write('README.md', b'docs')
        self.write('package.json', b'{}')
        plan = self.plan([{'id': 'main', 'message': 'feat(cli): deliver greeting', 'files': ['main.txt']}])
        pid = c.verify_and_compile_plan(self.source, plan)
        self.assertEqual({a['path'] for a in self.rows(pid)[0]['actions']}, {'main.txt', 'README.md', 'package.json'})
        plan['auto_include_uncovered'] = False
        with self.assertRaisesRegex(c.GITronError, 'Uncovered'):
            c.verify_and_compile_plan(self.source, plan)
        plan['commits'][0]['files'] = ['absent.txt']
        with self.assertRaisesRegex(c.GITronError, 'missing'):
            c.verify_and_compile_plan(self.source, plan)
        cycle = self.plan([{'id': 'a', 'message': 'feat(cli): introduce greeting', 'files': ['main.txt'], 'after': ['b']},
                           {'id': 'b', 'message': 'docs: describe greeting', 'files': ['README.md'], 'after': ['a']}])
        with self.assertRaisesRegex(c.GITronError, 'Circular'):
            c.verify_and_compile_plan(self.source, cycle)
        noop = self.plan([{'message': 'feat(cli): introduce greeting', 'files': [{'path': 'main.txt', 'content': 'hello'}]},
                          {'message': 'feat(cli): repeat greeting', 'files': [{'path': 'main.txt', 'content': 'hello'}]}])
        noop['commits'][0]['files'] += ['README.md', 'package.json']
        with self.assertRaisesRegex(c.GITronError, 'empty'):
            c.verify_and_compile_plan(self.source, noop)

    def test_checkpoints_delete_mode_changes_zip_and_final_mismatch(self):
        self.write('main.py', b'print(1)\n')
        self.write('temporary.txt', b'tmp')
        c.record_checkpoint(self.source, 'feat(cli): add first runnable version')
        self.write('main.py', b'print(2)\n')
        (self.source / 'main.py').chmod(0o755)
        (self.source / 'temporary.txt').unlink()
        c.record_checkpoint(self.source, 'feat(cli): finish executable version')
        with self.assertRaisesRegex(c.GITronError, 'No file'):
            c.record_checkpoint(self.source, 'chore: repeat unchanged snapshot')
        archive = self.root / 'source.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            for path in self.source.rglob('*'):
                if path.is_file():
                    z.write(path, path.relative_to(self.source))
        with patch('gitron.plan_engine.ast.parse', side_effect=AssertionError('No AST for checkpoints')):
            pid = c.verify_and_compile_plan(archive, self.plan([]))
        self.assertEqual(len(self.rows(pid)), 2)
        self.assertTrue(any(a['type'] == 'DELETE' for a in self.rows(pid)[1]['actions']))
        self.write('main.py', b'print(3)\n')
        with self.assertRaisesRegex(c.GITronError, 'differs'):
            c.verify_and_compile_plan(self.source, self.plan([]))

    def test_rest_days_and_spacing(self):
        for i in range(6):
            self.write(f'{i}.txt', str(i).encode())
        plan = self.plan([{'message': f'chore(data): add record {i}', 'files': [f'{i}.txt']} for i in range(6)])
        plan['schedule']['total_days'] = 2
        pid = c.verify_and_compile_plan(self.source, plan)
        dates = [dt.datetime.fromisoformat(row['scheduled_at']) for row in self.rows(pid)]
        self.assertTrue(all(date.weekday() != 6 and 1 <= date.second <= 59 for date in dates))
        for a, b in zip(dates, dates[1:]):
            if a.date() == b.date():
                self.assertGreaterEqual((b-a).total_seconds(), 15*60)
                self.assertLessEqual((b-a).total_seconds(), 70*60)

    def test_symlink_secret_and_prompt(self):
        self.write('tool.py', b'def run():\n    return 1\n' + b'\n' * 90)
        prompt = c.generate_agent_plan_prompt(str(self.source))
        self.assertIn('run', prompt)
        self.assertIn('tool.py', prompt)
        self.assertIn('user-chosen integer', prompt)
        self.assertNotIn('"total_days":21', prompt)
        chosen = c.generate_agent_plan_prompt(str(self.source),
                                              {'start_date': '2026-11-01', 'total_days': 45})
        self.assertIn('"total_days": 45', chosen)
        self.assertIn('"start_date": "2026-11-01"', chosen)
        (self.source / 'outside').symlink_to('/etc/passwd')
        with self.assertRaisesRegex(c.GITronError, 'Symlink'):
            c.ingest_project_source(self.source, self.root / 'bad')
        (self.source / 'outside').unlink()
        self.write('secret.txt', b'ghp_' + b'A'*30)
        with self.assertRaisesRegex(c.GITronError, 'credential'):
            c.ingest_project_source(self.source, self.root / 'secret')

    def test_documented_database_url_placeholder_is_not_a_secret(self):
        self.write('guide.py', b'"""Example: postgresql://user:pass@host:5432/dbname"""\n')
        self.write('.env.example', b'DATABASE_URL=postgresql://user:pass@host:5432/dbname\n')
        snapshot = c.ingest_project_source(self.source, self.root / 'example')
        self.assertIn('guide.py', snapshot['files'])
        self.assertIn('.env.example', snapshot['files'])
        self.write('guide.py', b'"""postgresql://prod:' + b'actual_password@db.example.com/app"""\n')
        with self.assertRaisesRegex(c.GITronError, 'Potential credential'):
            c.ingest_project_source(self.source, self.root / 'actual')

    def test_explicit_checkpoint_payload_and_backup_roundtrip(self):
        self.write('config.json', b'{"version":2}\n')
        self.write('.gitron/checkpoints/first.json', b'{"version":1}\n')
        plan = self.plan([
            {'message': 'chore(config): introduce version metadata', 'files': [{'path': 'config.json', 'checkpoint': '.gitron/checkpoints/first.json'}]},
            {'message': 'chore(config): finalize version metadata', 'files': ['config.json']}])
        with patch('gitron.plan_engine.ast.parse', side_effect=AssertionError('No AST')):
            pid = c.import_plan_json(json.dumps(plan).encode(), source_path=self.source)
        with c.connect() as db:
            exported = c.export_plan(db, pid, 'json')[0]
        with patch('gitron.semantics.build_profiles', side_effect=AssertionError('No corpus analysis')):
            imported = c.import_plan_json(exported)
        self.assertEqual([r['actions'] for r in self.rows(pid)], [r['actions'] for r in self.rows(imported)])

    def test_line_slices_and_topological_sort(self):
        self.write('a.py', b'x = 1\ny = 2\nz = 3\n')
        self.write('b.txt', b'B')
        plan = self.plan([
            {'id': 'b', 'message': 'docs: explain the constants', 'files': ['b.txt'], 'after': ['a']},
            {'id': 'a', 'message': 'feat(constants): introduce first value', 'files': [{'path': 'a.py', 'lines': [1, 1]}]},
            {'id': 'c', 'message': 'feat(constants): finish value definitions', 'files': ['a.py'], 'after': ['b']}])
        pid = c.verify_and_compile_plan(self.source, plan)
        self.assertEqual(self.rows(pid)[0]['message'], plan['commits'][1]['message'])
        plan['commits'][1]['files'][0]['lines'] = [1, 400]
        with self.assertRaisesRegex(c.GITronError, 'line range'):
            c.verify_and_compile_plan(self.source, plan)

    def test_javascript_targeted_slices(self):
        from gitron.syntax import parse_tree
        if parse_tree('orders.js', b'const value = 1;') is None:
            self.skipTest('JavaScript grammar unavailable in this interpreter')
        self.write('orders.js', b'export function model() { return 1; }\nexport function validate() { return model() > 0; }\n')
        plan = self.plan([
            {'message': 'feat(orders): define model helper', 'files': [{'path': 'orders.js', 'symbols': ['model']}]},
            {'message': 'feat(orders): validate model results', 'files': ['orders.js']}])
        pid = c.verify_and_compile_plan(self.source, plan)
        self.assertEqual(len(self.rows(pid)), 2)
        from gitron.syntax import parse_tree
        for row in self.rows(pid):
            blob = c.data_root() / 'projects' / pid / 'blobs' / row['actions'][0]['blob']
            self.assertFalse(parse_tree('orders.js', blob.read_bytes()).root_node.has_error)

    @unittest.skipUnless(os.environ.get('DISPLAY'), 'Tk display unavailable')
    def test_monochrome_views_are_exclusive(self):
        from gitron.desktop import GITronDesktop, THEME
        from gitron.web import CSS, dashboard
        from tkinter import ttk
        app = GITronDesktop()
        app.withdraw()
        try:
            self.assertEqual(ttk.Style(app).lookup('Treeview', 'background', ('selected',)), THEME['bg_selected'])
            for key, value in THEME.items():
                self.assertIn(f'--{key}:{value}', CSS)
            app.new_project()
            self.assertEqual(app.workspace_shell.winfo_manager(), '')
            self.assertEqual(app.new_project_dialog.winfo_manager(), 'pack')
            self.assertNotIn('planner', app.new_project_dialog.fields)
            app.new_project_dialog.destroy()
            self.assertEqual(app.workspace_shell.winfo_manager(), 'pack')
            self.assertNotIn(b'<form', dashboard('token'))
            self.assertNotIn(b'Saved projects', dashboard('token', new=True))
        finally:
            app.destroy()

    def test_repeated_titles_with_real_changes_roundtrip(self):
        self.write('version.txt', b'2')
        plan = self.plan([
            {'id': 'a', 'message': 'chore(version): update release number', 'files': [{'path': 'version.txt', 'content': '1'}]},
            {'id': 'b', 'message': 'chore(version): update release number', 'files': ['version.txt']}])
        pid = c.verify_and_compile_plan(self.source, plan)
        with c.connect() as db:
            backup = c.export_plan(db, pid, 'json')[0]
        self.assertEqual(len(self.rows(c.import_plan_json(backup))), 2)
