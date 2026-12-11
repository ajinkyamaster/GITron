# GITron 0.2 architecture

GITron is a local Linux application. Its creation workflow accepts a directory or ZIP and a supplied JSON plan, or recorded development checkpoints. It performs no provider requests and does not parse workflow PDFs. The optional loopback web view invokes the same compiler as the CLI and desktop.

## Source freezing

`core.ingest_project_source` delegates to `plan_engine.py`. Local directory traversal rejects symlinks and special files, applies built-in exclusions, and uses Git's own `check-ignore --no-index` implementation in an isolated repository to evaluate nested `.gitignore` rules. Preserved foundation filenames override ignore rules, while built-in private-key and environment-file exclusions remain enforced. ZIP ingestion uses the existing bounded extractor, then applies ignore rules and separates `.gitron` checkpoint metadata from publishable files.

Accepted content is scanned for likely secrets, hashed, copied into SHA-256 blobs, and recorded with executable bits in `source_manifest.json`. The raw reference tree is local. Limits and available-resource checks guard large sources. Every subsequent action refers to frozen blobs, so source removal cannot alter execution. Directory capture is a scan, not a filesystem-wide atomic snapshot; users should finish editing before freezing.

## Compilation

`core.verify_and_compile_plan` validates a clean plan, or routes a full backup to the existing JSON importer. The compiler performs a stable Kahn topological sort over explicit `after` edges and implicit same-file ordering edges. Unknown/ambiguous message prefixes, duplicate IDs, cycles and conflicting file order stop compilation.

File coverage is computed before slicing. Missing files are errors. Uncovered manifests/configs join the first commit; other uncovered source, docs and assets join the final commit, with a visible warning. Strict coverage disables this reconciliation. Recorded checkpoints instead require a final snapshot matching the current source.

Whole-file and explicit payload actions bind frozen blobs without AST parsing. For automatic intermediate states, only the affected file is parsed. Python uses `ast`; installed Tree-sitter grammars handle other supported languages. The slicer keeps imports/constants and selected top-level declarations, accumulates selected symbols, or uses a specified line prefix. Unknown symbols, invalid syntax and references to withheld declarations are rejected conservatively. Plain repeated paths divide available declarations across progressive stages. The final automatic action uses the exact original source. Unsupported or overly fine splits require explicit checkpoints; syntax checks cannot prove every intermediate program is runnable.

Explicit UTF-8 content and checkpoint payloads bypass synthetic slicing. Deletions require an existing replay file. Final bytes and modes must equal the frozen source. A temporary real Git repository replays each action, rejects empty commits, and compares final paths, bytes and executable bits. The verifier calls no project hooks, model APIs or PDF parsers.

## Checkpoint recorder and agent prompt

`gitron snap` uses a file lock and atomically replaces its manifest after writing changed content-addressed blobs. Each step records its actual capture timestamp, message, phase, changed hashes, per-file executable flags and deletions. The recorder scans current source but avoids recopying the entire history. Ingestion checks checkpoint hashes and freezes every referenced blob. Recorded steps take precedence over supplied commit entries; supplied schedule settings still apply. Captured timestamps remain in local `checkpoints.json`, separate from scheduled commit and actual push times.

`gitron prompt` and Copy Agent Prompt produce a local manifest with relative paths, sizes, line counts and symbols for longer supported source files. The prompt describes the clean JSON schema, coverage and slicing rules. It never invokes an external agent. The requested exact Section 4 prompt template was absent from the supplied specification, so the included template is derived from its schema and rules.

## Calendar and execution

The schedule supports start/total days or inclusive end date, timezone, rest weekdays, and weekday/weekend windows. The compiler spreads the approved steps over active days. Sessions use deterministic seeded timing with randomized seconds and 15–70 minute spacing. An overfull schedule is rejected rather than squeezing commits into near-identical times. Fewer meaningful steps than working days produces empty working days and a warning.

SQLite WAL stores project metadata, compiled actions, schedules and execution logs. The worker sets both Git author and committer dates to the approved timestamp. Commit messages contain only the approved subject/body. It waits for network readiness, locks against concurrent execution, checks remote divergence, records a local SHA before pushing, and recovers interrupted pushes. Catch-up has a processing state and audit flag, with a consolidated notification. Activation enables the persistent per-user systemd timer. GitHub HTTPS credentials use OS keyring/askpass or the environment; SSH uses the user's existing agent.

The desktop launcher and user timer run the installed Python package in isolated mode, preventing a same-named folder in the launch directory from shadowing GITron. The worker automatically incorporates external fast-forwards and records the adopted SHA in `execution_logs`; `adopt-remote` exposes the same operation explicitly. A timed-out push whose commit is already on the remote is reconciled before replay. An unpublished local commit can be recreated from frozen actions on the new remote parent. Subsequent scheduled commits use the adopted SHA as their parent while earlier GITron commit SHAs remain intact. A planned action overwrites an external edit to the same path; history rewrites, symlinks, and submodules require review.

## Desktop and local web view

`desktop.py` contains the exact requested THEME dictionary. Every surface, selected state, focus border and activity shade uses those neutral tokens. Diff additions/deletions use only the specified muted foregrounds. `dialogs.py` supplies neutral file pickers, prompts and confirmations, avoiding default OS message-box and file-selection chrome. Workspace and New Project are mutually exclusive frames. The setup form scrolls, offers Copy Agent Prompt and optional schedule overrides, and keeps inputs after validation errors. Workspace exposes progress, activity, commit diffs, editing, remote controls and deletion. The local web view mirrors the tokens in CSS variables and separates `/` from `/new`.

Full JSON exports contain all action blobs and can be imported without the original source. Clean agent JSON requires its source. Legacy PDF/provider modules remain callable for older integrations and regression tests, but no new desktop/web/CLI creation route uses them. PyMuPDF is an optional legacy dependency.

## Verification evidence

The suite covers folder ignore rules, secret/symlink rejection, whole-file zero-AST operation, source deletion after freezing, targeted Python and JavaScript slicing, explicit checkpoints, recorded deletions/mode changes, final mismatch rejection, DAG failures, no-op rejection, coverage reconciliation, rest/session timing, backup round trips and neutral UI view separation. The CLI smoke test pushes the seven-step demo to an isolated bare Git remote and compares dates, messages, final bytes and modes. It does not publish to a user's GitHub repository.
