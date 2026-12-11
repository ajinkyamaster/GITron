# GITron 0.2 — local plan verification and scheduled Git execution

GITron turns a project folder or ZIP plus a supplied `commit_plan.json` into a verified Git timeline. Planning requires no LLM API, provider key, or workflow PDF. Source freezing, slicing, replay, and scheduling run on your computer. Git pushes require network access to your chosen remote.

## Install and open

GITron currently supports Linux desktops. Obtain a **complete source checkout or source archive** containing `pyproject.toml`, `gitron/`, and `scripts/`, then open a terminal in that folder. A repository branch still being filled by a scheduled GITron plan is not a complete installer source.

Before installing, check that Python 3.11 or newer, its `venv` and Tkinter modules, and Git are available. Install any missing modules through your Linux distribution's package manager:

```bash
python3 --version
python3 -m venv --help
python3 -m tkinter
git --version
```

The Tkinter check opens a small test window; close it before continuing. From the complete GITron source folder, run:

```bash
./scripts/install_linux.sh
```

Open **GITron** from the application menu. The installer creates a private virtual environment under `~/.local/share/gitron-app/`, installs the Python dependencies, and registers a desktop launcher. It does not require administrator access. Internet access is needed while downloading dependencies and later when pushing Git commits; plan creation runs locally. A user systemd session runs unattended schedules after activation. The installer caches optional language grammars; whole-file and recorded-checkpoint plans work without parsers.

To upgrade after obtaining a newer complete source version, close GITron and run `./scripts/install_linux.sh` again from that version's folder, then reopen it from the application menu. Your saved plans and snapshots live separately under `~/.local/share/gitron/` by default.

For a first project, use the included `examples/demo_project.zip` and `examples/commit_plan.json` to verify the planning flow. To push commits, configure a repository URL and Git authentication (an SSH key/agent or an HTTPS token available through the OS keyring), then activate the plan. You can review a draft locally without a remote or credentials.

The application uses the requested monochrome palette. **New Project** replaces **Workspace** while creating a plan. Buttons, selections, dialogs, activity cells and the optional local web view use neutral surfaces. Only added/deleted diff text uses muted sage/rose foregrounds.

## Create a plan

1. Choose **New plan**, then select a project folder or ZIP.
2. Select the agent-written JSON plan. If the project contains recorded checkpoints, the plan is optional; checkpoints provide the commit steps.
3. Review schedule settings in the JSON or expand **Edit schedule overrides**. Set a remote now or after reviewing the draft.
4. Choose **Verify & create draft**. Missing files, cycles, unsafe slices, empty commits, secrets and final-tree mismatches stop creation with an explanation.
5. Review messages, dates and exact diffs. Activate the plan to enable the systemd timer and push due commits. **Push next** explicitly pushes an approved commit early using its planned Git dates.

**Import plan** accepts a full GITron backup directly. A clean agent plan opens New Project so you can select its source. Existing saved plans remain available.

Try [demo_project.zip](examples/demo_project.zip) with [commit_plan.json](examples/commit_plan.json). The sample has seven meaningful commits over fourteen days. Unused working days are left empty. Its default dates start November 1, 2026; change them or use schedule overrides.

## Ask your coding agent for a plan

Select **Copy Agent Prompt** after choosing your source, or run:

```bash
python3 -m gitron prompt --source /path/to/project
python3 -m gitron prompt --source project.zip --output agent_prompt.txt
```

Give the prompt to the agent that built your project. It includes a sanitized file manifest, line counts, and top-level symbols for longer supported source files. GITron makes no external request. The supplied master prompt referenced an exact template in Section 4 but did not include that section; the built-in template follows the supplied schema and verification rules.

The prompt has no fixed 21-day timeline. In the desktop app, fill **Edit schedule overrides** before **Copy Agent Prompt** to put your chosen dates and duration in the copied text. For the CLI, add `--start-date YYYY-MM-DD --total-days N` to `gitron prompt`. If no timeline is supplied, the prompt tells the agent to ask you for one. At draft creation, any schedule overrides entered in the app take precedence over dates in the JSON plan; blank overrides use the plan's dates.

## Plan format

```json
{
  "project_name": "order-service",
  "schedule": {
    "start_date": "2026-11-01",
    "total_days": 21,
    "timezone": "Asia/Kolkata",
    "rest_weekdays": [6],
    "weekday_window": ["18:30", "23:15"],
    "weekend_window": ["10:30", "18:30"]
  },
  "auto_include_uncovered": true,
  "commits": [
    {
      "id": "models",
      "phase": "Domain",
      "message": "feat(orders): define Order model",
      "files": [{"path": "src/orders.py", "symbols": ["Order"]}],
      "after": []
    },
    {
      "id": "validation",
      "phase": "Validation",
      "message": "feat(orders): validate totals and verify orders",
      "files": ["src/orders.py", "tests/test_orders.py"],
      "after": ["models"]
    }
  ]
}
```

