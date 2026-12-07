# Pre-production engineering and application security audit

Date: 27 October 2026  
Application path: `/Users/a91788/Desktop/Manifold-blob`  
HEAD: `3581208` on `feat/dalia-final-sheet-rulebook`  
Subject: the working tree on disk, with HEAD called out where it differs  
Standards actually used: OWASP Top 10 2021 (mapped onto a local desktop app; web-only categories marked not applicable), OWASP ASVS 4.0 chapters V1, V2, V4, V5, V7, V8, V10, V12, and V14 as a checklist, not a scored certification. OWASP API Security Top 10 2023 was considered and is not applicable: there is no API. CVSS v4.0 scores were not assigned. The actor for the serious issues is the person already at the keyboard, so a remote-exploit base score would not be an honest summary.

# 1. Executive summary

This repository is a local shop-floor inspection program for one drilled manifold family (DALIA). Up to six USB cameras watch faces A–F. The program looks for green laser light inside saved hole ellipses and compares that light with a connectivity rule set. The operator uses a PyQt6 window. Results are appended to local CSV and JSONL files. There is no login, no database, no web server, and no outbound network call in the application code.

**Decision: NO-GO.**

The program cannot yet be the record that a manifold's drilled channels were proved. On the current rule file and the current ellipse files, **57 of 74** rules have at least one mandatory light-out hole whose name is not an ellipse on any camera that is allowed to see it. Those steps cannot reach a camera PASS. Face F has no ellipses at all. The ellipse files still record **320×240**, and the Windows capture lock is **1280×800**. That size difference is not a defect: `src/camera_worker.py` `_sync_roi_scale` fits and centers those saved pixels onto the live frame, and that function is unchanged from `origin/feat/roi-keys-and-sheet-scroll`, the branch already running on the cell. Separately, the working copy of `config/cameras.json` turns faces C–F off. With only A and B enabled, the guided sequence keeps **10 of 74** steps and never tells the operator that the other 64 were removed. A green **ALL STEPS COMPLETE** banner is shown when the list ends, including after timeout failures. **OVERRIDE** can write a PASS into the inspection log that is shaped like a camera PASS, for any rule, with no operator name.

The last commit has the same 57 name mismatches. The disabled cameras are an uncommitted change. Neither tree is ready to accept parts.

What did run: the five unit tests in `tests/` (all passed), read-only comparisons of the workbooks and JSON, Bandit, and `pip-audit` against `requirements.txt`. The GUI was not started. No camera was opened.

# 2. Scope and limitations

## In scope

- Product intent, as written in `README.md`, `PRD.md`, `WORKFLOW.md`, `WINDOWS_SETUP.md`, `NAMING_CONVENTION.md`, and `.cursor/agents/cell-handoff.md`.
- Python entry points, the PyQt6 dashboard, the logic engine, camera workers, Excel/CSV ingest, JSON config, and the local logger.
- The DALIA rules, ROI files, registry, capture profile, port map, and last-session file on disk.
- These workbooks, read only: `config/DALIA/dalia_manifold_inspection.xlsx`, `config/template/manifold_inspection.xlsx`, `DALIA standardised check sheet.xlsx`, `Manifold check sheet final.xlsx`.
- Existing unit tests, Bandit, and pip-audit.
- Git history only as `git status`, `git diff`, and `git show` of the rules and camera files. Git state was not changed.

## Out of scope

- Opening USB cameras, assigning faces, calibrating ROIs, or starting `src/main.py`.
- The live Windows cell, Jetson hardware, and any manifold part.
- `github-profile/` (a personal GitHub readme, not the inspection app).
- `graphify-out/` caches, `__pycache__`, and `SYSTEM_AUDIT.md`. That last file is an older narrative. It still describes 15–30 fps and different camera models. It was not used as evidence.
- `Manifold check sheet final.numbers` (not opened; the `.xlsx` beside it was).
- Editing `docs/planning/` or accepting any planning document. This repo has no `docs/planning/` stack. The audit did not create one.

## Environments

| Item | What was true on 27 October 2026 |
| --- | --- |
| Host of this audit | macOS, Python 3.12.0. Not the shop-floor PC. |
| Packages imported here | OpenCV 4.13.0, NumPy 2.4.6, openpyxl 3.1.5, PyQt6 6.10.2 (Qt 6.10.0). |
| Intended run location, from the cell contract | A Windows PC, `python src/main.py`, six USB cameras, DirectShow, MJPG, 1280×800, software-paced 5 fps. No Docker. |
| PRD hardware | NVIDIA Jetson, Ubuntu, Arducam OV9281, 120 fps. The code does not implement that path as the locked profile. |
| Authn / roles | None. One local operator. A PIN field remains in config and is not checked. |
| Data stores | JSON under `config/`, Excel workbooks, daily files under `logs/`. No SQL database. |
| External services | None in `src/`. |
| Credentials | A 4-digit PIN is stored in plaintext. Files: `src/capture_profile.py` (`DEFAULT_PIN` and the default `admin_pin`), `config/capture_profile.json` (field `admin_pin`), and `.cursor/agents/cell-handoff.md` (the same value written in prose). The value is not repeated in this report. Nothing in the UI compares it. Rotate it if it was ever shared, then delete it. |
| Test data | The DALIA workbook and rules are the real check sheet, not a synthetic fixture. `tests/test_manual_checks.py` uses temporary directories only. |

## Permitted techniques used

Static reading, `git diff` / `git show`, in-process calls that only parse JSON and xlsx, `unittest`, Bandit, and pip-audit. pip-audit and Bandit were installed under `/tmp/manifold-audit-tools`, not into the project.

## Exclusions justified

Generated graph caches, Python bytecode, gitignored logs, and the personal GitHub profile were not treated as the product. Vendored dependency source is not in the repo; only unpinned names in `requirements.txt` were audited.

# 3. Application architecture

## What it is

A single-process Qt application plus one spawned Python process per enabled camera. The parent owns the rule engine and the window. Workers push detection dicts and preview frames through multiprocessing queues. Configuration is JSON. The connectivity list is built from an Excel sheet or typed in the Hole connections dialog.

```mermaid
flowchart LR
  subgraph pc [Shop-floor PC]
    main[src/main.py]
    dash[dashboard.py PyQt6]
    engine[logic_engine.py]
    log[logger.py CSV and JSONL]
    main --> dash
    main --> engine
    main --> log
    dash -->|START STOP OVERRIDE| main
    engine -->|PASS or FAIL| log
  end
  subgraph usb [USB cameras]
    camA[Face A worker]
    camB[Face B worker]
    camN[Faces C to F if enabled]
  end
  xlsx[Inspection xlsx or csv] --> rules[connectivity_rules.json]
  rois[hole_positions_camN.json] --> camA
  rois --> camB
  rules --> engine
  camA -->|result queue| engine
  camB -->|result queue| engine
  camN -->|result queue| engine
  camA -->|display queue| dash
```

## Component dependencies

```mermaid
flowchart TD
  mainpy[main.py]
  dash[dashboard.py]
  engine[logic_engine.py]
  worker[camera_worker.py]
  loader[config_loader.py]
  io[connectivity_rules_io.py]
  idx[camera_indexer.py]
  prof[capture_profile.py]
  assign[camera_assign.py]
  setup[camera_setup_ui.py]
  roi[roi_editor.py]
  rulesui[rule_editor_ui.py]
  manifold[manifold_setup_ui.py]
  mainpy --> dash
  mainpy --> engine
  mainpy --> worker
  mainpy --> loader
  mainpy --> idx
  mainpy --> prof
  dash --> setup
  dash --> roi
  dash --> rulesui
  dash --> manifold
  setup --> assign
  rulesui --> io
  loader --> io
  engine --> io
  roi --> loader
  idx --> assign
```

`dashboard.py` is 2873 lines and constructs the whole shell, the live bar, and the OpenCV fallback. `connectivity_rules_io.py` is the only spreadsheet parser. `logic_engine.py` does not import OpenCV. That split is sound. The live decision path then ignores fields the parser carefully stores (`timing`, and in guided mode the input hole).

## Request flow

There is no HTTP request. The operator flow is:

