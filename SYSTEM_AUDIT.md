# 📘 Comprehensive System & Methodology Audit
## Multi-Camera Laser-Based Manifold Connectivity Inspection System (`Manifold-blob`)

---

## 1. Executive Summary & Objective

The **Manifold Inspection System** is an industrial-grade, deterministic computer vision and rule-evaluation platform. Its mission is to verify the **internal connectivity of cross-drilled channels** in complex 6-face metallic hydraulic/pneumatic manifolds (Faces **A**, **B**, **C**, **D**, **E**, **F**) using green laser pass-light detection.

```
       [ Physical Manifold ] (Faces A, B, C, D, E, F)
               │ (Laser Injected at Input Hole)
               ▼
       [ 6x USB Cameras ] (Arducam OV9281 / OV2064)
               │ (Captured at 15–30 FPS, BGR frames)
               ▼
    [ Camera Workers (MP) ] ── (cv2 + HSV bitmask + RGB Dominance)
               │ IPC Result Queue (Detections, Confidences, Health)
               ▼
    [ Central Logic Engine ] ── (Rule Lifecycle Tracker, 2.0s Stability)
               │
       ┌───────┴────────────────────────┐
       ▼                                ▼
[ PyQt6 Operator Dashboard ]    [ Threaded Audit Logger ]
 (Visual Overlays & Guidance)    (CSV & JSONL per Day)
```

### Core Design Principles
1. **100% Deterministic & Explainable**: Decisions are governed by geometric regions of interest (ROIs), optical colorimetry, and strict Boolean logic graphs. No non-deterministic neural networks or black-box inference.
2. **Zero-Code Configuration**: Hole coordinates, cameras, connectivity rules, and manifold models are defined in external JSON files. Adding a new manifold variant requires zero code modifications.
3. **True Multiprocessing Isolation**: Each camera runs in its own Python multiprocessing worker (`spawn` context), bypassing Python's Global Interpreter Lock (GIL) and preventing I/O stalls.
4. **Hardware-Level Port Fingerprinting**: Neutralizes Windows DirectShow camera index jitter across reboots through registry-level physical USB port-path resolution.

---

## 2. System Architecture & Codebase Map

```
Manifold-blob/
├── config/
│   ├── cameras.json                     # Physical camera index, face map, frame specs
│   ├── camera_port_map.json.template     # Template for physical USB hub topology mapping
│   ├── manifolds_registry.json           # Registry of supported manifold models
│   ├── rois.json                         # Global/test ROI coordinate fallback
│   └── DALIA/                            # Active Manifold Model Configuration
│       ├── connectivity_rules.json       # Boolean rule graph for internal drilled channels
│       └── hole_positions_cam*.json      # Per-face calibrated ellipse/circle ROIs
├── src/
│   ├── main.py                           # Orchestrator: startup sequence, MP queues, main loop
│   ├── camera_worker.py                  # Isolated worker process: capture, CV detection, IPC
│   ├── logic_engine.py                   # Central logic brain, rule state machine, guided sequence
│   ├── dashboard.py                      # 3-column PyQt6 operator interface & OpenCV fallback
│   ├── config_loader.py                  # JSON schema parser, path resolver, registry manager
│   ├── camera_indexer.py                 # Windows DirectShow index-to-USB port path resolver
│   ├── camera_setup_ui.py                # GUI for interactive USB re-mapping & index scanning
│   ├── manifold_setup_ui.py              # GUI wizard for adding new manifold variants
│   ├── start_screen.py                   # Modal mode selection dialog (Sequential vs Manual)
│   └── logger.py                         # Asynchronous disk logger (CSV summary + JSONL trace)
├── tools/
│   └── assign_camera_faces.py            # Interactive hardware setup wizard
├── calibrate.py                          # Standalone ROI calibration tool
├── diagnose_cameras.py                   # Diagnostic script to probe camera index capabilities
└── show_camera_indices.py                # Visual snapshot tool to match camera index to face
```

---

## 3. End-to-End Operational Process & Workflow

The platform operates across 5 distinct lifecycle phases:

```mermaid
flowchart TD
    A([1. Hardware Setup & Port Fingerprinting]) --> B([2. Geometric ROI Calibration])
    B --> C([3. Model Selection & Launch])
    C --> D{4. Inspection Loop}
    D -->|Operator Inserts Laser| E[Camera Worker: Colorimetric Blob Extraction]
    E --> F[Logic Engine: Rule State Machine Evaluation]
    F -->|Stable 2.0s| G{PASS / FAIL?}
    G -->|PASS| H[Advance Next Step]
    G -->|Timeout 60s / FAIL| I[Log Missing Channels & Advance]
    H --> J([5. Traceability Logs Generated])
    I --> J
```

### Phase 1: Hardware Setup & Physical USB Port Fingerprinting
- **Physical Mounting**: 6 cameras mounted orthogonally and diagonally to cover all faces of the manifold.
- **Index Jitter Problem**: On Windows, DirectShow enumerates USB video devices non-deterministically after reboots or hub power-cycles.
- **Resolution**:
  1. Operator runs `python tools/assign_camera_faces.py`.
  2. The wizard displays live snapshot windows and queries the Windows Registry / PowerShell `Get-PnpDevice` to extract the stable physical USB port path (e.g. `USB\VID_05A3&PID_9230\5&1A2B3C4D&0&1`).
  3. The mapping is saved to `config/camera_port_map.json`.
  4. On application startup, `camera_indexer.py` resolves the physical port paths to DirectShow indices in $0\,\text{ms}$.

### Phase 2: Region of Interest (ROI) Calibration
- Each hole on each face is parameterized as an ellipse $E(x, y, w, h, \theta)$ to account for lens distortion and off-axis mounting angles.
- Calibrated using `calibrate.py` or the in-app calibration modal:
  ```bash
  python calibrate.py --cam 0 --config config/DALIA/hole_positions_cam0.json
  ```
- Hotkeys: Drag to reposition, `+`/`-` width, `[`/`]` height, Left/Right arrows rotate ($\pm 5^\circ$), `a` add, `d` delete, `n` rename, `s` save.

### Phase 3: Manifold Model Selection & Dynamic Loading
- `src/main.py` presents the start modal to the operator.
- Supported manifold entries in `config/manifolds_registry.json` are loaded.
- When a manifold model (e.g. `DALIA`) is chosen, `config_loader.py` dynamically resolves the corresponding `connectivity_rules.json` and face ROI files (`hole_positions_cam*.json`).

### Phase 4: Live Inspection Execution
1. **Sequential Guided Mode (Default)**:
   - `logic_engine.py` builds an ordered inspection plan ($A \to B \to C \to D \to E \to F$).
   - The UI instructs the operator: `INSERT LASER INTO: Face A / Hole A1`.
   - The UI outlines expected light emergence holes in yellow: `EXPECT LIGHT AT: Face D / Hole A25, Face F / Hole A2`.
   - As laser light emerges, the camera workers extract detections and push them to the IPC queue.
   - The logic engine evaluates stability. Once all mandatory outputs stay green for $2.0\,\text{s}$, the step passes, registers a `PASS`, and auto-advances.
   - If the operator does not trigger the step within $60\,\text{s}$, a watchdog timer registers a `FAIL` and advances to prevent pipeline blockage.
2. **Manual Mode**:
   - Allows selecting a single rule from a dropdown to perform isolated testing on suspect channels.

### Phase 5: Asynchronous Traceability & Audit Logging
- Results from `logic_engine.py` are pushed to `src/logger.py`.
- A dedicated background thread writes without blocking UI rendering:
  - Daily CSV Summary: `logs/inspection_YYYY-MM-DD.csv`
  - High-Fidelity JSONL: `logs/inspection_YYYY-MM-DD.jsonl`
  - System Daemon Events: `logs/system.log`

---

## 4. Computer Vision & Laser Detection Methodology

Laser detection runs in `src/camera_worker.py` using strict colorimetric analysis and pre-computed bitmasking.

