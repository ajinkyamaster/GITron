"""Export the supplied demo plan's verified schedule without API calls."""
import os
from pathlib import Path
import tempfile
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gitron.core import verify_and_compile_plan, connect, export_plan
ROOT = Path(__file__).resolve().parent

def main():
    with tempfile.TemporaryDirectory(prefix='gitron-demo-export-') as temp:
        old = os.environ.get('GITRON_DATA_DIR')
        os.environ['GITRON_DATA_DIR'] = temp
        try:
            pid = verify_and_compile_plan(ROOT / 'demo_project.zip', ROOT / 'commit_plan.json')
            with connect() as db:
                output = export_plan(db, pid, 'md')[0]
            (ROOT / 'demo_commit_plan.md').write_bytes(output)
        finally:
            if old is None:
                os.environ.pop('GITRON_DATA_DIR', None)
            else:
                os.environ['GITRON_DATA_DIR'] = old

if __name__ == '__main__':
    main()