```mermaid
sequenceDiagram
  participant Op as Operator
  participant UI as Dashboard
  participant Main as main.py
  participant W as Camera workers
  participant E as LogicEngine
  participant L as logs
  Op->>UI: Sequential or Manual, then manifold
  UI->>Main: sig_manifold_selected
  Note over Main: Cameras still closed
  alt setup_complete and port map exist
    UI->>UI: Skip camera setup
  else first run or Redo
    Op->>UI: Assign faces, optional ROIs, optional spreadsheet
  end
  Main->>W: spawn one process per enabled camera
  W-->>UI: ready or fail, up to 90s each on Windows
  Op->>UI: START
  UI->>E: start
  W-->>E: detections on result queue
  E-->>L: PASS or FAIL row
  Op->>UI: OVERRIDE any rule PASS or FAIL
  UI->>E: add_override
  E-->>L: row with no override flag
```

## Data flow and trust boundaries

```mermaid
flowchart TB
  subgraph untrusted [Operator-controlled files]
    sheet[xlsx or csv from a file dialog]
    edit[typed hole table]
  end
  subgraph trust [Same Windows account as the operator]
    rulesjson[connectivity_rules.json]
    roisjson[hole_positions_camN.json]
    cams[cameras.json and port map]
    logs[logs/inspection_DATE.csv and jsonl]
  end
  sheet --> rulesjson
  edit --> rulesjson
  roisjson --> worker[HSV inside ellipse]
  worker --> decision[2 second AND of output names]
  rulesjson --> decision
  decision --> logs
  override[OVERRIDE button] --> logs
```

Trust boundary: the PC account. Anyone who can click the window or edit `config/` can change the rules, the ellipses, and the log. There is no second person, signature, or hash.

## Inventory

| Kind | Inventory |
| --- | --- |
| GUI entry | `python src/main.py`. Flags: `--cv`, `--no-display`, `--skip-indexing`, `--config-dir`. |
| Screens | Start (Sequential / Manual / Redo), manifold list, camera setup (assign, place ROIs, hole connections), live 2×3 tiles with START STOP PAUSE RESUME OVERRIDE and Start screen. Dialogs: face assign, ROI editor, rule editor, manual Pass/Fail, override. |
| CLI, engineer only | `calibrate.py`, `diagnose_cameras.py`, `show_camera_indices.py`, `list_mac_cameras.py`, `display_cameras_15fps.py`, `tools/assign_camera_faces.py`. `WORKFLOW.md` also names `detect.py` and `run_test_suite.py`. Those two files are not in the tree. |
| Rules | `config/DALIA/connectivity_rules.json`: 74 rules, all `logic: AND`, 63 `auto`, 11 `manual`. Timing on every rule is `max_delay_ms` 250 and `min_stable_frames` 3. The engine does not read those numbers. |
| ROIs | `hole_positions_cam0`–`cam4`: 9, 11, 16, 6, 11 circles, each file `calib_width` 320 and `calib_height` 240. `hole_positions_cam5.json` is `{"circles": []}` with no calibration size. |
| Cameras, working tree | A and B `enabled: true`. C, D, E, F `enabled: false`. HEAD has all six `enabled: true`. |
| Registry | Labels DALIA, Manifold 2, and Manifold 3 all use folder `DALIA`. |
| Session | `config/last_session.json`: `setup_complete` true, manifold DALIA. Port map: two entries, faces A and B, `port_path` values `UNKNOWN_PORT_0` and `UNKNOWN_PORT_1`. |
| Integrations | Windows PnP via PowerShell/WMI in `camera_indexer.py` (not used on this Mac). openpyxl for xlsx. No database, no HTTP client. |

## Structural notes

- Coupling: `main.py` both launches workers and implements the step clock, override, and "all steps complete" copy. Those rules are not in the engine, so the unit tests never see them.
- Duplication: `camera_setup_ui.py` and `manifold_setup_ui.py` both spawn `calibrate.py` while a parent process may still hold USB devices.
- Validation: `validate_rules` rejects an empty output list at save time. `LogicEngine.load_rules` does not call it. Guided evaluation does not require the input hole to be one of the detections.
- Privilege: one OS user. OVERRIDE is on the production bar. The cell contract says it stays there for testing.
- Single points of failure: one `result_queue` with no max size (`src/main.py` line 138); one logger thread; one rules file shared by three manifold labels.
- Dependencies: `requirements.txt` lists `opencv-python`, `numpy`, `PyQt6`, `openpyxl`, and a Windows-only `wmi` marker. No pins, no hashes, no lockfile, no CI workflow, no Dockerfile. That matches the "no Docker" note. It also means the shop PC and this Mac are not guaranteed the same builds.

# 4. Workflow coverage

Status values mean what this audit did, not what the code intends.

| ID | Name | Role | Start state | Preconditions in this tree | Actions the code implements | Expected if the sheet were fully wired | Data change | External dependency | Success in code | Failure in code | Test status | Evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| WF-01 | Launch to start screen | Operator | Process start | `config/cameras.json` exists | Window, cameras closed | Mode choice | None | PyQt6 | Start screen | Exit if config dir missing | NOT TESTED | `src/main.py` 188–193 |
| WF-02 | Choose Sequential and DALIA | Operator | Start screen | Registry has DALIA | Signal with mode and label | Rules for that part | `last_session.json` manifold | None | Live or setup | Abort if window closed | NOT TESTED | `src/main.py` 197–211 |
| WF-03 | Skip camera setup | Operator | Port map present and `setup_complete` true | Both are true on disk | `_go_live_or_prep` jumps to live | Setup only when redo | None | Port map file | Live dashboard | — | NOT TESTED | `src/dashboard.py` 1982–1994, `config/last_session.json` |
| WF-04 | Assign faces | Operator | Setup page | Cameras closed | Scan one camera, save port map and `cameras.json` | Six faces mapped | `camera_port_map.json`, `cameras.json` | USB | Map saved | Cancel leaves no map | BLOCKED | Would open a camera |
| WF-05 | Place hole ROIs | Operator | Setup page | One face | Freeze one frame, drag ellipses, save | Names match rules; worker maps a 320×240 file onto the live frame | `hole_positions_camN.json` | USB | File with calib size | Bad click must not exit the app | NOT TESTED | Live mapping is the working branch. The editor was not opened. |
| WF-06 | Load hole connections | Operator | Rule editor | xlsx or csv | Dry-run dialog, then atomic JSON save and `.bak` | Rules match the sheet | `connectivity_rules.json` | openpyxl | 74 rules from the DALIA workbook | Standardised sheet shows a column error and does not save if zero rules | PARTIAL | Parser executed. Dialog NOT TESTED. `src/rule_editor_ui.py` 330–367 |
| WF-07 | Open cameras | Operator | Continue | Enabled cameras | Sequential handshake, 90s budget on Windows | Six tiles | None | USB DirectShow | Workers ready, START enabled | Failed face is logged and the rest continue | BLOCKED | `src/main.py` 475–511 |
| WF-08 | START guided inspection | Operator | Cameras ready | 74 rules, or 10 if only A–B | 2s stability on outputs, 60s clock, manual holes wait | Every channel proved | Log rows | Cameras, rules, ROIs | PASS per step | Timeout writes FAIL and advances | NOT TESTED for the GUI. Engine PASS-without-input covered by unit test | `tests/test_manual_checks.py`, `src/logic_engine.py` 463–508 |
| WF-09 | Manual hole Pass or Fail | Operator | `execution: manual` | 11 such rules | Buttons, no 60s clock | Human check of a hole the camera must not decide | Log row via `add_override` | None | Advances | Ignored if not the active manual step | NOT TESTED in the UI. Order tested | `src/main.py` 672–704 |
| WF-10 | OVERRIDE | Operator | Inspection running | Rule id list filled | Dialog defaults to PASS | A testing aid that cannot be confused with a camera result | Log row, no source field | None | Header updates. Step list does not have to advance | Any rule id accepted | PARTIAL | `add_override` executed in-process. Dialog NOT TESTED |
| WF-11 | STOP / PAUSE / return to start | Operator | Live | Workers alive | Stop resets engine. Start screen relaunches the process after joining workers | USB released | None | USB | New process | Terminate if join times out | NOT TESTED | `src/main.py` 52–79, 892–907 |
| WF-12 | Add manifold | Engineer | Setup UI | Template workbook | Copy template, build rules, registry append | A distinct folder | `config/<id>/` | Disk | New label | Invalid folder id rejected | NOT TESTED | `validate_manifold_folder_id` exists. Registry still points Manifold 2 and 3 at DALIA |
| WF-13 | Headless or `--cv` | Engineer | CLI | Cameras configured | Workers start. Engine `_running` stays false | Decisions still happen | Camera open only | USB | Loop prints nothing decided | Opens devices anyway | NOT TESTED | `src/main.py` 920–967, `LogicEngine.start` only wired to the Qt START signal |