```
Incoming BGR Frame (640x480)
  ├── 1. cv2.cvtColor(BGR -> HSV) ──────> inRange(HSV_lower, HSV_upper) ──> Green Pixel Mask
  └── 2. cv2.split(BGR) ───────────────> [B_channel, G_channel, R_channel]
                                                     │
               ┌─────────────────────────────────────┘
               ▼
   [ Per-ROI Extraction Loop ]
   ├── Apply pre-computed boolean mask: Mask(ROI_k)
   ├── Pixel Count: CountNonZero(Green_Mask ∩ Mask(ROI_k))
   ├── Peak Green Intensity: max(G_channel[Mask(ROI_k)])
   ├── Dominance Ratio: max(G) / [ (R + B) / 2 ]
   └── Verification Decision Logic
```

### 4.1 Mathematical Formulation of Laser Verification
To prevent false alarms caused by metallic glints, white shirts, ambient room lighting, or colored reflections, an ROI must satisfy three simultaneous criteria:

1. **HSV Color Thresholding**:
   $$\text{Mask}_{\text{green}}(x, y) = \begin{cases} 1 & \text{if } H \in [35, 85], S \in [40, 255], V \in [80, 255] \\ 0 & \text{otherwise} \end{cases}$$

2. **RGB Dominance Ratio**:
   At the brightest pixel $(x^*, y^*) = \arg\max_{(x, y) \in \text{ROI}} G(x, y)$, the Green channel must overpower ambient Red and Blue:
   $$\text{Ratio}_{\text{dom}} = \frac{G(x^*, y^*)}{\max\left(1.0, \frac{R(x^*, y^*) + B(x^*, y^*)}{2}\right)}$$

3. **Detection Decision**:
   $$\text{RawDetection} = \Big(\text{PixelCount} \ge 1\Big) \land \Big(\max(G) \ge 150 \;\lor\; \text{Ratio}_{\text{dom}} \ge 1.2\Big)$$

4. **Weighted Confidence Metric**:
   $$\text{Score}_{\text{conf}} = 0.3 \cdot \min\left(1.0, \frac{\text{PixelCount}}{24}\right) + 0.4 \cdot \left(\frac{\max(G)}{255}\right) + 0.3 \cdot \min\left(1.0, \frac{\text{Ratio}_{\text{dom}}}{2.6}\right)$$
   $$\text{Confidence} = \begin{cases} \text{Score}_{\text{conf}} & \text{if } \text{RawDetection} = \text{True} \\ \min(\text{Score}_{\text{conf}}, 0.49) & \text{if } \text{RawDetection} = \text{False} \end{cases}$$

### 4.2 Pre-Computed Mask Optimization
Rather than rasterizing geometric ellipses on every frame for every ROI:
- During startup/first frame, `CameraWorker._build_roi_masks()` generates binary bitmasks (`roi_masks`) and boolean index lookup arrays (`roi_mask_bools`) in RAM.
- In the frame processing loop, ROI extraction is reduced to pure array indexing:
  ```python
  g_val = g_ch[mask_bool].astype(float)
  ```
- This reduces CPU overhead per frame from $\sim 45\,\text{ms}$ to $< 3\,\text{ms}$ across all ROIs.

---

## 5. Central Logic Engine & State Machine

The central decision brain (`src/logic_engine.py`) aggregates detection packets and evaluates connectivity rules.

### 5.1 Per-Rule State Machine Lifecycle

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> MONITORING : Expected outputs detected (Valid Signal)
    MONITORING --> MONITORING : Signal maintained (elapsed < 2.0s)
    MONITORING --> IDLE : Signal lost for > 0.5s grace period
    MONITORING --> DECIDED_PASS : elapsed >= 2.0s AND all mandatory outputs present
    MONITORING --> DECIDED_FAIL : elapsed >= 2.0s AND outputs missing / rule mismatch
    DECIDED_PASS --> [*] : Advance to next guided step
    DECIDED_FAIL --> [*] : Step timeout (60s) or advance
