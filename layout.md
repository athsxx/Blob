# Manifold Optical Inspection — UI Architecture & Layout Specification

> **Living Project Ledger (`Manifold-blob` only).**  
> This document is the single source of truth for the visual system, page-to-page navigation, window linkage, hardware camera-state rules, and PyQt6 implementation mapping across the entire standalone desktop application. Update this file whenever any screen, modal, or navigation flow is designed, revised, or approved.

---

## 1. Visual Design System (Locked from Screen 01 v4)

### Core Principles
- **Native Enterprise Desktop Feel (90 / 8 / 2 Minimalist Metrology Rule):** Modeled on Leica / Zeiss Calypso / Braun / WinUI 3 precision instruments. **90%** calm warm-stone (Light) or matte-graphite (Dark) neutrals with `1px` hairlines, **8%** monochrome typography/secondary controls/neutral selections, and **2%** muted purposeful signal accents (no pastel card washes, no `qlineargradient` pills, no multi-colored rainbow toolbars, no emojis).
- **Seamless & Guided:** Every pre-inspection page shares the exact same persistent shell (`Titlebar` + `Linear Step Bar` + `Edge-to-Edge Split Workspace` + `Native Status Bar`) with one anchored bottom wizard footer and a single clear primary action.
- **Official Brand Asset:** [assets/godrej-logo.svg](assets/godrej-logo.svg) rendered inline via `QSvgWidget` at `22px` height (`#7A1F57` in Light Mode, `#ECEEF2` in Dark Mode).
- **Restrained Godrej Plum Accent:** **Only ONE primary CTA per screen** (`Continue`, `Start live inspection`, `Save ROIs`, `Start` / `Resume`), the active step underline, the active step left hairline, and the selected ROI ring (`#C86B9D`) use muted **Godrej Plum** (`#7A1F57` Light / `#9D4478` Dark). All secondary buttons and list/table selections stay strictly neutral monochrome.
- **Typography & Geometry:** System desktop sans (`Segoe UI` / `-apple-system`, `13px` base), tabular monospace (`Cascadia Mono` / `Consolas`) for Prod Orders, Op Nos., counts, FPS, and clocks. Control radius `4px`, splitter strokes `1px`, 100% monochrome vector SVG icons.
- **Runtime Stack:** Python + **PyQt6** (QSS Light/Dark ThemeManager + `QSvgWidget`/`QPainter`), compiled into a standalone Windows `.exe` (`PyInstaller --onedir` + Inno Setup) with `mp.freeze_support()` and in-process return-to-start (replacing `os.execv`).

### Color Tokens (Option A — 16-Token Light & Dark System)

| # | Token | Light Mode (Warm Stone) | Dark Mode (Matte Graphite) | Usage |
|---|---|---|---|---|
| 1 | `bg_base` (`main`) | `#FAFAF9` | `#16171A` | Primary workspace pane, inputs, cards, active cells |
| 2 | `bg_subtle` (`pane`) | `#F2F2EF` | `#1D1F23` | Side panes, step bar, footer, table headers, row hover |
| 3 | `bg_chrome` (`chrome`) | `#EAEAE6` | `#121316` | Native Titlebar, Bottom Status Bar, disabled buttons |
| 4 | `bg_stage` (`camera_bg`) | `#181A1F` | `#121418` | Optical camera stage & ROI canvas backdrop |
| 5 | `border` | `#DCDCD7` | `#2C2F36` | Edge-to-edge `1px` splitters, cards, inputs, secondary buttons |
| 6 | `border_strong` | `#B8B8B0` | `#434752` | Control hover/focus hairlines, active monochrome switches |
| 7 | `text_primary` (`ink`) | `#18181B` | `#ECEEF2` | Primary headings, body text, Dark logo |
| 8 | `text_secondary` | `#52525B` | `#9CA3AF` | Subtitles, labels, secondary buttons, clock |
| 9 | `text_muted` | `#8A8A93` | `#636975` | Inactive steps, placeholders, disabled text |
| 10 | `surface_selected` | `#ECECE8` | `#25282E` | Selected radio rows, table/list selection, active step row |
| 11 | `accent` | `#7A1F57` | `#9D4478` | Single primary CTA per screen, active step underline, Light logo |
| 12 | `accent_hover` | `#631746` | `#AF558A` | Primary CTA hover |
| 13 | `signal_pass` | `#2E6F4E` | `#4EA879` | Muted sage — `PASS` checks/text, laser OK, mapped dot |
| 14 | `signal_warn` | `#9A6B26` | `#C79A4B` | Muted ochre — `Output` dot/hairline, incomplete ROI warning |
| 15 | `signal_fail` | `#A63A3A` | `#C86464` | Muted crimson — `FAIL` text, stray dot, missing-field hairline |
| 16 | `signal_info` | `#2F6690` | `#6BA3CC` | Muted steel — `Insert` dot/hairline |