# 5. Functional defects

### AUD-001 — Most connectivity rules cannot be decided from the saved ellipses

- Component: `config/DALIA/connectivity_rules.json`, `config/DALIA/hole_positions_cam*.json`, `src/camera_worker.py` (`load_rois`), `src/logic_engine.py` (`_check_outputs`)
- Severity: CRITICAL
- Confidence: high
- Classification: Verified defect
- Evidence: The worker reports `hole_id` from the ellipse `name` (`src/camera_worker.py` 289–301). The engine looks for `Face_HoleID` using the rule string (`src/logic_engine.py` 364–390). `NAMING_CONVENTION.md` lines 5–9 say those strings must be identical or the step never matches. A read-only check called `roi_names_by_face` and required an exact `hole_id` match on at least one candidate face for every mandatory output. **57 of 74 rules fail that test. 17 pass it.** The same 57 is true of HEAD `3581208`, not only the dirty file. The product's own `unknown_holes_vs_rois` reports **51** rule hole/face pairs with no ellipse, **15 of them on F**. `hole_positions_cam5.json` is `{"circles": []}`. Six ellipse names are in the old underscore form and appear on no current rule: `CENTRE_HOLE`, `SEC_M_M`, `SEC_P_P`, `Ø4_OVAL_HOLE`, `Ø4_ROUND_HOLE`, `Ø6_5_SR_NO_1185_LD_LD`.
- Reproduction: From the repo root, load the rules and ROI names in-process as in the coverage register. Do not open a camera. Count rules whose mandatory outputs lack an exact name on every candidate face.
- Expected: Every light-out hole on the sheet has an ellipse with the same `name`, so a laser in that hole can become a detection.
- Actual: Section names such as `SEC. M-M` are in the rules. The pictures still use names like `SEC_M_M`. Face F has nowhere to see light.
- Root cause: Rules were normalized to the sheet spelling. Ellipse files were left on the previous spelling, and many sheet holes were never placed. `cell-handoff.md` already says not to overwrite coordinates from the new sheet and that a new name has no ellipse until someone places it. That work is not done.
- Business impact: A camera PASS is impossible for those 57 steps. They wait 60 seconds and are recorded FAIL, or they disappear entirely when the face is disabled (AUD-003). A good manifold cannot be cleared. A bad one is not distinguished from a missing ellipse.
- Remediation: On the cell, with cameras closed, rename or replace each ellipse so `name` equals the rule `hole_id`. Keep the existing 320×240 coordinates; the worker already maps them (AUD-002). Place Face F. Refuse START while `unknown_holes_vs_rois` is non-empty for an enabled face. Do not ship a sequence that omits those steps.
- Verification: Re-run the exact-match count and require 0 rules in the "cannot camera-pass" set. Then one witnessed laser pass and one blocked-channel fail per face on the real cell. This audit did not do that witness.

### AUD-002 — Ellipse files say 320×240 while capture is 1280×800

- Component: `config/DALIA/hole_positions_cam0.json` through `cam4.json`, `config/capture_profile.json`, `src/camera_worker.py` `_sync_roi_scale`
- Severity: INFORMATIONAL
- Confidence: high that the mapping is the one on the working branch. The cell operator reports the rings sit on the holes. This check did not film a frame.
- Classification: Informational observation
- Evidence: Each of cam0–cam4 has `"calib_width": 320` and `"calib_height": 240`, and every saved center lies inside that rectangle. `config/capture_profile.json` sets width 1280 and height 800. `load_rois` copies the file's calibration size (`src/camera_worker.py` 276–279). `_sync_roi_scale` (lines 321–336) fits that rectangle onto the live frame with one scale and a center origin. For these two sizes the scale is `800/240 = 3.333`, the fitted width is `1066.7`, and the origin is `(106.7, 0)`. A stored point `(216, 182)` with radius `5` is inspected at `(826.7, 606.7)` with radius `16.7`. Commit `2b642ac` added this fit so a 320×240 drawing would stay on the hole after the picture changed. `git diff origin/feat/roi-keys-and-sheet-scroll -- src/camera_worker.py src/roi_editor.py` is empty, so this branch has the same mapping as that remote branch. `cell-handoff.md` forbids returning capture itself to 320×240. It does not forbid keeping the old ellipse file and scaling it.
- Reproduction: Read the JSON sizes, then evaluate `_sync_roi_scale(1280, 800)` with `_roi_calib = (320, 240)`. No camera required.
- Expected: A file saved at another size is fitted and centered onto the live frame, with no stretch. A file saved at the live size stays 1:1.
- Actual: That is what the worker does. The earlier audit text treated "scale is not 1" as a defect. It is the designed behavior, and the cell is already running it.
- Root cause: The first write-up assumed the ring is correct only when `calib_width` and `calib_height` equal the capture profile. The worker's own comment says otherwise.
- Business impact: None on the current inspection path. Do not recapture these faces just to rewrite the calibration size. One caution: the ROI editor paints saved coordinates in the freeze's own pixels and, on save, writes the freeze size. Opening a 1280×800 freeze and saving without moving the rings would store 320×240 numbers under a 1280×800 label, and the worker would then treat them as 1:1. Leave the files alone while the live rings are right.
- Remediation: None for inspection. Do not add a startup check that rejects a calibration size other than 1280×800.
- Verification: On the cell, the red rings already sit on the holes. A later edit session should save only after the rings have been moved on a freeze of the live size. Not re-filmed here.

### AUD-003 — The working tree turns off four faces and drops their steps

- Component: `config/cameras.json`, `src/config_loader.py` `load_cameras`, `src/logic_engine.py` `build_guided_sequence`, `src/main.py` 295–312
- Severity: HIGH
- Confidence: high
- Classification: Verified defect
- Evidence: Working tree sets `enabled` false for faces C, D, E, and F. `git diff -- config/cameras.json` shows HEAD has them true. `load_cameras` returns only enabled entries. `build_guided_sequence` skips a rule when a mandatory output's faces are all missing (`src/logic_engine.py` 756–760). In-process result: **74 steps** with faces A–F, **10 steps** with faces A–B, **64 removed**. Of those 10, **9** still fail the exact output-name test in AUD-001. The dashboard progress format is the length of the filtered list (`src/dashboard.py` 2326–2333). Nothing in that label says rules were removed. `setup_complete` is true, so the next launch skips camera setup (`src/dashboard.py` 1982–1994).
- Reproduction: Load enabled faces from `config/cameras.json` and call `build_guided_sequence`. Compare with `git show HEAD:config/cameras.json`.
- Expected: A disabled face fails the steps that need it, and the operator is told the inspection is incomplete.
- Actual: Those steps are not in the list. The list can finish.
- Root cause: Filtering was written so a missing face would not block the sequence. The working copy then disabled four faces. The UI treats the remainder as the whole job.
- Business impact: On this tree, most of the DALIA sheet is never offered. A finished session is not a full inspection. HEAD does not disable the faces, but AUD-001 still blocks a true PASS on 57 rules there.
- Remediation: Restore `enabled: true` only after the port map has real Windows paths (AUD-008) and the ellipses exist (AUD-001). If a required face is down, stop with a blocking dialog that lists the dropped rule ids. Do not present a shorter list as the full sequence.
- Verification: With all six enabled, guided length is 74 and the UI states that. With one face forced off in a copy of the config, START stays disabled and names the missing face. Not run on hardware.

### AUD-004 — A finished sequence is announced as complete even when steps failed