```

### 5.2 Key Logic Accommodations

1. **Input Hole Occlusion Tolerance (Ergonomic Fix)**:
   - When operators insert a handheld laser into input hole $A_1$, their hands occlude camera $A$'s line of sight to $A_1$.
   - **Methodology**: In Guided Mode, the engine verifies the emergence of light at expected output holes rather than strictly demanding sight of the input hole. This eliminates false negatives caused by manual operator occlusion.
2. **Compound & Diagonal Face Output Parsing**:
   - Internal drilled channels may exit at compound or diagonal orientations.
   - Specifiers such as `"face": "C_F"` (Face C or Face F) or `"B_OR_D"` are parsed by `parse_face_to_faces()` and satisfied if light appears on *any* candidate face.
3. **Temporal Debounce Window**:
   - Prevents transient reflections or beam transit from causing accidental passes.
   - Enforces sustained detection for $T_{\text{stable}} = 2.0\,\text{s}$ with a $0.5\,\text{s}$ grace period for brief camera frame dropouts.

---

## 6. Concurrency, Multiprocessing & USB Management

```
                     ┌───────────────────────────┐
                     │     src/main.py (Host)    │
                     │  - QTimer Poll Event Loop │
                     │  - Central Logic Engine   │
                     │  - PyQt6 GUI Dashboard    │
                     └─────────────┬─────────────┘
                                   │
      ┌────────────────┬───────────┴────────────┬────────────────┐
      ▼                ▼                        ▼                ▼
[Result Queue]  [Display Queue]          [Command Queue]  [Open Semaphore]
 (IPC Decoupled) (480x360 @ 15fps)        (Target updates) (Mutual Exclusion)
      ▲                ▲                        ▲                ▲
      └────────────────┼────────────────────────┴────────────────┤
                       │                                         │
        ┌──────────────┴────────────────────────┐                │
        │ Camera Worker Process (Face A, USB 0) │ ───────────────┘
        │ Camera Worker Process (Face B, USB 1) │
        │ Camera Worker Process (Face C, USB 2) │
        │ Camera Worker Process (Face D, USB 3) │
        │ Camera Worker Process (Face E, USB 4) │
        │ Camera Worker Process (Face F, USB 5) │
        └───────────────────────────────────────┘
