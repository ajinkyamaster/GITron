"""Zero-API CLI smoke test, using only an isolated local Git remote."""
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile
from create_demo_inputs import main as create_inputs

ROOT = Path(__file__).resolve().parent

def main():
    create_inputs()
    with tempfile.TemporaryDirectory(prefix='gitron-plan-smoke-') as tmp:
        root = Path(tmp)
        home, commands = root / 'home', root / 'bin'
        home.mkdir()
        commands.mkdir()
        for name in ('systemctl', 'notify-send'):
            script = commands / name
            script.write_text('#!/bin/sh\nexit 0\n')
            script.chmod(0o755)
        env = dict(os.environ, HOME=str(home), GITRON_DATA_DIR=str(root / 'data'),
                   GIT_AUTHOR_NAME='GITron Test', GIT_AUTHOR_EMAIL='test@example.invalid',
                   GIT_COMMITTER_NAME='GITron Test', GIT_COMMITTER_EMAIL='test@example.invalid',
                   PATH=str(commands) + ':' + os.environ['PATH'])
        def run(*args):
            return subprocess.check_output(args, cwd=ROOT.parent, env=env, stderr=subprocess.PIPE).decode().strip()
        remote = root / 'remote.git'
        run('git', 'init', '--bare', str(remote))
        plan = json.loads((ROOT / 'commit_plan.json').read_text())
        plan['schedule']['start_date'] = (dt.date.today() - dt.timedelta(days=30)).isoformat()
        plan_path = root / 'plan.json'
        plan_path.write_text(json.dumps(plan))
        pid = run(sys.executable, '-m', 'gitron', 'create', '--source', str(ROOT / 'demo_project.zip'),
                  '--plan', str(plan_path), '--remote', str(remote))
        before = json.loads(run(sys.executable, '-m', 'gitron', 'status', pid))
        activated = json.loads(run(sys.executable, '-m', 'gitron', 'activate', pid))
        after = json.loads(run(sys.executable, '-m', 'gitron', 'status', pid))
        assert activated['pushed_now'] == len(before['commits'])
        assert after['project']['status'] == 'COMPLETED'
        assert after['project']['analysis_stats']['parsed_files'] == 0
        actual = run('git', '--git-dir', str(remote), 'log', '--reverse', '--format=%aI|%cI|%s', 'main').splitlines()
        for line, row in zip(actual, before['commits']):
            assert line == '|'.join((row['scheduled_at'], row['scheduled_at'], row['message']))
            assert dt.datetime.fromisoformat(row['scheduled_at']).weekday() != 6
        with zipfile.ZipFile(ROOT / 'demo_project.zip') as archive:
            for name in archive.namelist():
                content = subprocess.check_output(['git', '--git-dir', str(remote), 'show', f'main:{name}'], env=env)
                assert content == archive.read(name)
        assert run('git', '--git-dir', str(remote), 'ls-tree', 'main', 'scripts/run.sh').startswith('100755')
        assert json.loads(run(sys.executable, '-m', 'gitron', 'verify-remote', pid))['matches']
        print(json.dumps({'status': 'COMPLETED', 'commits_pushed': len(actual), 'provider_calls': 0,
                          'parsed_files': 0, 'final_bytes_and_modes': 'verified', 'planned_dates': 'verified'}, indent=2))

if __name__ == '__main__':
    main()