- Component: `src/main.py` timeout and manual advance handlers
- Severity: HIGH
- Confidence: high
- Classification: Verified defect
- Evidence: When `advance_guided_step` returns none, both the timeout path and the manual path set the instruction label to `✓  ALL STEPS COMPLETE` in `#2f6b45` (`src/main.py` 616–623 and 694–701). There is no read of how many steps were FAIL. The step list does receive `update_step_result(..., passed=False)` on timeout (line 608), so a careful reader can see red rows. The banner does not depend on them. No part serial, no single accept/reject row.
- Reproduction: Code trace. The GUI was not run.
- Expected: The manifold is accepted only if every required step passed, and the final line says that.
- Actual: The final line is the same green sentence after a run of timeout failures.
- Root cause: End-of-list was implemented as success copy.
- Business impact: The sentence a lead will read from across the bench can be green on a failed part.
- Remediation: One disposition: PASS only if every step in the unfiltered sequence passed and no required face was skipped. Otherwise FAIL, with the failed rule ids. Write that disposition once, with manifold label, part serial, and operator.
- Verification: A unit test that feeds one timeout FAIL and asserts the final status is not the complete-success string. Then one witnessed run. The unit test does not exist today.

### AUD-007 — Guided mode passes on the exit holes and never checks the hole the rod went into

- Component: `src/logic_engine.py` `_update_state_guided`
- Severity: HIGH
- Confidence: high on the code and the unit test. A physical cheat with a laser was not tried.
- Classification: Code-level concern
- Evidence: Lines 491–508 set `signal_valid` from outputs only. The comment says the operator's hand may cover the input. The existing test `test_cameras_do_not_pass_a_manual_hole` sends a detection for output `A14` only and expects PASS for the auto rule (`tests/test_manual_checks.py` 133–145). This audit ran that test. It passed.
- Reproduction: `python3 -m unittest tests.test_manual_checks.ExecutionTests.test_cameras_do_not_pass_a_manual_hole`
- Expected by the PRD: the light that leaves a hole is evidence the channel from the named insert is open.
- Actual: any stable light on the named exit ellipses passes, including light that never entered the insert.
- Root cause: Input checking was removed to avoid false fails, and the test now locks that in.
- Business impact: Pointing the laser at the exit, or a green reflection that sits in the exit ring for 2 seconds, is recorded as connectivity. Manual rules are exempt by design. Auto rules are not.
- Remediation: Require the insert hole to have been dark or unseen is the wrong fix if the hand covers it. Require a positive detection on the exits and a shop fixture that blocks a direct view of those exits, and log that the input was not checked. If the fixture cannot block a direct shot, the record is a leak test only by procedure, and the screen should say so.
- Verification: A bench trial, witnessed, with the laser on the exit only. Expect FAIL once the procedure is honest. Not done here.

### AUD-012 — `--cv` and `--no-display` open workers and never start decisions

- Component: `src/main.py` headless branch, `src/dashboard.py` `OpenCVDashboard`
- Severity: MEDIUM
- Confidence: high
- Classification: Verified defect
- Evidence: `engine.start` is connected only to the Qt START signal (`src/main.py` 632–656). `update_state` returns before a decision when `_running` is false (`src/logic_engine.py` 436–437). The non-Qt loop (lines 920–967) drains the result queue and never calls `start`. `OpenCVDashboard` has no START control.
- Reproduction: Not executed. Starting it would open cameras.
- Expected: The flag either refuses to run, or it runs the same START gate without a preview.
- Actual: The process would start workers and decide nothing.
- Root cause: The fallback loop was left as a frame pump.
- Business impact: An engineer who follows `WORKFLOW.md` for headless logging gets cameras held and an empty inspection log.
- Remediation: Remove the flags from operator docs, or require an explicit `--start` that still refuses to run when AUD-001 is unresolved. Never document them as a production path.
- Verification: A dry test with a fake camera backend that asserts `_running` is true only after a start command and that no `VideoCapture` is constructed. Not present.

### AUD-011 — Three manifold names share one rule folder

- Component: `config/manifolds_registry.json`, `src/config_loader.py` `manifold_folder_for_label`
- Severity: MEDIUM
- Confidence: high
- Classification: Verified defect
- Evidence: The file maps `DALIA`, `Manifold 2`, and `Manifold 3` to folder `DALIA`. README line 147 says the same thing is temporary.
- Reproduction: Read the registry.
- Expected: Each label loads that part's sheet.
- Actual: All three labels load the DALIA sheet and the DALIA ellipses.
- Root cause: Placeholder entries were left in the operator's list.
- Business impact: A part that is not DALIA can be inspected, logged, and finished against the DALIA rules. The log does not even store the label (AUD-009).
- Remediation: Leave only labels whose folder has its own workbook, rules, and ellipses. Reject a label whose folder is shared unless the UI says "same rules as DALIA".
- Verification: The manifold page lists one real part, or each extra part fails closed when its folder is missing. Not clicked through.

# 6. Security findings

OWASP Top 10 2021, applied to this desktop program:

| Category | Result |
| --- | --- |
| A01 Broken access control | No roles. OVERRIDE and spreadsheet save are available to whoever can use the window. AUD-005. |
| A02 Cryptographic failures | No transport. The unused PIN is stored in plaintext. AUD-014. |
| A03 Injection | No SQL. Spreadsheet values are parsed as text. Formula injection into a later Excel open of the CSV is latent. AUD-017. PowerShell in `camera_indexer.py` uses a fixed command list, not operator text. `subprocess` calls that launch `calibrate.py` pass an argument vector, not a shell string. |
| A04 Insecure design | Exit-only PASS, dropped steps, green completion banner. AUD-003, AUD-004, AUD-007. |
| A05 Security misconfiguration | Unpinned dependencies, disabled cameras, placeholder port paths, capture profile ignored off Windows. AUD-008, AUD-013, AUD-018. |
| A06 Vulnerable components | `pip-audit -r requirements.txt` reported `No known vulnerabilities found`. Bandit reported no medium or high. See the test section for the limits of that statement. |
| A07 Identification and authentication failures | Authentication was removed on purpose. The dead PIN is still in the tree. AUD-014. |
| A08 Software and data integrity | Inspection rows can be forged from the UI and by editing `logs/` or `config/`. No signature. AUD-005. |
| A09 Logging failures | Rows omit operator, part serial, manifold label, and whether a human typed the result. AUD-009. |
| A10 SSRF | No user-controlled URL. Not applicable. |

ASVS notes, not a certification: V2 (authentication) is an accepted product waiver only if the physical PC is controlled and the log cannot be forged from the same screen. V5 (validation) fails while ellipse names and rule names diverge. V7 (logging) fails AUD-009. V12 (files) partially passes: rules are written atomically with a `.bak`, xlsx is opened `read_only=True` and `data_only=True` (`src/connectivity_rules_io.py` 957). V14 (config) fails while secrets and production pins sit in JSON.

API Security Top 10 2023: not applicable. There is no listener.

Web headers, CSRF, and CORS: not applicable. There is no browser origin.

### AUD-005 — OVERRIDE writes a camera-shaped PASS for any rule

- Component: `src/dashboard.py` `OverrideDialog`, `src/logic_engine.py` `add_override`, `src/main.py` `handle_override`, `src/logger.py`
- Severity: HIGH
- Confidence: high
- Classification: Verified defect
- Evidence: The dialog defaults the PASS radio to checked (`src/dashboard.py` 1147–1150). OK emits any loaded rule id (`2705–2711`). `add_override` accepts any id and, on PASS, sets `detected_outputs` equal to the expected list (`src/logic_engine.py` 977–1028). An in-process call on rule `FACE_C_F_A3` produced keys `detected_outputs`, `evaluation_time_ms`, `expected_outputs`, `input_hole`, `missing_outputs`, `result`, `rule_id`, `timestamp`. There is no `source` or `override` field. `result` was PASS, `evaluation_time_ms` was 0.0, and detected equaled expected. `handle_override` logs that dict with `log_inspection` (`src/main.py` 661–668) and does not require the rule to be the current step. The CSV columns are Time, RuleID, Result, Input, Expected, Detected, Missing, EvalTimeMs (`src/logger.py` 98–111).
- Reproduction: Import `LogicEngine`, construct it on `config/DALIA/connectivity_rules.json`, call `add_override` with a real rule id and `PASS`, print `to_dict().keys()` and whether detected equals expected. Do not print a PIN. This was done.
- Expected: A human override is a different kind of row, limited to the active step, and cannot be totaled as a camera proof.
- Actual: The daily file cannot tell this PASS from a laser PASS. The system log line says "Manual override", the inspection file does not.
- Root cause: Override reused the camera result object and filled in the holes the camera did not see.
- Business impact: The file that leaves the cell can show a passed channel that was never lit. No second person is required. This is the integrity failure that matters on a one-user bench. It is not a remote vulnerability. A CVSS base score is not reported because there is no network adversary; the severity is about the quality record.
- Remediation: Remove OVERRIDE from the shift build. Keep a separate engineer build if a bypass is still required, and write `source=override` plus a reason. Never copy expected holes into detected holes. Same shape for the 60-second auto-fail, with `source=timeout`.
- Verification: After the change, a test asserts a camera PASS and an override PASS differ by `source`, and the CSV writer emits that column. Re-run `unittest`.