Each file entry can be a relative path or an object with `path` and one of:

- `symbols`: cumulative top-level declaration names for intermediate snapshots.
- `lines`: `[start, end]`, taking the original file's prefix through the inclusive `end` line. Prefixes must parse and grow monotonically.
- `content`: exact UTF-8 snapshot text, with no AST needed.
- `checkpoint`: a relative snapshot file, including files under `.gitron/checkpoints/`.
- `delete: true`: remove an existing replay file. Recorded checkpoints can represent files deleted before the final source.

The final automatic touch of each source file uses its exact frozen bytes. Explicit payloads must also end at the exact final source. Whole-file binary assets work without language support. `after` accepts commit IDs or unique message prefixes. Same-file operations retain their supplied order; conflicting dependencies fail.

Uncovered configs/manifests attach to the first commit. Other uncovered files attach to the last commit and are listed in warnings. Set `auto_include_uncovered: false` to require explicit assignments. Syntax validation does not guarantee intermediate versions build or pass application tests; supply exact checkpoints when declaration slicing cannot express the intended evolution.

## Record real development checkpoints

```bash
python3 -m gitron snap --source /path/to/project -m "feat(orders): define Order model" --phase Domain
# Continue editing the project, then:
python3 -m gitron snap --source /path/to/project -m "feat(orders): validate totals" --phase Validation
python3 -m gitron create --source /path/to/project
```

Each snapshot stores changed blobs, deletions, executable modes and its actual capture time in `.gitron/checkpoints/`. Ingestion automatically uses recorded steps. The current project must match the final recorded checkpoint; record another snapshot after further edits. Checkpoints prove captured file states, while approved scheduled Git dates are recorded separately from capture and push times.

## CLI

```bash
python3 -m gitron create --source project.zip --plan commit_plan.json --remote git@github.com:USER/REPO.git
python3 -m gitron status PROJECT_ID
python3 -m gitron activate PROJECT_ID
python3 -m gitron worker --project PROJECT_ID
python3 -m gitron verify-remote PROJECT_ID
python3 -m gitron adopt-remote PROJECT_ID
python3 -m gitron delete PROJECT_ID --yes
```

`--source` accepts folders and ZIPs; `--zip` is an alias. `serve` starts the optional loopback view. The native app starts no HTTP server. JSON backups include snapshot bytes; Markdown, CSV and PDF exports are readable reports.

GITron pushes commits to the configured branch; it does not open pull requests. A new scheduled branch that starts with its own root commit has no common ancestor with an existing `main` branch containing a README commit, so GitHub cannot compare them for a pull request. Connecting those histories once establishes a common ancestor for later pull requests in the same repository. After GITron has pushed, external commits that advance its branch without rewriting history are incorporated automatically before the next scheduled push or when a paused plan resumes. The CLI `adopt-remote` command remains available for explicit reconciliation. External files and edits persist unless a later frozen plan action writes the same path; then the planned snapshot takes precedence. Remote history rewrites, symlinks, and submodules still stop execution for review. New projects that do not need a pull request can use an empty remote repository and schedule directly onto `main`.

## Source and execution guarantees

Local folders respect nested `.gitignore` rules plus built-in exclusions. Environment templates and named foundation files are preserved; live secrets stop ingestion. Symlinks are rejected conservatively, including internal symlinks. Limits remain 1 GiB compressed ZIP, 2 GiB retained content, 100 MiB per file, and 100,000 source files. Freezing copies accepted bytes and executable modes on Day 0; subsequent edits, moves or deletion of the original folder cannot alter the approved plan. Capture a quiet working tree: a directory scan cannot atomically snapshot concurrent edits across multiple files.

Whole-file and explicit-checkpoint actions bypass AST parsing. Only selected repeated files are parsed; unsupported slicing requires a checkpoint. Git replay checks real commits, no-op rejection, final file coverage, bytes and modes. The `<50ms` goal applies only to binding an already frozen blob; hashing, copying and Git replay depend on project size and disk speed.

The worker sets author and committer dates to approved scheduled times and keeps operational metadata in SQLite. It waits for network readiness, detects remote divergence, recovers local commits after crashes, and records catch-up status. Activation installs the user timer. Deleting a plan removes its local schedule and snapshots; it does not delete remote commits. HTTPS credentials use the OS keyring or environment; SSH uses the user's agent.

## Verification and compatibility

```bash
python3 -m unittest discover -s tests -v
python3 examples/smoke_test.py
```

The smoke test creates a temporary bare Git remote and verifies all seven supplied commits, final bytes/modes, planned dates and remote status without provider calls. Installed grammar tests run in the application virtual environment. Legacy PDF/provider modules remain for compatibility tests and old Python integrations; desktop, web and CLI creation use only the new local compiler. PyMuPDF is available through the optional `legacy-pdf` extra and is not required for the new workflow.
