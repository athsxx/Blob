# Audit coverage register

Date: 27 October 2026  
Target: `/Users/a91788/Desktop/Manifold-blob` (working tree, branch `feat/dalia-final-sheet-rulebook`, HEAD `3581208`)  
Auditor: pre-production engineering and application-security review  
Mode: read-only against application code, config, data, and git history. Writes limited to this file and `docs/audit/2026-10-27-preproduction-audit.md`.

`graphify-out/graph.json` is not present (only AST caches). The graph was not built and was not queried.

## Phase log

| Phase | What was inspected or executed | Result | Not done |
| --- | --- | --- | --- |
| 0 Scope | `README.md`, `PRD.md`, `WORKFLOW.md`, `WINDOWS_SETUP.md`, `requirements.txt`, `.gitignore`, `.cursor/agents/cell-handoff.md`, `shop-floor-operator.md`, `inspection-accuracy.md`, `config/capture_profile.json`, `config/cameras.json`, `config/manifolds_registry.json` | Application identified as a local PyQt6 / OpenCV inspection cell. No web server, database, or network client in `src/`. | No shop-floor PC was available. No credentials were used. |
| 1 Architecture | Entry `src/main.py`; imports traced into `dashboard.py`, `logic_engine.py`, `camera_worker.py`, `config_loader.py`, `connectivity_rules_io.py`, `camera_indexer.py`, `capture_profile.py`, `logger.py`. Config files read. | Diagrams and inventories are in the report. | Runtime process list was not taken. GUI was not started. |
| 2 Workflows | Operator sequence from `main.py` and `dashboard.py`, plus CLI scripts at repo root. | Matrix written. Every GUI and camera journey marked NOT TESTED. | `python src/main.py`, `diagnose_cameras.py`, `calibrate.py`, `display_cameras_15fps.py`, `show_camera_indices.py`, `list_mac_cameras.py` were not launched. They open USB cameras or a GUI. |
| 3 Frontend | `src/dashboard.py` stylesheet, override dialog, setup skip, OpenCV fallback class. Contrast of sampled token pairs computed locally. | Static only. | No browser and no Qt session. Keyboard, focus order, and screen reader NOT TESTED. |
| 4 Backend / IPC | `main.py` control handlers, `LogicEngine.update_state`, `add_override`, worker command queue. | No HTTP or IPC socket server. In-process override record shape checked. | Live queue behavior NOT TESTED. |
| 5 Security | Manual input-to-sink review. Bandit. `pip-audit -r requirements.txt`. Secret search without copying values. | Bandit: no medium or high. pip-audit: no known vulnerabilities reported. One unused PIN located, value not recorded here. | semgrep, osv-scanner, safety, npm audit NOT RUN. No exploit payloads. No USB, no fuzz, no load test. |
| 6 Tests | `python3 -m unittest discover -s tests -v` from the repo root. | 5 passed, 0 failed, 0 skipped, 0.105s. | No other test suite exists. GUI and camera tests were not added and were not run. |
| 7 Data | Read-only openpyxl plus `rules_from_spreadsheet` / `LogicEngine.build_guided_sequence` / `unknown_holes_vs_rois` / `roi_names_by_face` against the four workbooks and `config/DALIA`. `git show HEAD:config/DALIA/connectivity_rules.json` and `git diff config/cameras.json`. | 74 rules. Workbook in `config/DALIA` matches those 74. Standardised sheet does not parse. Exact ROI name check: 57/74 rules cannot camera-PASS. | Workbooks were not saved or edited. `.numbers` file was not opened. |
| 8 Performance | Code paths for queues, timers, handshake timeout, FPS lock. | No latency numbers measured on cameras. Unit-test runtime recorded only. | Load test NOT RUN. |
| 9 UI / UX / a11y | Stylesheet token contrast (script below). Button sizes from QSS. Copy from dashboard strings. | Sampled text colors meet WCAG 2.2 AA 4.5:1 except the disabled-button gray, which is exempt. | No operator session. |
| 10 Edge cases | Missing rules, disabled cameras, empty Face F, placeholder port map, headless loop, timeout, pause vs stability clock. Read from code. | Findings AUD-003, AUD-004, AUD-008, AUD-012. | Device-missing and bad-Excel paths were not executed in the GUI. Parser behavior on the real standardised sheet was executed. |
| 11 Test strategy | Derived from the gaps above. | Recommendations only. Nothing implemented. | — |
| 12–14 Triage | Findings classified from the evidence above. | See the report. No fixes applied. | — |