### AUD-006 — The green-laser gate does not use the thresholds written next to it

- Component: `src/camera_worker.py` `GREEN_LASER_SETTINGS` and `detect_green_laser_in_roi`
- Severity: HIGH
- Confidence: high for the code. No frame was scored.
- Classification: Verified defect
- Evidence: The settings dict sets `pixel_thresh` 8, `intensity_thresh` 120, and `dominance_ratio` 1.3 (lines 30–38). The boolean is `pixel_count >= 1` and (`max_green >= 150` or `dominance_ratio >= 1.2`) at lines 416–419. `pixel_thresh` is used only in the confidence score (line 421). HSV `inRange` still uses hue 35–85, saturation minimum 40, value minimum 80 (lines 237–239). Stability then asks for 3 true frames (`min_stable_frames = 3`, line 263) and the engine asks for 2.0 seconds.
- Reproduction: Read those lines. A synthetic mask was not run, because that would not prove the shop lighting.
- Expected: The numbers in the settings dict are the gate.
- Actual: One qualifying green pixel inside the ellipse can set `laser` true for that frame.
- Root cause: The boolean was loosened and the dict was left as documentation.
- Business impact: Shop-floor green light can accumulate a PASS from one pixel inside the ring. The ring placement itself is the scaled 320×240 drawing (AUD-002), which the cell is already using.
- Remediation: Make the boolean use `pixel_thresh`, `intensity_thresh`, and `dominance_ratio`, and add a fixture image with a known dot count that must stay false. Do not raise FPS.
- Verification: A unit test with a hand-built mask: 1 pixel false, 8 pixels and the dominance rule true. Not present. A laser trial on the cell is still required.

### AUD-008 — The port map does not contain real USB port paths

- Component: `config/camera_port_map.json`, `src/camera_indexer.py` `resolve_camera_indices`
- Severity: HIGH
- Confidence: medium. The file was read. The Windows branch was not executed, because verification can open a camera.
- Classification: Verified defect
- Evidence: The gitignored map has two entries, faces A and B, `usb_index_last_seen` 0 and 1, `port_path` `UNKNOWN_PORT_0` and `UNKNOWN_PORT_1`. On Windows, `_verify_index_port_path` compares that string to the PnP instance id (lines 235–244). A miss schedules re-enumeration. If no device path equals `UNKNOWN_PORT_*`, the face is set `enabled: false` (lines 442–446). Faces with no map entry keep the `cameras.json` index (lines 389–393). On this Mac the function returns immediately (lines 346–347) and would not apply that disable. The WMI failure fallback opens `cv2.VideoCapture` (lines 250–257) and was not called.
- Reproduction: Read the port map. Do not call `resolve_camera_indices`.
- Expected: Each face stores the Windows instance id captured by Assign faces, or there is no map and the operator is sent to Assign faces.
- Actual: Placeholder paths sit beside `setup_complete: true`, so setup is skipped and a Windows launch can disable A and B. In this working tree those are the only enabled cameras, so the cell can come up with no workers.
- Root cause: A map was written on a machine that could not read PnP paths, and it was left in the config directory the app will use.
- Business impact: The production PC can refuse every camera, or keep a stale index and show the wrong face on a tile. Wrong face plus AUD-007 is a PASS on the wrong surface.
- Remediation: Delete this map on any PC that is not the cell. On the cell, Assign faces once, confirm the stored paths are PnP ids, and refuse to start when a path is the `UNKNOWN_PORT_` prefix.
- Verification: On the Windows cell only, after a real assign, print the face letter and whether the path starts with `UNKNOWN_PORT_`. Do not paste instance ids into a ticket. This audit did not do that.

### AUD-009 — The inspection file is not a traceable quality record

- Component: `src/logger.py`, `src/main.py` log calls
- Severity: MEDIUM
- Confidence: high
- Classification: Verified defect
- Evidence: `log_inspection` writes the result dict plus a timestamp. The CSV has no operator, part serial, manifold label, software revision, or result source (lines 98–111). Timeout FAIL uses the same `add_override(..., "FAIL")` as a human fail (`src/main.py` 598–602). A search of `src/` found no part-serial or operator field.
- Reproduction: Read `logger.py`. No production log was opened for this audit.
- Expected: Each row can be tied to a part, a person, a build, and a decision source.
- Actual: A row is a rule id and a word.
- Root cause: The logger was built as a debug sink and is now the only record.
- Business impact: Two shifts, two parts, and a timeout cannot be separated after the fact. Editing the CSV is enough to change history. The files are gitignored, local, and unsigned.
- Remediation: One append-only record per part: serial, manifold folder, git revision, face map, rule-file hash, and per step a source of `camera`, `manual`, `timeout`, or `override`.
- Verification: A test builds one record of each source and asserts the columns. Not present.

### AUD-010 — The standardised check sheet is not the workbook the loader accepts

- Component: `src/connectivity_rules_io.py` header aliases, `DALIA standardised check sheet.xlsx`
- Severity: MEDIUM
- Confidence: high
- Classification: Verified defect
- Evidence: `rules_from_spreadsheet` on `DALIA standardised check sheet.xlsx` returned 0 rules and one error: columns `input_hole` and `output_face` could not be mapped. Headers on sheet `RULES` are `Sheet row`, `Sr. No.`, `Insert`, `Insert view`, `For inspection`, `Exit view`, `Overlap`, `Original insert`. Aliases include `insert rod` and `insert view` and `for inspection`, not `insert` and not `exit view` (`src/connectivity_rules_io.py` 99–124). The same function on `config/DALIA/dalia_manifold_inspection.xlsx` returned 74 rules, 0 errors, and a set of canonical rules identical to `connectivity_rules.json`. `Manifold check sheet final.xlsx` returned 74 rules and 0 errors from 151 source rows (notes skipped). The template workbook has headers and no data rows. None of the four files contained a formula cell in the scanned sheets.
- Reproduction: Call `rules_from_spreadsheet` on each path. Read-only. This was done.
- Expected: The workbook named "standardised" either loads or is clearly not an input.
- Actual: Loading it in Hole connections stops with a column error (`src/rule_editor_ui.py` 330–341) if there are no rows. It does not wipe the current file in that branch. The operational workbook is the one that matches.
- Root cause: Two sheet layouts exist. Only one is bound.
- Business impact: A lead who brings the standardised file will think the cell rejected the official sheet. If they then export or retype, they can drift from the 74-rule set that was checked.
- Remediation: Either teach the aliases `insert` and `exit view`, with a test fixture copied from that header row, or print on the standardised sheet that it is not the load file and point to `config/DALIA/dalia_manifold_inspection.xlsx`.
- Verification: A unit test loads a temp workbook with those headers and asserts the same 74 identities. Not added.

### AUD-013 — Dependencies are unpinned and the build is not reproducible

- Component: `requirements.txt`, absence of a lockfile and of `.github/workflows`
- Severity: MEDIUM
- Confidence: high
- Classification: Code-level concern
- Evidence: `requirements.txt` names `opencv-python`, `numpy`, `PyQt6`, and `openpyxl` with no versions. `pip-audit -r requirements.txt` exited 0 and printed `No known vulnerabilities found`. It did not print the versions it resolved. This interpreter had OpenCV 4.13.0, NumPy 2.4.6, openpyxl 3.1.5, and PyQt6 6.10.2. A later `pip install -r requirements.txt` on the cell can select other builds. No CI file exists to repeat the unit tests.
- Reproduction: Read `requirements.txt`. Run the pip-audit command in the coverage register.
- Expected: The cell installs a hashed set that was audited.
- Actual: The audit result does not travel with the repo.
- Root cause: The project was packaged as a short requirements list for a single PC.
- Business impact: A rebuild can change detection or Qt behavior with no failing check.
- Remediation: Pin the four packages and `wmi` to the versions witnessed on the cell, commit a lock or a requirements file with `==`, and run `unittest` plus `pip-audit` on that file before a zip is handed to the floor.
- Verification: A clean virtualenv install from the pin file, then the unit tests, then `pip-audit` printing those versions. Not done here.

