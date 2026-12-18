# GITron design and implementation status

Source: `../docs/GITron System Architecture and Implementation Design Specification.pdf` (six pages, version 1.0), plus the requested five-phase remediation plan.

## Assessment

The local archive replay app is worth building for **reviewable, deterministic history planning**. Its storage, replay, and remote divergence checks provide a solid base. The user-facing promise must remain precise: a finished ZIP cannot prove the chronology of the original development, and an intermediate syntactically valid commit may still fail its build or tests. A small source tree may lack enough meaningful changes to fill a long schedule.

## Requirement status

| Master prompt | Local verification | Still unverified or deliberately limited |
| --- | --- | --- |
| A · PDF dossiers | Real `pdftotext` fixture plus mocked PyMuPDF bookmarks, spans, tables, and OCR status; prose changes alignment and weights | Installed PyMuPDF and real scanned PDFs; summaries and phase weights are extractive heuristics |
| B · code profiles | Python AST, cross-language import tests, secret scanner, source/test pairing | Installed grammar-pack parsing across every language; complete call graphs and non-Python docstring coverage |
| C · alignment and slicing | PDF-to-file tests, multi-stage Python syntax, mocked Go parser gate, final Git tree bytes and modes, manifest stages | Safe cuts may be unavailable; no guarantee every active day is filled or every intermediate repository builds |
| D · provider narratives | Offline differentiation on two projects; five mocked provider transports and deep-context prompt assertions; subject uniqueness and editing gates | Real provider calls and human review of narrative quality; universal distinct vocabulary across arbitrary projects cannot be guaranteed |
| E · scheduler and worker | Rest/session tests; local bare-remote catch-up proves exact planned author and committer dates, clean messages, retry and audit behavior | Actual user systemd session, OS keyring backend, network recovery, GitHub authentication and contribution display |
| F · desktop and exports | Static/UI-controller checks, calendar/diff/export/import tests; 37 automated tests and a local 18-commit smoke run | Native GUI rendering and PyInstaller launch on a graphical Linux desktop |

The suite verifies local behavior and mocked optional integrations. It does not justify claiming that every requirement has passed end-to-end acceptance.

| Area | Implemented | Remaining validation or limit |
| --- | --- | --- |
| Local architecture | Styled Tkinter desktop app, application-menu launcher and icon, optional loopback UI, SQLite WAL and disk SHA-256 snapshots; install/build scripts | Linux desktop and user-level systemd are required; PyInstaller bundle not built in this environment |
| Ingestion | ZIP path/size/symlink checks, environment templates retained, heuristic content secret checks; 1 GiB compressed/2 GiB retained source policy | Scanner is not exhaustive; large plans remain memory intensive |
| PDF workflow | Full section prose, entities, extractive summaries, effort weights, table extraction, merged bookmark/typographic headings, and OCR fallback with status | PyMuPDF and real scanned PDF OCR need testing on an installed desktop; heading choice, summary quality, and effort estimates remain heuristic |
| Structural analysis | Python AST plus optional grammar-pack profiles for JS/TS, Go, Rust, Java, C/C++, Ruby, PHP, SQL, HTML/CSS; import links and test pairings | Grammar pack could not be installed here; fallback patterns have less coverage than AST parsing, and a complete cross-language call graph is not implemented |
| Evolutionary slices | Up to three syntax-checked top-level prefixes and an exact final snapshot for Python and other supported languages when a grammar is available; incremental requirements, package, pyproject, and README snapshots | Syntax validity only; no automatic build/test gate or method-body evolution; many files have no safe split and remain whole |
| LLM planning | Five provider adapters; PDF dossier and rich profile prompts; project fingerprint, phase weights, summaries, assignments, domain-specific messages and stage advice; offline mode | Provider transports are mocked in tests; real model response quality, latency, cost and API access need a live pilot |
| Timeline | Default Sunday rest, configurable rest weekdays and windows, optional organic breaks, weighted PDF phase windows, diff-proportional coding sessions, move-day action | No drag-and-drop; meaningful changes may not fill every day |
| Replay gate | Every step becomes a scratch Git commit; final bytes and executable bits checked; intermediate slices syntax checked | No universal intermediate runtime guarantee |
| Execution | Scheduled Git author/committer dates, exact approved messages, remote-head check, SHA recovery, retry, catch-up status and digest, execution logs | Real GitHub and desktop notification pilot pending |
| Background timer | Activation installs and enables a user systemd timer, immediately pushes due commits, and reports timer/push errors; boot and ten-minute triggers; network readiness backoff | User manager and keyring must work in the actual login session |
| Authentication | Existing SSH or GitHub HTTPS PAT stored in OS keyring and supplied by a token-free askpass script | Keyring backend availability in the timer session must be tested |
| Review and exports | Native heatmap/diffs/editing, JSON/Markdown/PDF/CSV export, JSON reimport with syntax, subject, window, dependency, and replay gates | JSON omits the source workflow PDF; no UI for intra-day drag ordering |

## Design choices

1. The LLM receives **structural metadata**, not source bytes, and does not generate intermediate source. Local AST boundaries supply partial file snapshots. This keeps the terminal tree exact and avoids fabricated code.
2. The scheduler assigns source-derived steps to weighted workflow phases and selected working days. It warns rather than adding empty or cosmetic commits when the project has too few valid steps.
3. Both Git author and committer dates use the approved scheduled timestamp. Local SQLite stores the execution time, outcome, SHA, and catch-up flag. No tracking trailer is appended to public commit messages. These are generated dates and should not be represented as proof of the original development process.
4. The worker never force pushes. It compares the remote head before pushing and verifies it afterward. On divergence it pauses; a locally created commit is reconciled after a crash before retrying.
5. JSON reimport is a new draft. It validates content hashes and paths, checks dependency order, and replays the imported sequence before allowing review.

## Next acceptance gates

1. Install declared dependencies on a networked Linux desktop and run the tests plus a real Python/TypeScript sample. Check PyMuPDF heading extraction and Tree-sitter grammar compatibility.
2. Create a draft with a real key for each selected provider through the masked New plan field. Inspect token use, latency, phase quality, import order, and commit messages. No key belongs in source, JSON, or chat.
3. Use a genuinely empty GitHub test branch with configured Git author identity. Push one commit first, inspect `git log --format=fuller`, file contents, and worker audit log, then allow the timer to process later commits.
4. Verify the OS keyring can answer Git askpass when invoked by the `systemd --user` service, and test a boot/offline catch-up on the actual machine.
5. Build and launch the PyInstaller bundle on a Linux desktop; confirm its icon, timer command, Git askpass, PyMuPDF, and Tree-sitter grammars work after moving the bundle to a stable install path.

Until those gates pass, the system is a locally tested prototype rather than a proven unattended GitHub workflow.