## Commands that ran

| Command | cwd | Outcome |
| --- | --- | --- |
| `python3 -m unittest discover -s tests -v` | repo root | OK. 5 tests, 0.105s. |
| Read-only Python comparisons of rules, ROI names, guided-sequence length, and workbooks (stdin script, no file written) | repo root | 74 rules; sequence 74 with faces A–F and 10 with faces A–B; exact output-name mismatches 57; DALIA workbook parse 74/74; standardised sheet parse 0 rules, 1 error; final check sheet parse 74 rules, 0 errors; override dict has no source field. |
| `git diff -- config/cameras.json` and `git show HEAD:config/DALIA/connectivity_rules.json` | repo root | HEAD enables faces C–F. Working tree sets them `enabled: false`. HEAD and worktree both have 74 rules and the same 57 output-name mismatches. |
| `PYTHONPATH=/tmp/manifold-audit-tools python3 -m bandit -r src calibrate.py diagnose_cameras.py show_camera_indices.py list_mac_cameras.py display_cameras_15fps.py tools -ll` | repo root | Report text: no issues at medium+. Metrics: Low 37, Medium 0, High 0. 10116 LOC. |
| `PYTHONPATH=/tmp/manifold-audit-tools python3 -m bandit -r src calibrate.py tools -f json -o /tmp/manifold-bandit.json` | repo root | 31 low findings. 0 medium. 0 high. Includes a false positive on the word `PASS` in `src/logic_engine.py`. |
| `PYTHONPATH=/tmp/manifold-audit-tools python3 -m pip_audit -r requirements.txt --cache-dir /tmp/pip-audit-cache --progress-spinner off` | repo root | Exit 0. `No known vulnerabilities found`. The requirements file has no pins, so this is not a lockfile result. |
| Local WCAG relative-luminance script on stylesheet hex pairs | repo root | See report section 10. |

Bandit and pip-audit were installed with `python3 -m pip install --target /tmp/manifold-audit-tools` so the project lockfile and `requirements.txt` were not modified. pip printed pre-existing environment conflicts during that install; those packages were not part of this application.

## Explicitly not run

| Check | Why |
| --- | --- |
| `python src/main.py` and every `--cv` / `--no-display` launch | Starts a GUI and, after Continue, opens USB cameras. |
| `diagnose_cameras.py`, `calibrate.py`, `display_cameras_15fps.py`, `show_camera_indices.py`, `list_mac_cameras.py`, `tools/assign_camera_faces.py` | Open cameras or write calibration / port maps. |
| `camera_indexer.resolve_camera_indices` on Windows, and `_verify_index_port_path` fallback | Fallback opens `cv2.VideoCapture`. This host is macOS, where resolution is a no-op. |
| semgrep, osv-scanner, safety, npm audit | Not installed. No `package.json`. |
| Browser / Playwright / screenshots | No safe UI session. Desktop app, not a website. |
| Load, fuzz, and network attacks | Prohibited. No network service to target. |
| Graphify query | `graphify-out/graph.json` does not exist. |
| Domain subagents (cell-handoff, shop-floor-operator, inspection-accuracy, and the others) | Their repo contracts were read. They were not launched. This register and the report are the evidence. |

## Working tree note

The audit measured the files on disk, not a clean checkout. `git status -sb` at the start showed modifications to `config/cameras.json`, `config/DALIA/connectivity_rules.json`, `config/DALIA/dalia_manifold_inspection.xlsx`, and several `src/` modules, plus untracked `tests/`, `config/template/`, `SYSTEM_AUDIT.md`, and `graphify-out/`. `config/camera_port_map.json` and `config/last_session.json` exist and are gitignored. Findings that depend on the dirty camera file are marked as such.