### AUD-014 — An unused PIN is still in source, config, and an agent note

- Component: `src/capture_profile.py`, `config/capture_profile.json`, `.cursor/agents/cell-handoff.md`
- Severity: LOW
- Confidence: high
- Classification: Code-level concern
- Evidence: `capture_profile.py` defines `DEFAULT_PIN` and puts `admin_pin` in `DEFAULT_PROFILE` (lines 16–19). `load_capture_profile` rewrites the field (line 48). A search of `*.py` found no comparison of that field to operator input. `cell-handoff.md` states the UI has no PIN and then records the value. Bandit did not flag this constant. It did flag `InspectionResult.PASS = "PASS"` in `src/logic_engine.py` line 70 as a hardcoded password. That hit is a false positive.
- Reproduction: Search for `admin_pin` under `src/`. Do not print the value.
- Expected: No shared secret in the tree if the control was removed.
- Actual: The secret remains in three places.
- Root cause: The PIN screen was deleted and the constant was not.
- Business impact: Low today, because nothing grants access from it. Anyone with the repo still learns a code that used to be the admin code. If a later change wires the field back up, the code is already public.
- Remediation: Delete the field from code, from `capture_profile.json`, and from the agent note. If that code was ever used on the floor, treat it as burned. Do not put a PIN screen back; the cell contract forbids it.
- Verification: Search returns no `admin_pin` and no numeric literal used as a door code. Re-run Bandit and ignore B105 on the word PASS only if the finding text is that false positive.

### AUD-015 — Rule timing is stored and then ignored

- Component: `src/connectivity_rules_io.py`, `src/logic_engine.py`, `src/camera_worker.py`
- Severity: LOW
- Confidence: high
- Classification: Code-level concern
- Evidence: Every rule carries `max_delay_ms` 250 and `min_stable_frames` 3. `format_diff` tells the operator "Timing in the file is stored only. PASS/FAIL still uses the 2 second window." (`src/connectivity_rules_io.py` 722). `LogicEngine.load_rules` builds trackers with `self.stable_window_s`, which `main.py` leaves at the default 2.0. The worker's `min_stable_frames` is the literal 3 (line 263), not the JSON value.
- Reproduction: Read a rule and `load_rules`. Confirmed in the in-process load, which prints `Stable detection window: 2.0s`.
- Expected: The numbers on the rule are the numbers that decide, or they are not written into the file.
- Actual: The file implies a 250 ms / 3-frame gate. The decision is 2 seconds plus a separate 3-frame filter inside the worker.
- Root cause: An earlier contract was kept in JSON after the engine moved to a fixed window.
- Business impact: Someone tuning the sheet will think they changed the inspection. They did not.
- Remediation: Stop writing `timing` until the engine reads it, or read it and test it.
- Verification: A test with two different `min_stable_frames` values changes the worker gate. Not present.

### AUD-016 — Failures are swallowed in camera and UI paths

- Component: multiple `except: pass` sites listed by Bandit B110
- Severity: LOW
- Confidence: medium
- Classification: Code-level concern
- Evidence: Bandit on `src/`, `calibrate.py`, and `tools/` reported 17 `try_except_pass` findings, including `src/camera_worker.py` lines 619, 1089, and 1100, and `src/main.py` lines 56, 61, 67, 520, and 897. Severity in Bandit: low. No medium or high Bandit findings.
- Reproduction: The Bandit JSON summary in the coverage register.
- Expected: A dead camera or a failed USB release is logged with the face letter.
- Actual: Several of those paths continue after an empty handler.
- Root cause: Defensive catches added around device code.
- Business impact: A tile can freeze or a device can stay busy with no row in `system.log`. This is secondary to AUD-001.
- Remediation: Log the exception class and the face at warning level. Do not hide `OSError` from camera release.
- Verification: Re-run Bandit and account for each remaining B110.

### AUD-017 — Spreadsheet text is written onward without a formula guard

- Component: `src/logger.py` CSV writer, `src/connectivity_rules_io.py` `write_connections_workbook`
- Severity: LOW
- Confidence: high that no guard exists. The current DALIA sheet has no formulas.
- Classification: Code-level concern
- Evidence: Hole text is normalized to uppercase and otherwise kept (`normalize_hole_id`). `sheet.append` writes those strings (`write_connections_workbook` around line 1052). The logger writes rule ids and hole ids with `csv.writer` and no leading-character escape. openpyxl does not evaluate formulas on load; `data_only=True` returns cached values. A cell whose text starts with `=` would become a formula when someone opens the exported workbook or the CSV in Excel. The four workbooks scanned had zero formula cells.
- Reproduction: Read the writer. Confirmed zero formula cells in the scan described under AUD-010.
- Expected: Leading `=`, `+`, `-`, and `@` are prefixed before any Excel export.
- Actual: They are not.
- Root cause: The sheet was treated as trusted shop data.
- Business impact: Low while hole names stay ordinary. A crafted workbook could put a formula into the next export. This is not a remote code-execution finding against the Python process.
- Remediation: Prefix those characters on export. Keep `data_only=True` so a formula in an input sheet cannot supply a live value the parser treats as a hole unless Excel has cached it; if the cache is empty, keep today's error path rather than guessing.
- Verification: A temp workbook whose hole is a formula-like string round-trips to a leading apostrophe or prefix. Not added.

### AUD-018 — The PRD and the program describe different machines

- Component: `PRD.md`, `config/capture_profile.json`, `src/main.py` 393–409, `config/cameras.json` `_hardware`
- Severity: INFORMATIONAL
- Confidence: high
- Classification: Informational observation
- Evidence: The PRD specifies a Jetson, Ubuntu, OV9281, 120 fps, and no Docker. `cameras.json` `_hardware.camera_model` is `OV5693 5 MP USB Cam`. The capture profile is 1280×800 MJPG at 5 fps, and `main.py` applies that width, height, fourcc, and fps only when `sys.platform == "win32"`. Other platforms use `cameras.json` fps (the files say 5) inside a preset that does not force MJPG. `cell-handoff.md` is the later contract and matches the Windows path.
- Reproduction: Read those three files.
- Expected: One hardware contract.
- Actual: Two. Only the Windows one is implemented as a lock.
- Root cause: The PRD was not revised when the cell moved to a Windows bench and a 5 fps compromise.
- Business impact: A Jetson deployment would not get the handshake, the fourcc lock, or the hub interleave the Windows cell depends on. This audit's Mac did not, and should not, stand in for that PC.
- Remediation: Rewrite the PRD hardware section to the Windows cell, or implement the Jetson profile on purpose. Do not leave both as current.
- Verification: One document, and a startup log line that prints the profile actually applied. The log line already exists for the Windows numbers (`src/main.py` 366–369). It was not captured from a live run.

# 7. Test execution report

## Unit tests

Command:

```text
python3 -m unittest discover -s tests -v
```

Working directory: `/Users/a91788/Desktop/Manifold-blob`  
Python: 3.12.0  
Result: **5 passed, 0 failed, 0 skipped, 0.105 seconds.**

| Test | Result |
| --- | --- |
| `test_cameras_do_not_pass_a_manual_hole` | ok |
| `test_manual_holes_run_after_every_automatic_hole` | ok |
| `test_new_manifold_gets_the_template_and_rules_built_from_it` | ok |
| `test_one_ticked_light_out_makes_the_hole_manual` | ok |
| `test_reload_keeps_manual_only_for_the_same_hole` | ok |

`tests/` is untracked. HEAD `3581208` does not contain these tests. They cover manual-versus-auto execution only. They do not cover ellipse names, capture size, override records, the completion banner, or cameras. The first test passing is evidence for AUD-007, not evidence that detection works.

No coverage percentage was collected. Coverage was not configured.