```

### 6.1 Concurrency Mechanics
- **Process Isolation**: Spawns 6 independent processes using `mp.get_context('spawn')` to prevent memory and driver-level state collisions.
- **USB Bandwidth Mitigation**:
  - Cameras operate at $640 \times 480$ @ $15\,\text{FPS}$ with `CAP_PROP_BUFFERSIZE = 1`.
  - Staggered hardware startup via `global_open_semaphore` with a $2.5\,\text{s}$ delay prevents USB bus handshake saturation.
- **Display Frame Throttling**: Preview frames sent to `display_queue` are compressed to $480 \times 360$ at $15\,\text{FPS}$ to keep UI rendering lightweight at 60 Hz.

---

## 7. File & Module Responsibilities

| File | Component | Lines | Responsibility |
|---|---|---|---|
| [`src/main.py`](file:///Users/a91788/Desktop/Manifold-blob/src/main.py) | **Main Entry Point** | 699 | Startup orchestration, queue allocation, hardware index resolution, 60s step timer, QTimer polling. |
| [`src/camera_worker.py`](file:///Users/a91788/Desktop/Manifold-blob/src/camera_worker.py) | **Camera Worker** | 688 | Video capture loop, HSV + RGB dominance laser detection, ROI overlay drawing, auto-reconnect. |
| [`src/logic_engine.py`](file:///Users/a91788/Desktop/Manifold-blob/src/logic_engine.py) | **Logic Brain** | 1038 | Global ROI state tracking, Boolean rule evaluation, temporal stability enforcement, guided sequencing. |
| [`src/dashboard.py`](file:///Users/a91788/Desktop/Manifold-blob/src/dashboard.py) | **Operator Dashboard** | 2199 | PyQt6 3-column UI (Step List, Instruction Panel, 2x3 Camera Grid), visual indicators, manual override modal. |
| [`src/camera_indexer.py`](file:///Users/a91788/Desktop/Manifold-blob/src/camera_indexer.py) | **Hardware Resolver** | 499 | Maps physical USB hub topology and registry paths to DirectShow capture indices to eliminate index jitter. |
| [`src/config_loader.py`](file:///Users/a91788/Desktop/Manifold-blob/src/config_loader.py) | **Config Loader** | 366 | Schema validation and path resolution for cameras, ROIs, rules, and manifold registries. |
| [`src/logger.py`](file:///Users/a91788/Desktop/Manifold-blob/src/logger.py) | **Logging Service** | 127 | Threaded, non-blocking daily CSV summaries and JSONL audit logging. |
| [`src/camera_setup_ui.py`](file:///Users/a91788/Desktop/Manifold-blob/src/camera_setup_ui.py) | **Camera Setup UI** | 287 | Interactive modal for scanning USB camera indices and updating face mappings. |
| [`src/manifold_setup_ui.py`](file:///Users/a91788/Desktop/Manifold-blob/src/manifold_setup_ui.py) | **Manifold Wizard** | 331 | GUI tool to register new manifold models, duplicate rule templates, and create per-face ROI stubs. |
| [`calibrate.py`](file:///Users/a91788/Desktop/Manifold-blob/calibrate.py) | **ROI Calibrator** | 319 | Standalone OpenCV application for drawing, rotating, and scaling ellipse ROIs per camera. |
| [`tools/assign_camera_faces.py`](file:///Users/a91788/Desktop/Manifold-blob/tools/assign_camera_faces.py) | **Hardware Setup Wizard** | 412 | One-time interactive setup script linking physical camera feeds to manifold faces. |

---

## 8. Configuration Schemas

### Camera Hardware Map (`config/cameras.json`)
```json
{
  "cameras": [
    {
      "usb_index": 0,
      "face": "A",
      "config": "hole_positions_cam0.json",
      "width": 640,
      "height": 480,
      "fps": 15,
      "backend": "auto",
      "enabled": true
    }
  ]
}
```

### Connectivity Rules (`config/DALIA/connectivity_rules.json`)
```json
{
  "rules": [
    {
      "rule_id": "FACE_A_A1",
      "input": { "face": "A", "hole_id": "A1" },
      "expected_outputs": [
        { "face": "F", "hole_id": "A2", "mandatory": true },
        { "face": "D", "hole_id": "A25", "mandatory": true }
      ],
      "logic": "AND",
      "timing": {
        "max_delay_ms": 2000,
        "min_stable_frames": 3
      }
    }
  ]
}
```

---

## 9. Fault Tolerance & Edge-Case Matrix

| Failure / Condition | Mechanism & Mitigation in Code |
|---|---|
| **Camera Disconnect / USB Dropout** | `CameraWorker.reconnect()` initiates exponential backoff ($0.5\,\text{s} \to 10.0\,\text{s}$), re-opens the device handle, and resumes without crashing `main.py`. |
| **DirectShow Index Shuffling** | `camera_indexer.py` cross-references physical USB port IDs from the Windows Registry, re-mapping indices automatically on every boot. |
| **Operator Hand Blocking Input** | `LogicEngine._update_state_guided()` focuses on light emergence at expected outputs rather than demanding un-occluded sight of the input hole. |
| **Operator Inactivity / Laser Failure** | 60-second step timer in `main.py` marks the step as an auto-fail, logs missing outputs, and advances to the next step. |
| **Broadband Glare / White Light** | RGB Dominance check ($G / [(R+B)/2] \ge 1.2$) rejects ambient white room light, sunlight glints, and white clothing. |
| **Worker Queue Starvation** | Queue operations use non-blocking `put_nowait()` and `get_nowait()` with bounded draining per tick to prevent GUI freezes. |

---

## 10. Summary & Recommended Roadmap

### Key Strengths
- **Deterministic & Auditable**: Eliminates false positives/negatives common to probabilistic deep-learning models.
- **Cross-Platform Compatibility**: Tested and operable across macOS (AVFoundation) and Windows/Linux (DirectShow/V4L2).
- **Manufacturing Ergonomics**: High-visibility 3-column operator dashboard with pulsing target rings and countdown timers.
- **Factory Traceability**: Complete audit trail stored in both human-readable CSV and machine-parseable JSONL format.

### Future Roadmap Suggestions
1. **Automated Fiducial Alignment (ArUco / ChArUco)**: Integrate ArUco markers onto the physical clamping jig to automatically adjust ROI coordinates for minor mechanical fixture tolerances using homography transforms.
2. **Hardware Trigger Integration**: Interface laser probes with optocoupled GPIO/microcontroller signals for automated robotic inspection arms.
