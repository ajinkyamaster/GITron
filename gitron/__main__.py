from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import subprocess
import sys

from .core import GITronError, commits, connect, create_project, data_root, delete_project, project, set_project_state
from .web import serve
from .worker import adopt_remote_fast_forward, remote_conflict_message, run_due, verify_remote


def install_timer() -> None:
    unit_dir = pathlib.Path.home() / ".config/systemd/user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    python = sys.executable.replace("%", "%%")
    project_data = str(data_root().resolve()).replace("%", "%%").replace("\\", "\\\\").replace('"', '\\"')
    service = "[Unit]\nDescription=GITron scheduled Git worker\n\n[Service]\nType=oneshot\n"
    service += f'Environment="GITRON_DATA_DIR={project_data}"\n'
    command = "worker" if getattr(sys, "frozen", False) else "-I -m gitron worker"
    service += f'ExecStart="{python}" {command}\n'
    service += "TimeoutStartSec=15min\n"
    timer = """[Unit]
Description=Run GITron every ten minutes and after login

[Timer]
OnBootSec=20s
OnUnitActiveSec=10m
OnCalendar=*:0/10
Persistent=true
AccuracySec=1min
Unit=gitron.service

[Install]
WantedBy=timers.target
"""
    if (unit_dir / "gitron-worker.timer").exists():
        subprocess.run(["systemctl", "--user", "disable", "--now", "gitron-worker.timer"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    (unit_dir / "gitron.service").write_text(service)
    (unit_dir / "gitron.timer").write_text(timer)
    for command in (["systemctl", "--user", "daemon-reload"],
                    ["systemctl", "--user", "enable", "--now", "gitron.timer"]):
        try:
            subprocess.run(command, check=True, capture_output=True, text=True, timeout=30)
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or exc.stdout or "user systemd is unavailable").strip()
            raise GITronError(f"Background timer could not start: {detail[:300]}") from exc
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            raise GITronError("Background timer could not start; check the user systemd session") from exc


def activate_project(project_id: str) -> dict:
    """Enable unattended execution and process commits already due today."""
    with connect() as db:
        current = project(db, project_id)
        if current["status"] not in {"DRAFT", "PAUSED"} or not current["remote"]:
            raise GITronError("Project must be a draft or paused with a remote before activation")
        rows = commits(db, project_id)
    remote_state = verify_remote(project_id)
    if not remote_state["matches"]:
        next_row = next((row for row in rows if row["status"] != "PUSHED"), None)
        if remote_state["expected_remote_sha"] is not None and not (
                next_row and next_row["status"] == "COMMITTED" and
                next_row["sha"] == remote_state["remote_sha"]):
            try:
                adopt_remote_fast_forward(project_id)
                remote_state = verify_remote(project_id)
            except GITronError as exc:
                return {"project_id": project_id, "status": current["status"], "pushed_now": 0,
                        "next_scheduled_at": next_row["scheduled_at"] if next_row else None,
                        "error": str(exc)}
        if not (remote_state["matches"] or
                (next_row and next_row["status"] == "COMMITTED" and
                 next_row["sha"] == remote_state["remote_sha"])):
            return {"project_id": project_id, "status": current["status"], "pushed_now": 0,
                    "next_scheduled_at": next_row["scheduled_at"] if next_row else None,
                    "error": remote_conflict_message(current["branch"],
                                                     remote_state["expected_remote_sha"],
                                                     remote_state["remote_sha"])}
    install_timer()
    with connect() as db:
        set_project_state(db, project_id, "ACTIVE")
    pushed = run_due(project_id)
    with connect() as db:
        current = project(db, project_id)
        rows = commits(db, project_id)
    next_row = next((row for row in rows if row["status"] != "PUSHED"), None)
    error = next_row["error"] if next_row and next_row["status"] == "FAILED" else None
    if current["status"] == "PAUSED" and not error:
        remote_state = verify_remote(project_id)
        if not remote_state["matches"]:
            error = remote_conflict_message(current["branch"],
                                            remote_state["expected_remote_sha"],
                                            remote_state["remote_sha"])
    return {"project_id": project_id, "status": current["status"], "pushed_now": len(pushed),
            "next_scheduled_at": next_row["scheduled_at"] if next_row else None,
            "error": error}


def install_desktop_launcher() -> None:
    applications = pathlib.Path.home() / ".local/share/applications"
    applications.mkdir(parents=True, exist_ok=True)
    icons = pathlib.Path.home() / ".local/share/icons/hicolor/scalable/apps"
    icons.mkdir(parents=True, exist_ok=True)
    icon_source = pathlib.Path(__file__).with_name("assets") / "gitron.svg"
    shutil.copyfile(icon_source, icons / "gitron.svg")
    python = sys.executable.replace("%", "%%").replace('"', '\\"')
    command = "desktop" if getattr(sys, "frozen", False) else "-I -m gitron desktop"
    entry = ("[Desktop Entry]\nType=Application\nName=GITron\n"
             "Comment=Local archive replay planner\n"
             f'Exec="{python}" {command}\n'
             f'TryExec={python}\n'
             "Icon=gitron\nTerminal=false\nStartupNotify=true\n"
             "Categories=Development;\nKeywords=Git;Timeline;Archive;\n")
    (applications / "gitron.desktop").write_text(entry)
    print(f"Installed {applications / 'gitron.desktop'}")


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "auth-askpass":
        from .auth import askpass
        askpass()
        return
    parser = argparse.ArgumentParser(description="GITron local archive replay planner")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("desktop", help="Open the native local app (default)")
    server = sub.add_parser("serve", help="Run the loopback dashboard")
    server.add_argument("--port", type=int, default=8765)
    worker = sub.add_parser("worker", help="Push all due commits")
    worker.add_argument("--project")
    worker.add_argument("--next", action="store_true", help="Push next commit even if not due")
    create = sub.add_parser("create", help="Create a draft from local files")
    create.add_argument("--source", "--zip", dest="source", required=True)
    create.add_argument("--plan", help="Agent commit_plan.json; omit to use recorded checkpoints")
    create.add_argument("--timezone", default="Asia/Kolkata")
    create.add_argument("--remote", default="")
    create.add_argument("--branch", default="main")
    prompt = sub.add_parser("prompt", help="Generate an agent plan-writing prompt locally")
    prompt.add_argument("--source", required=True)
    prompt.add_argument("--output", help="Write prompt to this text file instead of stdout")
    prompt.add_argument("--start-date", help="Include the chosen start date in the agent prompt")
    prompt.add_argument("--total-days", type=int, help="Include the chosen timeline length in the agent prompt")
    snap = sub.add_parser("snap", help="Record changed source files as an exact local checkpoint")
    snap.add_argument("-m", "--message", required=True)
    snap.add_argument("--phase", default="Development")
    snap.add_argument("--source", default=".")
    activate = sub.add_parser("activate", help="Activate a reviewed draft")
    activate.add_argument("project_id")
    status = sub.add_parser("status", help="Print a project's current state")
    status.add_argument("project_id")
    verify = sub.add_parser("verify-remote", help="Compare the remote branch with the last pushed commit")
    verify.add_argument("project_id")
    adopt = sub.add_parser("adopt-remote", help="Accept a compatible external fast-forward on the scheduled branch")
    adopt.add_argument("project_id")
    delete = sub.add_parser("delete", help="Delete a local plan and its snapshots")
    delete.add_argument("project_id")
    delete.add_argument("--yes", action="store_true", help="Confirm local deletion; remote commits remain")
    sub.add_parser("install-timer", help="Install a systemd user timer")
    sub.add_parser("install-desktop", help="Add GITron to this user's application menu")
    args = parser.parse_args()
    try:
        if args.command in {None, "desktop"}:
            try:
                from tkinter import TclError
                from .desktop import run_desktop
                run_desktop()
            except ImportError as exc:
                raise GITronError("Tkinter is required for the desktop app") from exc
            except TclError as exc:
                raise GITronError("A graphical desktop session is required; use CLI commands on headless machines") from exc
        elif args.command == "serve":
            serve(port=args.port)
        elif args.command == "worker":
            print(json.dumps(run_due(args.project, force_next=args.next), indent=2))
        elif args.command == "create":
            from .core import verify_and_compile_plan
            print(verify_and_compile_plan(args.source, args.plan, timezone=args.timezone,
                                          remote=args.remote, branch=args.branch))
        elif args.command == "prompt":
            from .core import generate_agent_plan_prompt
            schedule = {key: value for key, value in (("start_date", args.start_date),
                        ("total_days", args.total_days)) if value is not None}
            text = generate_agent_plan_prompt(args.source, schedule)
            if args.output:
                pathlib.Path(args.output).write_text(text)
            else:
                print(text)
        elif args.command == "snap":
            from .core import record_checkpoint
            print(json.dumps(record_checkpoint(args.source, args.message, args.phase), indent=2))
        elif args.command == "activate":
            print(json.dumps(activate_project(args.project_id), indent=2))
        elif args.command == "status":
            with connect() as db:
                print(json.dumps({"project": project(db, args.project_id),
                                  "commits": commits(db, args.project_id)}, indent=2))
        elif args.command == "verify-remote":
            print(json.dumps(verify_remote(args.project_id), indent=2))
        elif args.command == "adopt-remote":
            print(json.dumps(adopt_remote_fast_forward(args.project_id), indent=2))
        elif args.command == "delete":
            if not args.yes:
                raise GITronError("Pass --yes to delete the local plan; remote commits will remain")
            print(f"Deleted local plan: {delete_project(args.project_id)}")
        elif args.command == "install-timer":
            install_timer()
            print("Installed and started gitron.timer")
        elif args.command == "install-desktop":
            install_desktop_launcher()
    except (GITronError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"GITron: {exc}\n")


if __name__ == "__main__":
    main()