## Static security tools

| Tool | Command result |
| --- | --- |
| Bandit  (installed under `/tmp/manifold-audit-tools`) | First run, `-ll`, paths `src`, `calibrate.py`, the diagnostic scripts, and `tools`: displayed issues none; metrics Low 37, Medium 0, High 0; 10116 lines. Second run, JSON, `src`, `calibrate.py`, `tools`: 31 low, 0 medium, 0 high. Notable low ids: B110 (17), B404 (4), B603 (4), B112 (3), B607 (1), B105 (1, false positive on `PASS`), B606 (1). |
| pip-audit | `python3 -m pip_audit -r requirements.txt --cache-dir /tmp/pip-audit-cache --progress-spinner off`. Exit 0. Text: `No known vulnerabilities found`. Requirements are unpinned, so this is not a statement about a lockfile. |
| semgrep | NOT RUN. Not installed. |
| osv-scanner | NOT RUN. Not installed. |
| safety | NOT RUN. Not installed. |
| npm audit | NOT RUN. No Node manifest. |

## In-process data checks (not part of the unit suite)

These were read-only Python calls. They did not write config or open a camera.

| Check | Result |
| --- | --- |
| Rule count and `validate_rules` | 74 rules, 0 validation errors, 0 duplicate ids, all AND |
| Guided length, faces A–F | 74 |
| Guided length, enabled faces A–B | 10 |
| Exact mandatory-output name match | 17 rules can match, 57 cannot |
| `unknown_holes_vs_rois` | 51 pairs |
| DALIA operational workbook vs JSON | 74 and 74, no canonical difference |
| Standardised workbook | 0 rules, 1 header error |
| Final check sheet | 74 rules, 0 errors |
| `add_override` PASS shape | no source field; detected outputs copied from expected |

# 8. Database and data-integrity findings

There is no database and there are no migrations. Integrity is the JSON, the workbook, and the log.

| Topic | Observation |
| --- | --- |
| Schema | Rules are a JSON list. `validate_rules` requires a face, a hole, at least one output, and logic AND or OR. Save is atomic with a `.bak` (`save_rules_atomic`). Load in the engine does not re-validate. |
| Workbook vs rules | The operational DALIA workbook matches the 74 rules exactly, including the 11 manual rows. That part of the pipeline is consistent. |
| Orphans | Six ellipse names match nothing in the rules. 57 rules need an ellipse they do not have. Face F is empty. |
| Shared identity | Manifold 2 and Manifold 3 are not separate data. AUD-011. |
| Normalization hazard | `NAMING_CONVENTION.md` maps `Sec. Z1-Z1 COUNTER` onto `SEC. Z4-Z4 COUNTER`. The code does that (`src/connectivity_rules_io.py` line 51). If those are different holes on the part, they have already been collapsed. This audit did not get a metrology confirmation. Treat it as an open question on the cell, not as a proved collision. |
| Transactions | A crash mid-inspection leaves a partial log and no part-level rollback. START clears engine history (`logic_engine.py` `start`). |
| Duplicates | Current file has unique rule ids. The engine still warns that duplicates keep the first id in the sequence and the last id in the lookup (`load_rules` 300–313). |
| Formula cache | `data_only=True` means a formula with no cached value becomes empty and can drop a row. Current sheets have no formulas. |
| Logs | Unsigned, editable, no part key. AUD-009. |

AUD-001, AUD-009, AUD-010, and AUD-011 are the data findings. No further data defect was proved.

# 9. Performance and reliability findings

No timings were taken on cameras, queues, or the GUI. The unit suite finished in 0.105 seconds and that number is not a performance result.

What the code does:

- Windows handshake waits up to 90 seconds per camera before the next open (`src/main.py` 478). Six failures can block the UI thread's `processEvents` loop for many minutes. Not measured.
- `display_queue` is capped at 24. `result_queue` is unbounded (`src/main.py` 138–139). A stalled UI can retain detection dicts without a limit. Not measured.
- The Qt poll timer is 16 ms (`src/main.py` 890) while capture is 5 fps. That is a UI wake-up, not a camera rate. Acceptable on paper. Not measured.
- Workers are paced at 5 fps on Windows so a hub is not flooded. That is a reliability choice documented in `cell-handoff.md`. This audit did not change it and did not re-benchmark it.
- Pause stops the 60-second countdown, but the stability clock uses `time.time()` and detection state keeps updating while paused (`update_state` updates global state before the pause return, lines 425 and 436). A long pause can either expire the grace period or count toward the 2-second window. Not executed.
- `get_logger` is a process-wide singleton. A second call does not move the directory. Minor.
- Camera open failure does not remove that face from the guided sequence. The step remains and should timeout-FAIL. That is safer than AUD-003's silent drop, and it was not executed.

### AUD-019 — Reliability of the live path is unmeasured

- Component: camera workers and the Qt poll loop
- Severity: INFORMATIONAL
- Confidence: high that it was not measured
- Classification: Informational observation
- Evidence: No camera process was started. No queue depth was sampled from a running app.
- Expected: A witnessed six-camera hour on the cell with the frozen profile.
- Actual: Not run, on purpose.
- Remediation: Do that witness before any go decision. Record open time, dropped-frame counts from the existing face logs, and whether START stayed disabled until ready.
- Verification: The cell log, not this Mac.

# 10. Frontend, accessibility, and UX findings

The GUI was not opened. Findings below are from `src/dashboard.py` and a local contrast calculation. They are not a substitute for a shift on the bench.

Contrast, WCAG 2.2 relative luminance, normal-text AA threshold 4.5:1:

| Pair | Ratio |
| --- | --- |
| `#ffffff` on `#810055` (primary) | 10.17 |
| `#ffffff` on `#2f6b45` (START) | 6.34 |
| `#ffffff` on `#9b2e22` (STOP) | 7.48 |
| `#0e2742` on `#fafaf7` (body) | 14.47 |
| `#5c6158` on `#fafaf7` (clock) | 6.07 |
| `#8a5a12` on `#fafaf7` (warning text) | 5.65 |
| `#8a8580` on `#f3f1ea` (disabled) | 3.23 |

Disabled text is below 4.5:1. WCAG exempts disabled components. The other sampled pairs meet AA for normal text. This is not a full-palette audit and not a rendered-pixel audit.

Shop-floor issues that are about the job, not taste:

- Live START, STOP, PAUSE, RESUME, and OVERRIDE use 12px type and `min-height: 28px` (`src/dashboard.py` 316–324). The mode buttons use 15px and `min-height: 48px`. The controls used every cycle are the smaller ones. Gloves and viewing distance were not tested.
- No `setAccessibleName`, no `setTabOrder`, no documented keyboard map. Qt buttons are focusable by default. A screen reader was not used. Status is NOT TESTED.
- OVERRIDE sits on the same bar as START. AUD-005.
- Three manifold names, one part. AUD-011.
- Setup is skipped because `setup_complete` is true, so a new operator is not shown Assign faces even though the port map is a placeholder.
- `WORKFLOW.md` still tells the operator to run `detect.py` and `run_test_suite.py`, which are not in the tree, and it describes a 2×3 live grid as if all six cameras are the daily path.
- There is no on-screen part serial before START. The person at the bench cannot stamp the casting they just loaded.

Aesthetic notes (plum on warm paper, Godrej shell) are not findings.

# 11. Infrastructure and deployment findings

| Item | Evidence |
| --- | --- |
| Packaging | A source tree and a requirements list. `WINDOWS_SETUP.md` is a Python install note. No installer project was reviewed as a build script in this tree. |
| Container | None. The PRD forbids Docker. Consistent. |
| CI | No `.github/workflows`. Tests do not run on a push. |
| Secrets in git | `config/capture_profile.json` is not gitignored and contains `admin_pin`. `src/capture_profile.py` contains the default. AUD-014. |
| Machine-local files | `config/camera_port_map.json` and `config/last_session.json` are gitignored and present. They change behavior on this machine. AUD-008 and AUD-003. |
| Logs | `logs/*.csv`, `*.jsonl`, and `*.log` are gitignored. `logs/laser_calibration.json` is in the tree from the initial file list; it was not parsed. |
| Network | No application socket server and no HTTP client under `src/`. |
| Account | The Windows user that runs the app is the security boundary. |