---

## 2. Persistent Application Shell Anatomy

1. **Bar 1 — Native Titlebar (`44px`):**
   - Left: Official inline Godrej SVG (`height: 20px`) + `Aerospace` | `Manifold Optical Inspection`
   - Right: Segmented `Light | Dark` theme switch + live tabular clock (`HH:MM:SS`) + native window caption controls (`—`, `□`, `✕`). *(On Live Dashboard, compact Job/Manifold badge joins the right/center zone.)*
2. **Bar 2 — Flat 4-Step Workflow Bar (`36px`, visible on Steps 1–3; collapses into Live Control Toolbar on Step 4):**
   - `1. Mode` › `2. Manifold & Job` *(or `2. Rule & Job` in Manual mode)* › `3. Camera Setup` › `4. Live Inspection`
   - Active step marked by a `2px` Godrej Purple bottom border.
3. **Main Content Area (Edge-to-Edge Split Panes):**
   - Separated by crisp `1px` hairline splitters (no rounded outer margin gaps).
4. **Bar 3 — Native Status Bar (`26px`):**
   - Left: Hardware state dot (`Idle — cameras closed` / `Opening cameras…` / `Live — 6/6 streaming`) | Active config path (`config/DALIA`)
   - Right: `Godrej Aerospace · Plant 8` | `v2.0`

---

## 3. Navigation Topology & Camera Hardware Rules

> **Critical Hardware Invariant:** USB camera worker processes (`camera_worker.py`) MUST remain **CLOSED** across Pages 0, 1, 2, and 3 and across all calibration modals (`Assign Camera Faces`, `Place Hole ROIs`, `Diagnostics`). Workers ONLY open upon entering **Page 4 (Live Inspection)**, and MUST be cleanly terminated and joined before returning to Page 0.

```mermaid
flowchart TD
    P0["Page 0: Start & Mode Selection\n(Cameras CLOSED)"]
    P1["Page 1: Manifold & Required Job Details\n(Sequential · Cameras CLOSED)"]
    P2["Page 2: Single-Rule & Required Job Details\n(Manual · Cameras CLOSED)"]
    P3["Page 3: Camera & ROI Setup\n(Cameras CLOSED)"]
    P4["Page 4: Live Inspection Dashboard\n(Cameras OPEN — 6 Workers)"]

    M_ADD["Modal: Add New Manifold"]
    M_ASSIGN["Modal: Assign Camera Faces"]
    M_ROI["Modal: Place Hole ROIs"]
    M_RULES["Modal: Hole Connections Editor"]
    M_MAN["Modal: Manual Check (Pass/Fail)"]
    M_OVR["Modal: Manual Override"]
    M_BUSY["Overlay: Opening Cameras / Busy"]

    %% Proposed New Windows (Section 5)
    P_SUM["[Proposed] Modal: Inspection Summary & Export"]
    P_LOGS["[Proposed] Window: Session History & Audit Logs"]
    P_DIAG["[Proposed] Window: Hardware & Camera Diagnostics"]
    P_PREF["[Proposed] Window: Station Settings"]

    P0 -->|"Sequential + Continue"| P1
    P0 -->|"Manual + Continue"| P2
    P0 -->|"Open setup now"| P3
    P1 -->|"Back"| P0
    P2 -->|"Back"| P0

    P1 -->|"Add new manifold"| M_ADD
    P2 -->|"Add new manifold"| M_ADD
    P1 -->|"Setup needed / checkbox ON"| P3
    P2 -->|"Setup needed / checkbox ON"| P3
    P1 -->|"Setup complete & 3 fields valid"| P4
    P2 -->|"Setup complete & rule + 3 fields valid"| P4

    P3 -->|"Back"| P1
    P3 -->|"Back (if from Manual)"| P2
    P3 -->|"Assign camera faces"| M_ASSIGN
    P3 -->|"Place hole ROIs"| M_ROI
    P3 -->|"Hole connections"| M_RULES
    P3 -->|"Continue to live (3 fields valid + port map OK)"| P4

    P4 -.->|"Handshake"| M_BUSY
    P4 -->|"Manual step active"| M_MAN
    P4 -->|"Override button"| M_OVR
    P4 -->|"All steps done"| P_SUM
    P4 -->|"Return to Start (Stop & Release Workers)"| P0

    P0 -.->|"Optional utility"| P_LOGS
    P0 -.->|"Optional utility"| P_DIAG
    P0 -.->|"Optional utility"| P_PREF
```

---

## 4. Screen & Window Registry (Connected Link Matrix)