Deployment readiness is FAIL until the cell PC is the thing that was witnessed, on a pinned interpreter, with a real port map. The current 320×240 ellipse files do not need to be recaptured for the size change.

# 12. Root-cause analysis

The critical and high defects are one unfinished migration, plus a record that does not protect itself.

The sheet spelling changed to forms such as `SEC. M-M`. The ellipse files still use `SEC_M_M` and never received Face F or the new section holes. The capture size changed to 1280×800 and the ellipse files still say 320×240; the worker scales those files on purpose, and that scale is the one on the working branch (AUD-002). The engine will still start, still filter out faces that are turned off, and still print a green finished line. OVERRIDE then lets a person write the PASS the cameras cannot earn. The unit tests that exist protect the manual-hole feature and the decision to ignore the insert hole. They do not protect the names, the scale, or the log.

The same name mismatch is on HEAD, so committing the dirty tree is not the whole gap. The dirty tree adds a second gap: four cameras off, and a port map full of placeholders, while setup is marked complete.

AUD-006 (one green pixel) is the same story in the detector. The settings that look strict are not the `if` statement. Nobody has a fixture image in `tests/` that would fail the build if that `if` stays loose.

# 13. Remediation roadmap

No fix was applied.

## Immediate containment

Do not accept parts with this tree. Do not copy `config/camera_port_map.json` or `config/last_session.json` onto the cell. Do not treat `logs/` from a trial as a quality record. Keep OVERRIDE off the shift procedure even though the button is still drawn.

## P0

1. Block START unless every mandatory output in the unfiltered sequence has an ellipse `name` equal to `hole_id` on an enabled face. Do not also require the calibration size to equal 1280×800. (AUD-001, AUD-003)
2. Replace the finished banner with a part disposition that fails closed. (AUD-004)
3. Stop writing override rows that look like camera rows. Prefer deleting the button on the shift build. (AUD-005)
4. On the real cell only: delete the placeholder port map, assign faces, place Face F, and rename legacy ellipses. Keep the current 320×240 files while the live rings sit on the holes. (AUD-001, AUD-008)

## P1

1. Make the detector boolean use `GREEN_LASER_SETTINGS`. (AUD-006)
2. Decide, in writing, whether auto steps may pass with no observation of the insert. If they may, show that on the step. If they may not, change `_update_state_guided` and change the unit test. (AUD-007)
3. Add part serial, manifold folder, revision, and `source` to the log. (AUD-009)
4. Remove Manifold 2 and Manifold 3 until they have their own folders. (AUD-011)
5. Delete the unused PIN everywhere it is written. (AUD-014)

## P2

1. Pin dependencies and run the five tests plus pip-audit in a repeatable environment. (AUD-013)
2. Bind or relabel the standardised workbook. (AUD-010)
3. Disable or honestly implement `--cv` and `--no-display`. (AUD-012)
4. Either honor `timing` or stop storing it. (AUD-015)
5. Log the empty `except` paths on the camera release. (AUD-016)
6. Prefix formula-like text on CSV and xlsx export. (AUD-017)

## P3 and later

1. One hardware contract. Retire the Jetson/120 fps PRD or build it on purpose. (AUD-018)
2. Enlarge the live-bar controls after a gloved trial. Do not restyle for taste.
3. Split `dashboard.py` only after the P0 gates exist. A split now would move the defects without closing them.

Compatibility risk: renaming an ellipse does not require a new capture. Recapturing, or saving the ROI editor on a 1280×800 freeze without first moving the rings into that freeze, would replace a mapping the cell already trusts. Changing the detector thresholds can turn current PASSes into FAILs; that needs a laser witness before the floor depends on it.

# 14. Verification plan

Do not add these tests as part of this audit. When someone fixes the defects, the checks are:

| Gate | Check |
| --- | --- |
| Names | Exact-match count of mandatory outputs against ellipse names is 0 failures. `unknown_holes_vs_rois` is empty for enabled faces. |
| Scale | A 320×240 file on a 1280×800 frame uses scale `10/3` and origin `(106.7, 0)`. A file already saved at 1280×800 stays 1:1. Do not fail the shift because the stored size differs. |
| Faces | `cameras.json` enables the faces the sequence needs. A missing face blocks START and lists rule ids. |
| Disposition | A fixture sequence with one FAIL does not render the green complete sentence. |
| Override | Shift build has no OVERRIDE, or the log `source` is `override` and detected holes are what the camera sent. |
| Detector | Mask fixtures for the published thresholds. |
| Insert hole | A written, tested rule for whether the input detection is required. |
| Port map | On the cell, no path with the `UNKNOWN_PORT_` prefix. |
| Workbook | Unit test for the operational headers and, if still required, the standardised headers. |
| Pins | Clean venv, pinned install, `unittest`, `pip-audit` on that pin file. |
| Witness | One good DALIA part and one known blocked channel, six cameras, frozen profile, serial written on the record. This audit cannot sign that witness. |

Regression: re-run `python3 -m unittest discover -s tests -v` and update `test_cameras_do_not_pass_a_manual_hole` if the input-hole rule changes. Do not delete it to stay green.

# 15. Readiness assessment

| Dimension | Status | Evidence | Outstanding risk | Confidence |
| --- | --- | --- | --- | --- |
| Functional correctness | FAIL | 57/74 rules cannot camera-PASS on exact names. Face F empty. Working tree keeps 10 steps. The 320×240 files are scaled onto 1280×800 by the working branch's fit. | A good part cannot be cleared by the cameras, because of names and missing faces, not because of the stored ROI size. | high |
| Security | FAIL | No remote surface, and that part is fine. The quality record can be forged from OVERRIDE, and a PIN sits in the tree. | Dishonest or mistaken PASS rows. | high |
| Data integrity | FAIL | Operational workbook matches the 74 rules. Ellipses, Face F, shared manifold labels, and the log schema do not. | Sheet and pictures disagree. | high |
| Performance | NOT TESTED | No camera run, no queue measurement. Unit tests took 0.105s and that is irrelevant. | USB behavior on the cell is unknown to this audit. | high that it is untested |
| Reliability | PARTIAL | Code shows timeout-fail if a face stays in the sequence, silent drop if it is disabled, and an unmeasured handshake. | Placeholder port map may disable the only enabled cameras on Windows. Not executed. | medium |
| Accessibility | PARTIAL | Sampled live colors meet WCAG 2.2 AA except disabled text. No screen reader, no keyboard pass, no glove pass. | Live controls are 12px / 28px min-height. | medium |
| Maintainability | PARTIAL | Engine and parser are separable. `dashboard.py` is 2873 lines and `main.py` owns the step clock. Five tests, untracked, narrow. | The next change can miss the log and the banner. | high |
| Deployment readiness | FAIL | No pin file, no CI, PRD disagrees with the Windows lock, port map is not a real map. | A zip of this tree is not a cell build. | high |
| Test coverage | FAIL | 5/5 tests passed. They do not touch the critical path above. No coverage tool was run. A percentage is not claimed. | Green tests can coexist with AUD-001. | high |

# 16. Final go / no-go

**NO-GO.**

This does not become a GO by re-running the five unit tests, by enabling faces C–F in `cameras.json`, or by clicking START on this Mac.

It becomes a CONDITIONAL GO only when all of the following are true, each with evidence from the Windows cell rather than from this audit:

1. Every mandatory light-out hole has an ellipse whose `name` is exactly the rule `hole_id`, including Face F, and a script prints 0 mismatches.
2. The existing ellipse coordinates stay on the holes under `_sync_roi_scale`. A still from each camera shows the ring on the hole. Rewriting every file to `calib_width` 1280 is not required.
3. The port map has real PnP paths, `setup_complete` is only set after that assign, and no face the sequence needs is `enabled: false`.
4. The finished state is a part-level PASS or FAIL, and a failed step cannot produce the green complete banner.
5. The shift build cannot write a camera-shaped PASS from OVERRIDE.
6. A witnessed good part and a witnessed blocked channel are on a log row that includes serial, manifold, revision, and source.
7. Dependencies are pinned to the interpreter that ran that witness, and `unittest` is green on that pin.

Until those exist, the honest status is NO-GO. The parser, the atomic rule save, the manual-hole ordering, and the absence of a network listener are real strengths. They do not inspect the manifold.