| ID | Screen / Window | Type | PyQt6 Source | Camera State | Linked From | Links To | Status | Prototype Artifact |
|---|---|---|---|---|---|---|---|---|
| **01** | **App Shell + Page 0: Start & Mode Selection** | Main Page (Stack 0) | `src/dashboard.py` (`DashboardWindow`, `ModeSelectionPage`) | **CLOSED** | App launch, Page 1/2 Back, Page 4 Return-to-Start | Page 1 (Sequential), Page 2 (Manual), Page 3 (`Open setup now`) | **Designed (v4 + Purple Magnify)** | [screen_01_shell_and_start_v4.html](file:///Users/a91788/.gemini/antigravity/brain/d3220429-4a47-4000-9927-d06128b4db86/screen_01_shell_and_start_v4.html) |
| **02** | **Page 1: Sequential Setup (Manifold & Required Job Details)** | Main Page (Stack 1) | `src/dashboard.py` (`ManifoldSelectionPage`) | **CLOSED** | Page 0 (Sequential), Page 3 Back | Page 0 (Back), Modal 10 (Add Manifold), Page 3 (Setup), Page 4 (Live — requires `Prod Order`, `Op No.`, `Salary Code`) | **Designed (v1)** | [screen_02_sequential_setup_and_add_manifold.html](file:///Users/a91788/.gemini/antigravity/brain/d3220429-4a47-4000-9927-d06128b4db86/screen_02_sequential_setup_and_add_manifold.html) |
| **03** | **Page 2: Manual Setup (Single Rule & Required Job Details)** | Main Page (Stack 2) | `src/dashboard.py` (`ManualInspectionSetupPage`) | **CLOSED** | Page 0 (Manual), Page 3 Back | Page 0 (Back), Modal 10 (Add Manifold), Page 3 (Setup), Page 4 (Live — requires Rule + 3 job fields) | **Designed (v1)** | [screen_03_manual_setup.html](file:///Users/a91788/.gemini/antigravity/brain/d3220429-4a47-4000-9927-d06128b4db86/screen_03_manual_setup.html) |
| **04** | **Page 3: Camera & ROI Setup** | Main Page (Stack 3) | `src/dashboard.py` (`PreInspectionSetupPage`) | **CLOSED** | Page 0 (`Open setup now`), Page 1/2 (first run or setup checkbox) | Page 1 or 2 (Back), Modals 07, 08, 09, Page 4 (Continue — guards port map + 3 job fields + ROI pre-flight check) | **Designed (v1)** | [screen_04_camera_setup_and_modals.html](file:///Users/a91788/.gemini/antigravity/brain/d3220429-4a47-4000-9927-d06128b4db86/screen_04_camera_setup_and_modals.html) |
| **05** | **Page 4: Live Inspection Dashboard** | Main Page (Stack 4) | `src/dashboard.py` (`DashboardWindow`, `StepListPanel`, `InstructionPanel`, `CameraWidget`) | **OPEN (6 workers)** | Page 1, Page 2, Page 3 | Modals 11 (`ManualCheckDialog`, `OverrideDialog`, `SessionBusyOverlay`), Proposed Summary Modal, Page 0 (clean worker stop) | **Designed (v1)** | [screen_05_live_dashboard_and_modals.html](file:///Users/a91788/.gemini/antigravity/brain/d3220429-4a47-4000-9927-d06128b4db86/screen_05_live_dashboard_and_modals.html) |
| **06** | **Global Header & Status Bar (Live Mode Variant)** | Shell State | `src/dashboard.py` | **OPEN** | Active on Page 4 | Displays `MANIFOLD · PROD ORDER · OP NO · SALARY · MODE · STATUS` + Theme Switch | **Designed (v1, inside Screen 05)** | [screen_05_live_dashboard_and_modals.html](file:///Users/a91788/.gemini/antigravity/brain/d3220429-4a47-4000-9927-d06128b4db86/screen_05_live_dashboard_and_modals.html) |
| **07** | **Assign Camera Faces** | Modal Dialog | `src/camera_setup_ui.py` (`FaceAssignWizardDialog`) | **CLOSED** (scans 1-by-1) | Page 3 (`Assign faces…`) | Saves `camera_port_map.json` + `cameras.json` → returns to Page 3 & updates Optical Cell Face Map | **Designed (v1, inside Screen 04)** | [screen_04_camera_setup_and_modals.html](file:///Users/a91788/.gemini/antigravity/brain/d3220429-4a47-4000-9927-d06128b4db86/screen_04_camera_setup_and_modals.html) |
| **08** | **Place Hole ROIs** | Full-Size Modal Dialog | `src/roi_editor.py` (`RoiEditorDialog`) | **CLOSED** (freezes 1 face at a time) | Page 3 (`Place ROIs…`), Modal 10 | Saves `hole_positions_cam0..5.json` → returns to Page 3 & updates ROI readiness | **Designed (v1, inside Screen 04)** | [screen_04_camera_setup_and_modals.html](file:///Users/a91788/.gemini/antigravity/brain/d3220429-4a47-4000-9927-d06128b4db86/screen_04_camera_setup_and_modals.html) |
| **09** | **Hole Connections Editor** | Modal Dialog | `src/rule_editor_ui.py` (`RuleEditorDialog`) | **CLOSED** | Page 3 (`Edit connections…`), Modal 10 | Dry-run diff confirmation → atomic save `connectivity_rules.json` + `.xlsx` import/export → returns to Page 3 | **Designed (v1, inside Screen 04)** | [screen_04_camera_setup_and_modals.html](file:///Users/a91788/.gemini/antigravity/brain/d3220429-4a47-4000-9927-d06128b4db86/screen_04_camera_setup_and_modals.html) |
| **10** | **Add New Manifold** | Modal Dialog | `src/manifold_setup_ui.py` (`AddManifoldDialog`) | **CLOSED** | Page 1 (`New manifold`), Page 2 (`New manifold`) | Creates `config/<folder>/`, launches Modal 09 & 08, refreshes manifold dropdowns | **Designed (v1, inside Screen 02)** | [screen_02_sequential_setup_and_add_manifold.html](file:///Users/a91788/.gemini/antigravity/brain/d3220429-4a47-4000-9927-d06128b4db86/screen_02_sequential_setup_and_add_manifold.html) |
| **11** | **Live Overlays & Modals + Inspection Summary** | Modals / Overlay | `src/dashboard.py`, `src/session_overlay.py` | **OPEN** | Page 4 | `SessionBusyOverlay` (camera handshake), `ManualCheckDialog` (no close `✕`), `OverrideDialog`, Proposed `Inspection Summary & Report Dialog` | **Designed (v1, inside Screen 05)** | [screen_05_live_dashboard_and_modals.html](file:///Users/a91788/.gemini/antigravity/brain/d3220429-4a47-4000-9927-d06128b4db86/screen_05_live_dashboard_and_modals.html) |

### Detailed Spec — Screen 01 (App Shell + Page 0)
- **Layout:** `44px` Titlebar (Official Godrej SVG + `Aerospace | Manifold Optical Inspection` + `Light | Dark` switch + Clock + Window Captions) → `36px` Step Bar (`1. Mode` active, `2. Manifold & Job` / `2. Rule & Job`, `3. Camera Setup`, `4. Live Inspection`) → Edge-to-edge `56% / 44%` split separated by `1px` splitter → `26px` Status Bar.
- **Left Pane (56%):**
  - Heading: `Select inspection mode` + `Cameras stay off until live inspection begins.`
  - Conditional inline `InfoBar`: shown whenever camera port map is incomplete (e.g., Face F unassigned).
  - Radio selection list (`Sequential inspection` default selected, `Manual check (single rule)`): selected row uses Option A neutral `surface_selected` (`#ECECE8` Light / `#25282E` Dark) with `border_strong` hairline and clear radio state.
  - Inline checkbox: `Run camera and ROI setup before opening live view` (auto-checked when Face F / port map incomplete) + `Open setup now` button.
  - Anchored `56px` bottom wizard footer: dynamic next-step summary + single Godrej Plum (`#7A1F57` / `#9D4478`) **`Continue`** button.
- **Right Pane (44%, `bg_subtle` `#F2F2EF` / `#1D1F23`):**
  - Header: `Optical cell face map` + live mapped count (`6 / 6 mapped` green or `Face F unassigned` amber).
  - Pure SVG **Isometric 6-Face Optical Cell Schematic** (clickable/focusable Faces A–F with sightlines & drilled bores).
  - 3 tabular spec rows: `Active manifold` (`DALIA (74 rules)`), `Camera port map` (`6 of 6 faces mapped`), `Capture profile` (`1280 × 800, 5 fps`).
- **Required Data Passed Forward:** `selected_mode` (`"sequential"` | `"custom"`), `force_setup` (`bool`).

### Detailed Spec — Screen 02 (Page 1: Sequential Setup + Modal 10: Add New Manifold)
- **Layout:** Same `44px` Titlebar + `36px` Step Bar (`1. Mode [✓]` › **`2. Manifold & Job`** active › `3. Camera Setup` › `4. Live Inspection`) → Edge-to-edge `58% / 42%` split → `26px` Status Bar (`Mode: Sequential | config/<folder>`, live-updated whenever `Manifold model` changes or a new manifold is created).
- **Left Pane (58%):** `Manifold model` dropdown + `New manifold` / `Rename` / `Delete` actions (opens Modal 10 or renames/deletes custom manifolds while protecting shipped `DALIA`); required monospace inputs `Prod order number *`, `Operation number *`, `Salary code *` with live inline + red-border validation (`missing="true"`); anchored `56px` footer (`Back`, `Camera & ROI setup`, dynamic Godrej Plum primary button: `Start live inspection` when calibrated and `rules > 0`, or `Continue to camera setup` when uncalibrated or `0 rules`).
- **Right Pane (42%):** `Recipe readiness` status (`Ready`, `0 rules — add connections`, or `N ROI missing`), flat 6-face ROI coverage matrix (`Face A..F`), and 3 tabular spec lines including live dynamic `Session log` path preview (`logs/sessions/YYYY-MM-DD_S###_<ProdOrder>_<OpNo>/`).
- **Attached Modal 10 (`AddManifoldDialog`, `600×620`):** Native modal with direct-write `Export blank template (.xlsx)…` (11-point `HOW TO FILL` SOP + non-blocking `A2:A500` / `C2:C500` dropdowns), `Display name *` with live `missing="true"` validation, read-only `config/<slug>/` preview with collapsible `Customize folder ID` override and case-insensitive duplicate/collision guard, 3-source `Start rules from` selector (`Blank`, `Import .xlsx/.xlsm/.csv`, or `Copy existing manifold` excluding `template`), `SessionBusyOverlay` during creation, live `Files to create & next steps` checklist (`manifold_inspection.xlsx`, `connectivity_rules.json`, `hole_positions_cam0..5.json`), post-create input locking, guarded `1. Edit / Load Hole Connections…` (refreshes checklist count on close) & `2. Place Hole ROIs (Faces A–F)…` (guards `0 rules` and offers Face Assignment when port map missing), and `Close` → `Done` (`pageGhost`).
- **Required Data Passed Forward:** `selected_manifold`, `operator_metadata = {prod_order_number, operation_number, salary_code}` (all 3 non-empty).

### Detailed Spec — Screen 03 (Page 2: Manual Single-Rule Setup)
- **Layout:** Same `44px` Titlebar + `36px` Step Bar (`1. Mode [✓]` › **`2. Rule & Job`** active › `3. Camera Setup` › `4. Live Inspection`) → Edge-to-edge `58% / 42%` split → `26px` Status Bar (`Mode: Manual (Single Rule) | config/<folder>`).
- **Left Pane (58%):** `Manifold model` + `New manifold` / `Rename` / `Delete` triggers (Modal 10 + protected `DALIA`), `Input face` (`Face A`–`Face F`) live-filtering `Inspection rule` (including compound faces `A/E`, `A/F`, `C/F` and `[Manual]` rules), `1px` divider, required monospace inputs (`Prod order number *`, `Operation number *`, `Salary code *`) with live inline validation, and anchored `56px` footer (`Back`, `Camera & ROI setup`, dynamic Godrej Plum primary CTA: `Start manual check` when calibrated with rules or `Continue to camera setup`).
- **Right Pane (42%):** `Selected rule path` inspector with execution badge (`Auto · 2.0 s dwell` / `Manual · No timer`), flat optical path diagram (`INSERT LASER` → vertical SVG connector → ordered `EXPECT LIGHT AT` target list with Mandatory/Optional & ROI placed indicators), and 3 tabular spec rows (`Rule ID`, `Logic & timeout`, live `Session log folder`).
- **Required Data Passed Forward:** `selected_manifold`, `custom_rule_id`, `operator_metadata = {prod_order_number, operation_number, salary_code}`.

### Detailed Spec — Screen 04 (Page 3: Camera & ROI Setup + Modals 07, 08, 09)
- **Layout:** Same `44px` Titlebar + `36px` Step Bar (`1. Mode [✓]` › `2. Manifold & Job [✓]` › **`3. Camera Setup`** active › `4. Live Inspection`) → Edge-to-edge `56% / 44%` split → `26px` Status Bar (`Idle — cameras closed | config/<folder>`).
- **Left Pane (56%):** Flat ordered 3-step calibration list separated by `1px` rules (`1. Assign camera faces` → Modal 07, `2. Place hole ROIs` → Modal 08, `3. Hole connections` → Modal 09), inline pre-flight `InfoBar` when `0 rules` or ROIs are missing, and anchored `56px` footer (`Back`, Godrej Plum `Continue to live inspection`).
- **Right Pane (44%):** Dense `.NET DataGrid` (`Face`, `USB`, `ROI File`, `ROIs` for Faces A–F; double-clicking any row opens Modal 08 directly on that face) + `Capture profile` & `Port map file` rows.
- **Attached Calibration Windows:**
  - **Modal 07 (`FaceAssignWizardDialog`, `780px`):** Sequential `Scan cameras`, 3×2 USB snapshot grid (`USB 0`–`5`) with port path & Face `A–F` / `Skip` dropdowns, duplicate-face validation, `Disable unassigned faces` checkbox, `Save assignment`.
  - **Modal 08 (`RoiEditorDialog`, `920px`):** `Face A–F` selector, `Recapture (Space)`, `Add (A)`, `Copy (C)`, `Delete (D)`, `Labels: Clean | # IDs | All (L)`, cursor-centric Zoom/Pan (`1×–8×` mouse wheel, right/middle-drag pan, `− | Fit (0) | +`), hold `H` raw-metal peek, placement dimming lightbox with smart median default radius and fixed top HUD, smallest-area hit test, `#1..#N` bidirectional inspector list (double-click focuses/zooms ROI), `Save ROIs` (atomically writes sibling `ref_cam{0..5}.png` for manifold tracking).
  - **Modal 09 (`RuleEditorDialog`, `940×580` min):** `Add row`, `Remove row`, `Save/Load spreadsheet (.xlsx/.csv)` (respects explicit `Manual` column clears and scopes DALIA legacy aliases to DALIA only), editable 5-column `.NET DataGrid` (`Manual`, `Insert Rod`, `View`, `For Inspection`, `View`), canonical input+output unknown-hole check, `_DryRunDialog` confirmation modal before atomic `connectivity_rules.json` + ROI alignment + `manifold_inspection.xlsx` sync.
- **Guards Before Proceeding to Page 4:** Port map exists + required job fields (`Prod order number`, `Operation number`, `Salary code`) populated + `rules > 0` hard guard + optional pre-flight missing-ROI prompt (defaults to `No`).

### Detailed Spec — Screen 05 (Page 4: Live Inspection Dashboard + Live Overlays & Modals)
- **Layout:** `44px` Live Titlebar (Official Godrej SVG + width-adaptive elided session badge `MANIFOLD · PROD ORDER · OP NO · SALARY` with full tooltip + `MODE` pill + `STATUS` pill + `Light | Dark` switch + Clock) → `44px` Live Command Toolbar (`Start`, guarded `Stop`, single-slot `Pause` ↔ `Resume`, `Override…`, `Voice: On/Off`, segmented `Grid 2×3 | Focus Active`, inline step progress bar, quiet `Start screen`) → Full-bleed 3-column workspace separated by `1px` splitters → `26px` Live Status Bar (`Running — cameras live | config/<folder>`).
- **Column 1 (`276px` ↔ `38px` rail):** Collapsible scrollable step checklist with PASS check, FAIL red tint, Godrej Purple active step highlight, and `[M]` manual step tags.
- **Column 2 (`320px`):** `Prev` / `Step N of M` / `Next` nav (`Next` disabled during active runs), blue-accented `Insert laser into` block, live amber-to-green `Expect light at` list (`signal_pass` green as target holes light up during the `2.0 s` dwell), live verification state, `2.0 s` signal bar + `60 s` timeout countdown bar, inline `Fail`/`Pass` buttons (revealed only while actively running on a manual step), and `PASS` / `FAIL` counters.
- **Column 3 (Flex-1):** Dark optical viewport stage (`#14161A` / `#0E1014`, zero whitespace in Light or Dark mode) with a compact stage header bar (Legend + `Track: On/Off`, `Lock Ref`, `Reset`, `Idle: Rail/Bar`) and 6 aspect-preserved (`KeepAspectRatio`) camera tiles (`Face A–F`) featuring dedicated `24px` dark tile headers (`USB X · Face Y`, `INSERT` / `OUTPUT` / `IN + OUT` / `LASER OK` / `STRAY` badge, elided target hole, tracking offset pill, `fps`). Supports **`Grid 2×3`**, adaptive **`Focus Active`** (`1×1` for 1 active, `17:10` stacked for 2 active, equal `2×2` for 3–4 active + toggleable live Idle Rail or `28px` clickable Idle Health/Stray-Laser Pill Bar), and double-click **Solo Pin `1×1`** (`Esc` to exit). Live rigid `(dx, dy, dθ)` manifold offset tracking runs at `~2 Hz` via Red-channel CLAHE + laser-masked ORB+RANSAC (6-anchor NCC fallback) with laser/hand freeze & `±60 px / ±6°` safety clamps.
- **Attached Modals & Overlays:**
  - `SessionBusyOverlay` (`380px`): `Opening cameras — Face X (n of 6)` determinate progress overlay.
  - `ManualCheckDialog` (`420px`): Deliberately omits `✕` close button (`dashboard.py` invariant); operator must pick `Pass` or `Fail` (no timer).
  - `OverrideDialog` (`400px`): Rule selector + `PASS`/`FAIL` radio + `Apply override`.
  - `Inspection Summary & Report Dialog` (`560px`, Proposed Window A): Verdict banner, 4-field traceability summary, failed/overridden hole table, `Return to start`, `Export report (.csv)`, and `Inspect next unit` (keeps cameras warm).

---

## 5. Recommended Additional Windows & Pages (Standalone `.exe` Readiness)

Because the app is being compiled into a standalone desktop `.exe` (where operators will no longer run terminal scripts or dig through raw folders), consider adding these **5 focused windows/modals** (all strictly optional—we can pick which ones to include):

| # | Proposed Window / Modal | Why It Matters for a Standalone Desktop App | Where It Hooks In | Priority |
|---|---|---|---|---|
| **A** | **Inspection Summary & Report Dialog** | Right now, finishing step 74 only changes a text label. A dedicated completion dialog shows Prod Order, Op No., Salary Code, elapsed time, Pass/Fail/Override table, **Export CSV/PDF Report**, and a 1-click **Inspect Next Unit** button (re-using Prod Order / Op No. without rebooting cameras!). | Auto-opens on Page 4 when all steps complete | **High (Recommended)** |
| **B** | **Session History & Audit Log Viewer** | Lets operators & QA supervisors browse past runs from `logs/sessions/`, search by `Prod Order` / `Op No.` / `Salary Code`, view pass/fail details, and open the session folder without leaving the app. | Quiet button in Status Bar or Titlebar menu (`Logs`) | **High (Recommended)** |
| **C** | **Hardware & Camera Diagnostics Dialog** | Replaces CLI tools (`diagnose_cameras.py`, `show_camera_indices.py`) that disappear in a compiled `.exe`. Lets maintenance scan USB indices, check MJPG 1280×800 FPS, and test offline Voice TTS. | Accessible from Page 3 (`Camera Setup`) & Titlebar menu (only when cameras are closed) | **Medium-High** |
| **D** | **Station Settings / Preferences Dialog** | Persists default theme (Light/Dark), Voice Assistant enabled/rate, step timeout (default 60s), and capture profile (`capture_profile.json`) via clean native controls instead of hand-editing JSON. | Gear icon / menu item in Titlebar | **Medium** |

---

## 6. Revision Log

- **2026-12-07:** Created `layout.md`. Locked **Screen 01 (v4)** with official Godrej SVG (`assets/godrej-logo.svg`), matte Light/Dark enterprise desktop palette, Godrej Purple active-mode highlight + `1.022×` magnification, 4-step guided workflow bar, Optical Cell Face Map right pane, and documented full page/window connection map + 5 proposed standalone-app windows.
- **2026-12-07:** Added **Screen 02 (Page 1: Sequential Setup)** + **Modal 10 (`AddManifoldDialog`)** to registry and detailed spec (`screen_02_sequential_setup_and_add_manifold.html`).
- **2026-12-07:** Added **Screen 03 (Page 2: Manual Single-Rule Setup)** with compound-face rule cascade and Optical Rule Path Inspector (`screen_03_manual_setup.html`).
- **2026-12-07:** Added **Screen 05 (Page 4: Live Inspection Dashboard)** + Live Header Variant + **Modals 11 (`SessionBusyOverlay`, `ManualCheckDialog`, `OverrideDialog`)** + Proposed **Inspection Summary Dialog** (`screen_05_live_dashboard_and_modals.html`).
- **2026-12-07:** Added **Screen 04 (Page 3: Camera & ROI Setup)** + **Modals 07 (`Assign Camera Faces`), 08 (`Place Hole ROIs`), and 09 (`Hole Connections Editor` + Dry-Run Diff)** (`screen_04_camera_setup_and_modals.html`). Full core 11-screen/window UI suite now 100% designed and linked.
- **2026-12-07:** Implemented full PyQt6 Light/Dark enterprise desktop UI across `src/ui_theme.py`, `src/dashboard.py`, `src/roi_editor.py`, `src/camera_worker.py`, `src/camera_setup_ui.py`, `src/rule_editor_ui.py`, `src/manifold_setup_ui.py`, `src/session_overlay.py`, and `src/main.py` (`mp.freeze_support()`, `InspectionSummaryDialog`, `Grid 3×2 | Focus Active`, bounded ROI dragging, live ghost placement preview, high-contrast dual-stroke ROIs + clamped label pills). Verified 45/45 tests passing (`tests/test_ui_revamp_e2e.py` + all legacy regression tests) and pushed to new branch `feat/ui-revamp-v2`.
- **2026-12-08:** Eliminated camera dashboard whitespace by scoping `#cameraGridFrame` QSS, switching equal camera grid to cut-to-cut **`Grid 2×3`** + landscape-preserving **`Focus Active`** on a dark `#14161A`/`#0E1014` viewport stage, upgrading all manifold ROI/banner overlays and camera tile chrome to resolution-scaled crisp white text (with zero change to ROI pixel alignment), and fixing HiDPI `QSvgRenderer` icon clipping in `src/ui_theme.py`.
- **2026-12-08:** Delivered 3 major upgrades via multi-agent engineering + independent QA review: (1) **ROI Editor de-cluttering** (`Clean | # IDs | All` collision-avoiding labels with leader lines, placement lightbox, cursor-centric `1×–8×` zoom/pan, hold-`H` raw peek, smallest-area hit test, `#1..#N` bidirectional list sync, atomic `ref_cam{0..5}.png` save); (2) **Laser-immune rigid manifold offset tracking** (`src/manifold_tracker.py` + `src/camera_worker.py`: 2 Hz Red-channel CLAHE + ORB+RANSAC + 6-anchor NCC fallback, laser/hand freeze & `±60px/±6°` clamps, `<0.05ms` zero-copy `RoiPatchSpec` shift, combined `INSERT | LOOK` banner); (3) **Adaptive Focus Mode & Live Stage** (`1×1 / 2:1 / 2×2` layouts for 1–4 active faces, toggleable Idle Rail / `28px` Stray-Laser Health Bar, dedicated `24px` tile headers, `KeepAspectRatio` zero-distortion rendering, double-click Solo Pin + `Esc`, live `LASER OK` / `STRAY` borders, and stage tracking controls).
- **2026-12-10:** Simplified the entire visual color system to **Option A (16-Token 90 / 8 / 2 Minimalist Metrology Palette: Warm Stone Paper / Matte Graphite + Restrained Godrej Plum `#7A1F57` / `#9D4478`)** across `src/ui_theme.py`, `src/dashboard.py`, `src/roi_editor.py`, `src/camera_worker.py`, `src/camera_setup_ui.py`, and `src/main.py` — removing 90+ redundant hexes, `qlineargradient` badges, rainbow split borders, neon cyan/pink ROI colors, and pastel row/card washes with zero functional changes.
- **2026-12-10:** Completed end-to-end **Add New Manifold, Template/SOP & Engine Read** audit and refinements across `src/manifold_setup_ui.py`, `src/config_loader.py`, `src/connectivity_rules_io.py`, `src/rule_editor_ui.py`, `src/dashboard.py`, `src/main.py`, and `config/template/manifold_inspection.xlsx`: fixed `.csv`/`.xlsm` import crash, silent 0-rule import/launch bugs, `"template"` appearing as a copy source, `slug_manifold_folder_id("---")` & case-insensitive folder collisions, `mark_setup_complete` clobbering other manifolds, `DIA`/`Phi` normalization & DALIA-only legacy alias gating, `HOW TO FILL` 11-step SOP + non-blocking `A2:A500`/`C2:C500` dropdowns, workbook sync on `RuleEditorDialog` save, collapsible Folder ID + live `Files to create` checklist + post-create input locking in `AddManifoldDialog`, live status-bar sync, and strict engine loading (no silent DALIA fallback).
- **2026-12-11:** Created clean production branch `feat/production-v2` and stripped all R&D internal-obstacle/borescope experimental modules and sidecars so production runs strictly binary `PASS`/`FAIL` optical connectivity inspection.
- **2026-12-11:** Completed Phases 1–3 production hardening: pause-safe `StepAdvanceController` + stray-laser dwell gate + per-step verdict map (`M1.1`–`M1.5`); cross-face snapshot protection, dirty-state prompts, lossless `RuleEditorDialog` attribute preservation, and non-destructive `.bak` ROI alignment (`M2.1`–`M2.4`); full mid-session Light ↔ Dark refresh across Pages 0–4, `Rename`/`Delete` manifold lifecycle (with `DALIA` protection), live green `Expect light at` output feedback, single-slot `Pause` ↔ `Resume`, `Stop`/close active-run confirmations, `on_sequence_complete()` chrome transition, and width-elided `1100×720` header badges (`M3.1`–`M3.3`).
- **2026-12-14:** Completed Phase 4 hardware, logging, IPC, and standalone `.exe` hardening (`M4.1`–`M4.3`): per-unit `<ProdOrder>_<OpNo>` session directory slugging + fresh session rollover on `Inspect next unit` + formula-injection-safe `Export report (.csv)` with `DecisionSource`/`OverrideReason`; `capture_profile.json` UVC exposure/gain/WB forwarding + single-pass `CREATE_NO_WINDOW` `Camera,Image` Windows PnP indexer; bounded multiprocessing IPC queues with drain-before-join shutdown, Windows SAPI5 async mid-sentence speech purge, and PyInstaller `get_app_dir()` / `get_bundle_dir()` (`sys._MEIPASS`) frozen-path separation.
- **2026-12-16:** Fixed live-run bugs from shop-floor calibration files: (1) Rule 2+ "Signal verification" bar never appearing — removed the global stray-hole veto from guided `LogicEngine` (concentric `SEC. M-M COUNTER`, dual-view `B/D CENTRE HOLE`, `C/F A23/A24/A3` and shared gallery exits no longer block `MONITORING`; stray holes kept as non-blocking telemetry), synced `monitor_bar` directly to the active tracker in `main.py`, added `InstructionPanel.reset_monitoring_to_waiting()` (also on Pause); (2) oversized/bold camera text — overlays now drawn at 960×600 display resolution with 1px regular-weight labels, idle ROIs ring-only, compact active pills (`Ø`→`D`, no SR. NO.), duplicate bottom INSERT/LOOK/TRK banners removed from video (shown in tile header), lighter tile chrome typography. Added `tests/test_shopfloor_74step_and_overlays.py` (74-step sequential run with concentric/dual-view co-illumination).
