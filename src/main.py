"""
Multi-Camera Manifold Inspection System — Main Entry Point

Launches camera workers, initializes the dashboard, and runs the
central inspection loop.

Usage:
    python main.py              # Run with all cameras (PyQt6 UI)
    python main.py --cv         # Force OpenCV fallback dashboard
    python main.py --no-display # Run headless (no preview windows)
"""

import multiprocessing as mp
import time
import queue
import os
import sys
import argparse
from datetime import datetime
from typing import Optional

# Add src to path for imports
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# macOS only: hint Qt where platform plugins live (no-op on Windows/Linux)
if sys.platform == "darwin":
    try:
        import PyQt6
        _p = os.path.join(os.path.dirname(PyQt6.__file__), "Qt6", "plugins", "platforms")
        if os.path.isdir(_p):
            os.environ.setdefault("QT_QPA_PLATFORM_PLUGIN_PATH", _p)
    except ImportError:
        pass

import cv2

from config_loader import (
    connectivity_rules_path_ok,
    face_roi_basename,
    get_app_dir,
    load_cameras,
    manifold_data_subdirectory,
    manifold_folder_for_label,
    validate_enabled_cameras,
)
from camera_worker import camera_worker_process
from capture_profile import attach_hubs, interleave_by_hub, load_capture_profile
from camera_indexer import resolve_camera_indices, check_port_map_exists, load_port_map
from connectivity_rules_io import roi_names_by_face
from dashboard import create_dashboard, HAS_PYQT6
from logic_engine import LogicEngine, RuleState
from step_advance import StepAdvanceController
from logger import get_logger
from voice_assistant import VoiceAssistant


def _drain_ipc_queues(*queues) -> None:
    """Drain queued items from multiprocessing queues so child feeder threads never block p.join()."""
    for q in queues:
        if q is None:
            continue
        while True:
            try:
                q.get_nowait()
            except Exception:
                break


def _stop_camera_workers(
    processes,
    control_event,
    timeout: float = 3.0,
    ipc_queues=(),
) -> None:
    """Release USB: signal workers, drain IPC queues, join, and terminate/join any leftovers."""
    try:
        control_event.set()
    except Exception:
        pass
    _drain_ipc_queues(*ipc_queues)
    for p in processes:
        try:
            p.join(timeout=timeout)
        except Exception:
            pass
        _drain_ipc_queues(*ipc_queues)
        if getattr(p, "is_alive", lambda: False)():
            try:
                p.terminate()
                p.join(timeout=2)
            except Exception:
                pass


def _build_relaunch_argv() -> list:
    """
    Build relaunch argv safely for both normal Python (`python src/main.py ...`)
    and frozen PyInstaller `.exe` (`ManifoldInspection.exe ...` without duplicating `argv[0]`).
    """
    if getattr(sys, "frozen", False):
        return [sys.executable, *sys.argv[1:]]
    return [sys.executable, *sys.argv]


def _relaunch_start_screen() -> None:
    """Fresh process on the start screen after cameras are fully released."""
    argv = _build_relaunch_argv()
    print("[Main] Cameras closed. Returning to the start screen...")
    if sys.platform == "win32":
        import subprocess
        subprocess.Popen(argv, cwd=get_app_dir(), close_fds=True)
        os._exit(0)
    os.execv(sys.executable, argv)


def main():
    # Parse arguments
    parser = argparse.ArgumentParser(description='Multi-Camera Manifold Inspection')
    parser.add_argument('--no-display', action='store_true', help='Run without preview')
    parser.add_argument('--cv', action='store_true', help='Force OpenCV dashboard (no PyQt6)')
    parser.add_argument(
        '--skip-indexing', action='store_true',
        help=(
            'Skip USB port-path camera index resolution and use cameras.json usb_index as-is. '
            'Use ONLY for development/testing. In production always run the assignment wizard first.'
        )
    )
    # Resolve mutable app root (next to .exe when frozen, or repo root in Python)
    project_root = get_app_dir()
    default_config_dir = os.path.join(project_root, 'config')
    parser.add_argument('--config-dir', default=default_config_dir, help='Config directory path')
    args = parser.parse_args()
    args.config_dir = os.path.abspath(os.path.expanduser(args.config_dir))

    if not os.path.isdir(args.config_dir):
        print(f"[ERROR] Config directory does not exist or is not a folder:\n  {args.config_dir}")
        return

    # Initialize Logger (always under project root, not CWD)
    logger = get_logger(os.path.join(project_root, "logs"))
    logger.log_system("INFO", "System starting up...")

    print("=" * 60)
    print("MULTI-CAMERA MANIFOLD INSPECTION SYSTEM")
    print("=" * 60)
    print(f"Start Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print()

    # Load configuration
    cameras_file = os.path.join(args.config_dir, 'cameras.json')
    cameras = load_cameras(cameras_file)

    if not cameras:
        msg = "[ERROR] No cameras configured. Check config/cameras.json"
        print(msg)
        logger.log_system("ERROR", msg)
        logger.stop()
        return

    cam_errors = validate_enabled_cameras(cameras)
    if cam_errors:
        for e in cam_errors:
            print(f"[ERROR] {e}")
            logger.log_system("ERROR", e)
        logger.stop()
        return

    # Defer Logic Engine initialization until manifold is selected

    # ── Multiprocessing setup (bounded queues prevent unbounded RAM bloat on UI pause/modal) ──
    ctx = mp.get_context('spawn')
    result_queue = ctx.Queue(maxsize=36)
    display_queue = ctx.Queue(maxsize=24) if not args.no_display else None
    control_event = ctx.Event()
    ready_queue = ctx.Queue(maxsize=16)

    processes = []
    worker_faces = []

    # ── Dashboard setup ──
    dashboard = None
    qt_app = None

    if not args.no_display:
        force_cv = args.cv
        dashboard, qt_app = create_dashboard(
            total_rules=0,
            force_cv=force_cv,
            cameras=cameras,
            config_dir=os.path.abspath(args.config_dir),
            project_root=project_root,
            cameras_file=os.path.abspath(cameras_file),
        )
        ui_mode = "PyQt6" if qt_app else "OpenCV"
        print(f"[Main] Dashboard initialized ({ui_mode}).")

    # ── Deterministic Camera Index Resolution (Windows: USB port-path fingerprinting) ──
    # Port map is written by the in-app Assign faces wizard or tools/assign_camera_faces.py.
    if args.skip_indexing:
        print("[Main] --skip-indexing flag set: using cameras.json usb_index values as-is.")
        print("       WARNING: camera-face mapping may be incorrect after a reboot or USB change.")
        logger.log_system("WARN", "--skip-indexing: USB port-path resolution bypassed")
    else:
        if not check_port_map_exists(args.config_dir):
            print("[Main] No camera-face mapping yet. Assign faces after the manifold is selected.")
        else:
            try:
                cameras = resolve_camera_indices(cameras, args.config_dir)
            except RuntimeError as e:
                print(str(e))
                logger.log_system("ERROR", str(e))
                logger.stop()
                return
            except Exception as e:
                msg = f"Camera index resolver error: {e}. Falling back to cameras.json indices."
                print(f"[WARN] {msg}")
                logger.log_system("WARN", msg)

    inspection_mode = "sequential"  # default
    selected_manifold = "DALIA"     # default
    
    # Wait for mode and manifold selection from the start screen (cameras still closed)
    if qt_app:
        print("[Main] Start screen — cameras closed until camera setup is finished.")
        if hasattr(dashboard, "enter_start_screen"):
            dashboard.enter_start_screen()
        from PyQt6.QtCore import QEventLoop
        loop = QEventLoop()
        dashboard.set_setup_event_loop(loop)

        def on_manifold_selected(manifold):
            dashboard.selected_manifold = manifold
            loop.quit()  # Break out of the event loop after both are selected

        dashboard.sig_manifold_selected.connect(on_manifold_selected)
        loop.exec()  # Run full Qt event loop to ensure UI is responsive
        dashboard.set_setup_event_loop(None)

        inspection_mode = getattr(dashboard, 'selected_mode', None)
        selected_manifold = getattr(dashboard, 'selected_manifold', None)

        if not inspection_mode or not selected_manifold:
            print("[Main] Operator closed window before completing setup. Exiting.")
            logger.log_system("INFO", "Setup aborted (window closed or incomplete selection)")
            logger.stop()
            return

    # ── Dynamic Configuration Loading ──
    print(f"\n[Main] Operator Selected: Mode={inspection_mode}, Manifold={selected_manifold}")
    op_meta = getattr(dashboard, "operator_metadata", {}) or {}
    if hasattr(logger, "set_session_metadata"):
        logger.set_session_metadata(
            prod_order_number=op_meta.get("prod_order_number", ""),
            operation_number=op_meta.get("operation_number", ""),
            salary_code=op_meta.get("salary_code", ""),
            manifold=selected_manifold or "",
            mode=inspection_mode or "",
        )

    # Reload + re-resolve after setup (operator may have assigned faces on the prep page)
    cameras = load_cameras(cameras_file)
    if not args.skip_indexing:
        try:
            cameras = resolve_camera_indices(cameras, args.config_dir)
        except Exception as e:
            print(f"[WARN] Camera index resolver error after setup: {e}")
            logger.log_system("WARN", str(e))
    if dashboard and hasattr(dashboard, "apply_resolved_cameras"):
        dashboard.apply_resolved_cameras(cameras)
    
    # Rules + ROI folder from manifolds_registry.json (label → config subfolder)
    cfg_folder = manifold_folder_for_label(selected_manifold, args.config_dir)
    if not cfg_folder:
        if str(selected_manifold or "").strip().upper() in ("", "DALIA"):
            cfg_folder = "DALIA"
        else:
            msg = (
                f"Manifold {selected_manifold!r} is not registered in "
                f"{os.path.join(args.config_dir, 'manifolds_registry.json')}.\n"
                "Refusing to fall back to DALIA."
            )
            print(f"[ERROR] {msg}")
            logger.log_system("ERROR", msg)
            if qt_app and dashboard:
                from PyQt6.QtWidgets import QMessageBox
                QMessageBox.critical(dashboard, "Configuration error", msg)
            logger.stop()
            return
    rule_file = os.path.normpath(
        os.path.join(args.config_dir, cfg_folder, "connectivity_rules.json")
    )

    ok_rules, rules_path_report = connectivity_rules_path_ok(args.config_dir, cfg_folder)
    if not ok_rules:
        msg = (
            f"Invalid or missing connectivity rules for manifold {selected_manifold!r} "
            f"(folder {cfg_folder!r}).\nExpected a non-empty 'rules' array in:\n  {rules_path_report}"
        )
        print(f"[ERROR] {msg}")
        logger.log_system("ERROR", msg)
        if qt_app and dashboard:
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.critical(
                dashboard,
                "Configuration error",
                msg,
            )
        logger.stop()
        return

    # Initialize Logic Engine dynamically
    engine = LogicEngine(rule_file)
    total_rules = len(engine.rules)
    if total_rules == 0:
        msg = f"Rules file loaded but contains 0 rules:\n  {rule_file}"
        print(f"[ERROR] {msg}")
        logger.log_system("ERROR", msg)
        if qt_app and dashboard:
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.critical(dashboard, "Configuration error", msg)
        logger.stop()
        return

    print(f"[Main] Logic Engine initialized with {total_rules} rules for {selected_manifold}.")
    logger.log_system("INFO", f"Logic Engine initialized with {total_rules} rules for {selected_manifold}")
    
    # Resolve ROI JSON folder (Manifold 2/3 share DALIA on disk until separate trees exist)
    roi_subdir = manifold_data_subdirectory(selected_manifold, args.config_dir)
    print("\nCamera → Face Mapping:")
    for cam in cameras:
        status = "✓" if cam.get('enabled', True) else "✗"
        roi_basename = face_roi_basename(cam['face']) if cam.get('face') else os.path.basename(cam['config'])
        if selected_manifold:
            cam['config'] = os.path.join(os.path.abspath(args.config_dir), roi_subdir, roi_basename)
        print(f"  [{status}] USB {cam['usb_index']} → Face {cam['face']} → {cam['config']}")
        cfg_rel = cam["config"]
        abs_roi = (
            cfg_rel
            if os.path.isabs(cfg_rel)
            else os.path.abspath(os.path.join(os.path.dirname(cameras_file), "..", cfg_rel))
        )
        if not os.path.isfile(abs_roi):
            w = f"ROI file missing for Face {cam['face']}: {abs_roi}"
            print(f"  [WARN] {w}")
            logger.log_system("WARN", w)
    print()

    # Pass the total rules to dashboard now that we know them
    if dashboard and hasattr(dashboard, "progress_bar"):
        dashboard.progress_bar.setRange(0, total_rules)
        dashboard.progress_bar.setFormat(f"%v / {total_rules} steps")

    # ── Build guided sequence (Sequential or manual/custom single rule) ──
    guided_sequence = []
    available_faces = {
        str(c.get("face", "")).upper()
        for c in cameras
        if c.get("enabled", True) and c.get("face")
    }
    if not available_faces:
        available_faces = {"A", "B", "C", "D", "E", "F"}
    custom_rule_id = getattr(dashboard, "custom_rule_id", None) if dashboard else None
    calibrated_rois = roi_names_by_face(os.path.abspath(args.config_dir), roi_subdir)

    if inspection_mode == "sequential":
        guided_sequence = engine.build_guided_sequence(
            available_faces, roi_names_by_face=calibrated_rois
        )
        engine.guided_mode = True
        if guided_sequence:
            engine.set_guided_step(0)
        print(
            f"[Main] Guided sequence: {len(guided_sequence)} steps "
            f"(faces {', '.join(sorted(available_faces))})"
        )
        if not guided_sequence and total_rules > 0:
            w = (
                "Sequential mode: no guided steps after filtering (check cameras vs rule outputs). "
                "Inspection START will not advance steps — use manual/reactive flow or fix rules."
            )
            print(f"[WARN] {w}")
            logger.log_system("WARN", w)

    elif inspection_mode == "custom":
        if custom_rule_id:
            step = engine.build_single_guided_step(
                custom_rule_id,
                available_faces,
                step_num=1,
                roi_names_by_face=calibrated_rois,
            )
            if step:
                guided_sequence = [step]
                engine.guided_mode = True
                engine._guided_sequence = guided_sequence
                engine.set_guided_step(0)
                print(f"[Main] Manual mode: single rule {custom_rule_id}")
            else:
                engine.guided_mode = False
                w = (
                    f"Manual rule {custom_rule_id!r} requires camera face(s) not enabled in "
                    f"cameras.json (enabled faces: {', '.join(sorted(available_faces))})."
                )
                print(f"[WARN] {w}")
                logger.log_system("WARN", w)
                if qt_app and dashboard:
                    from PyQt6.QtWidgets import QMessageBox
                    QMessageBox.warning(
                        dashboard,
                        "Camera face disabled",
                        f"{w}\n\nEnable the required camera(s) in Camera Setup, or press Start to monitor all available rules.",
                    )
        else:
            engine.guided_mode = False
            print("[Main] Manual mode: no rule selected — reactive mode (all rules)")

    if dashboard and guided_sequence and hasattr(dashboard, 'load_guided_sequence'):
        dashboard.load_guided_sequence(guided_sequence)


    # ── Start camera workers ──
    print()
    print("Starting camera workers...")
    logger.log_system("INFO", "Starting camera workers")

    # Serialize camera opens to reduce USB contention
    global_open_semaphore = ctx.Semaphore(1)

    # Communication queues for sending commands to workers
    comm_queues = {}  # Face -> Queue
    snapshot_queue = ctx.Queue(maxsize=24)
    if dashboard and hasattr(dashboard, "bind_worker_ipc"):
        dashboard.bind_worker_ipc(comm_queues, snapshot_queue)

    # Open one camera per USB parent, round-robin (front vs rear), not all of one hub first.
    port_entries = load_port_map(args.config_dir) or []
    port_map_by_face = {
        str(e.get("face", "")).upper(): e
        for e in port_entries
        if e.get("face")
    }
    attach_hubs(cameras, port_map_by_face)
    cameras_sorted = interleave_by_hub(cameras)

    profile = load_capture_profile(os.path.dirname(cameras_file))
    print(
        f"[Main] Capture profile: {profile['width']}x{profile['height']} "
        f"{profile['fourcc']} @ {profile['fps']:.0f} fps "
        f"(locked in config/capture_profile.json)"
    )
    print(f"[Main] Detailed camera logs: {os.path.join(project_root, 'logs', 'camera_face_X.log')}")

    enabled_to_open = [c for c in cameras_sorted if c.get("enabled", True)]
    open_total = len(enabled_to_open)
    if dashboard and hasattr(dashboard, "begin_camera_handshake"):
        dashboard.begin_camera_handshake(open_total)

    abort_handshake = False
    for open_i, cam in enumerate(enabled_to_open, start=1):
        if dashboard and getattr(dashboard, "shutdown_requested", False):
            abort_handshake = True
            break

        if dashboard and hasattr(dashboard, "report_camera_opening"):
            dashboard.report_camera_opening(str(cam.get("face", "?")), open_i, open_total)

        config_path = cam['config']
        if not os.path.isabs(config_path):
            # Resolve relative to config dir, then make absolute so worker finds file regardless of cwd
            config_path = os.path.join(os.path.dirname(cameras_file), '..', config_path)
            config_path = os.path.abspath(config_path)

        capture_fps = float(profile.get("fps") or cam.get("fps", 5) or 5)
        width = int(profile.get("width") or cam.get("width", 1280) or 1280)
        height = int(profile.get("height") or cam.get("height", 800) or 800)
        fourcc = str(profile.get("fourcc") or "MJPG")
        if sys.platform == "win32":
            presets = [
                {"width": width, "height": height, "fps": capture_fps, "fourcc": fourcc},
            ]
            backend = str(profile.get("backend") or "dshow").lower()
        else:
            presets = [
                {"width": width, "height": height, "fps": capture_fps},
            ]
            backend = "auto"

        capture_settings = {
            "backend": backend,
            # Do not fall through to MSMF: its index order can differ from DSHOW / the port map.
            "allow_backend_fallback": False,
            "presets": presets,
            "warmup_reads": 20 if sys.platform == "win32" else 5,
            "open_settle_s": 0.8 if sys.platform == "win32" else 1.0,
            "robust_mode": True,
            "max_read_retries": 10,
            "max_reconnect_attempts": 8,
            "min_width": 0,
            "target_fps": capture_fps,
            "display_fps": capture_fps,
            "display_width": 960,
            "display_height": 600,
            "roi_calib_width": width,
            "roi_calib_height": height,
            "reject_high_res": False,
            "reject_high_fps": False,
            "log_dir": getattr(logger, "session_dir", os.path.join(project_root, "logs")),
        }
        for uvc_key in ("auto_exposure", "exposure", "gain", "auto_wb", "wb_temperature"):
            if profile.get(uvc_key) is not None:
                capture_settings[uvc_key] = profile[uvc_key]
        if cam.get("device_path"):
            capture_settings["device_path"] = cam["device_path"]

        hub_id = cam.get("hub", 0)
        open_semaphore = global_open_semaphore

        if qt_app:
            qt_app.processEvents()

        c_queue = ctx.Queue()
        comm_queues[cam['face']] = c_queue

        p = ctx.Process(
            target=camera_worker_process,
            args=(
                cam['usb_index'],
                cam['face'],
                config_path,
                result_queue,
                control_event,
                display_queue,
                capture_settings,
                hub_id,
                open_semaphore,
                c_queue,
                ready_queue,
                snapshot_queue,
            )
        )
        p.start()
        processes.append(p)
        worker_faces.append(str(cam["face"]).upper())
        msg = (
            f"Started worker for Face {cam['face']} "
            f"(USB {cam['usb_index']}, hub {hub_id} {cam.get('hub_key', '')})"
        )
        print(f"  {msg}")
        logger.log_system("INFO", msg)

        # Handshake: wait for first connect result before opening the next camera.
        # Windows opens can spend a long time cycling formats; do not start the
        # next worker while this one is still inside connect().
        ready_timeout_s = 90.0 if sys.platform == "win32" else 25.0
        deadline = time.time() + ready_timeout_s
        got_ready = False
        while time.time() < deadline:
            if dashboard and getattr(dashboard, "shutdown_requested", False):
                abort_handshake = True
                break
            if qt_app:
                qt_app.processEvents()
            try:
                report = ready_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if str(report.get("face", "")).upper() != str(cam["face"]).upper():
                continue
            got_ready = True
            if report.get("ok"):
                print(
                    f"  [OK] Face {cam['face']} opened "
                    f"{report.get('width')}x{report.get('height')} "
                    f"(backend={report.get('backend')})"
                )
            else:
                print(f"  [FAIL] Face {cam['face']} did not open — continuing with remaining cameras")
                logger.log_system("WARN", f"Face {cam['face']} initial open failed")
            if dashboard and hasattr(dashboard, "report_camera_result"):
                dashboard.report_camera_result(str(cam["face"]), bool(report.get("ok")))
            break
        if abort_handshake:
            break
        if not got_ready:
            print(f"  [WARN] Face {cam['face']} did not report ready within {ready_timeout_s:.0f}s")
            if dashboard and hasattr(dashboard, "report_camera_result"):
                dashboard.report_camera_result(str(cam["face"]), False)

    if abort_handshake or (dashboard and getattr(dashboard, "shutdown_requested", False)):
        print("[Main] Operator stopped while cameras were opening.")
        logger.log_system("INFO", "Handshake aborted by operator")
        if dashboard:
            try:
                dashboard.close()
            except Exception:
                pass
        _stop_camera_workers(
            processes,
            control_event,
            ipc_queues=(result_queue, display_queue, ready_queue, snapshot_queue),
        )
        logger.stop()
        return

    if dashboard and hasattr(dashboard, "finish_camera_handshake"):
        dashboard.finish_camera_handshake()

    print()
    print("=" * 60)
    print("SYSTEM RUNNING — Press 'q' in Dashboard or Ctrl+C to stop")
    print("=" * 60)
    print()

    # ── Main Loop ──
    # PyQt6: use QTimer-driven polling
    # OpenCV: use traditional while-loop

    if qt_app and dashboard:
        # PyQt6 mode — poll queues via timer
        try:
            from PyQt6.QtCore import QTimer

            # Throttle UI log: at most one dashboard update per rule per second (structured, not per-frame)
            log_ui_throttle = {}  # rule_id -> last time we sent this rule to dashboard
            LOG_UI_INTERVAL_SEC = 1.0

            # Connect dashboard control signals to logic engine
            voice = VoiceAssistant(enabled=True)
            if hasattr(dashboard, "sig_voice_toggled"):
                dashboard.sig_voice_toggled.connect(voice.set_enabled)

            # ── Per-step timeout (60 seconds) ──
            STEP_TIMEOUT_SECS = 60
            STEP_ADVANCE_DELAY_MS = 2800   # gives voice time to announce PASS/FAIL cleanly
            step_timeout_remaining = [0]   # mutable container for closure
            step_timed_out = [False]        # guard against double-advance

            def _step_is_manual() -> bool:
                step = engine.get_current_guided_step() or {}
                return str(step.get("execution") or "auto").strip().lower() == "manual"

            def _finish_all_steps():
                step_timer.stop()
                engine.stop()
                if hasattr(dashboard, "on_sequence_complete"):
                    dashboard.on_sequence_complete()
                else:
                    if hasattr(dashboard, "dismiss_manual_check"):
                        dashboard.dismiss_manual_check()
                    if hasattr(dashboard, "_clear_hole_highlights"):
                        dashboard._clear_hole_highlights()
                    if hasattr(dashboard, "btn_start"):
                        dashboard.btn_start.setEnabled(getattr(dashboard, "_cameras_ready", True))
                        dashboard.btn_stop.setEnabled(False)
                        dashboard.btn_pause.setEnabled(False)
                        dashboard.btn_resume.setEnabled(False)
                        dashboard.btn_override.setEnabled(False)
                        dashboard.state_lbl.setText("Complete")
                if hasattr(dashboard.instruction_panel, "set_sequence_complete"):
                    passed_n, failed_n = dashboard.instruction_panel.set_sequence_complete(
                        len(engine._guided_sequence or [])
                    )
                else:
                    passed_n = getattr(dashboard.instruction_panel, "_pass_total", 0)
                    failed_n = getattr(dashboard.instruction_panel, "_fail_total", 0)
                    dashboard.instruction_panel.status_lbl.setText("✓  ALL STEPS COMPLETE")
                    dashboard.instruction_panel.status_lbl.setStyleSheet(
                        "color: #2E6F4E; font-size: 24px; font-weight: bold;"
                    )
                    dashboard.instruction_panel.countdown_lbl.setText("")
                untested_n = dashboard.untested_count() if hasattr(dashboard, "untested_count") else 0
                voice.announce_completion(passed_n, failed_n + untested_n)
                if hasattr(dashboard, "show_inspection_summary"):
                    QTimer.singleShot(
                        300,
                        lambda p=passed_n, f=failed_n: dashboard.show_inspection_summary(p, f),
                    )

            def _do_advance():
                next_step = engine.advance_guided_step()
                if next_step is not None:
                    dashboard.update_guided_step(engine._guided_step_index)
                    _arm_step_clock()
                else:
                    _finish_all_steps()

            advance_ctl = StepAdvanceController(
                STEP_ADVANCE_DELAY_MS,
                _do_advance,
                lambda: engine._running,
                lambda: engine._paused,
            )
            _schedule_advance = advance_ctl.schedule
            _cancel_advance = advance_ctl.cancel

            def _arm_step_clock():
                """Automatic holes get the 60s clock. Manual holes wait for Pass or Fail."""
                if not engine._running or engine._paused:
                    return
                if not engine.guided_mode:
                    step_timer.stop()
                    return
                step_timed_out[0] = False
                current_step = engine.get_current_guided_step()
                total_steps = len(engine._guided_sequence or [])
                if current_step:
                    voice.announce_step_start(current_step, total_steps)
                if _step_is_manual():
                    step_timer.stop()
                    step_timeout_remaining[0] = 0
                    if hasattr(dashboard, "present_manual_check"):
                        dashboard.present_manual_check()
                    return
                if hasattr(dashboard, "dismiss_manual_check"):
                    dashboard.dismiss_manual_check()
                step_timeout_remaining[0] = STEP_TIMEOUT_SECS
                if hasattr(dashboard, "instruction_panel"):
                    dashboard.instruction_panel.set_countdown(STEP_TIMEOUT_SECS)
                if not step_timer.isActive():
                    step_timer.start()

            def _tick_step_timer():
                """Called every 1 second while inspection is running."""
                if not engine._running or engine._paused or _step_is_manual():
                    return
                if step_timed_out[0]:
                    return
                step_timeout_remaining[0] -= 1
                remaining = step_timeout_remaining[0]
                if hasattr(dashboard, 'instruction_panel'):
                    dashboard.instruction_panel.set_countdown(remaining)
                if remaining <= 0:
                    # Auto-fail this step
                    step_timed_out[0] = True
                    step_idx = engine._guided_step_index
                    rule_id = engine._active_rule_id
                    print(f"[Main] Step {step_idx + 1} TIMED OUT — auto-fail")
                    logger.log_system("INFO", f"Step {step_idx + 1} timed out (60s)")

                    # Use override mechanism to record a formal FAIL result
                    if rule_id:
                        eval_result = engine.add_override(
                            rule_id, "FAIL", decision_source="timeout", reason="60 s step timeout"
                        )
                        if eval_result:
                            logger.log_inspection(eval_result.to_dict())
                            dashboard.update_result(eval_result.to_dict())
                    else:
                        logger.log_system("WARN", "Step timeout but no active rule id — skip override")

                    seq_len = len(engine._guided_sequence or [])
                    if engine._guided_sequence and 0 <= step_idx < seq_len:
                        dashboard.update_step_result(step_idx, passed=False)
                    has_next = (step_idx + 1) < seq_len
                    voice.announce_step_result(
                        step_num=step_idx + 1,
                        passed=False,
                        has_next_step=has_next,
                        timed_out=True,
                    )
                    # Advance after short delay (cancellable, pause-safe)
                    _schedule_advance()

            step_timer = QTimer()
            step_timer.timeout.connect(_tick_step_timer)
            step_timer.setInterval(1000)  # 1 second

            # Control handlers with timer integration
            def _on_start():
                _cancel_advance()
                if engine.guided_mode and engine._guided_sequence:
                    engine.set_guided_step(0)
                engine.start()
                log_ui_throttle.clear()
                logger.log_system("INFO", "Inspection STARTED by operator")
                _arm_step_clock()

            def _on_stop():
                _cancel_advance()
                engine.stop()
                step_timer.stop()
                voice.clear_pending()
                logger.log_system("INFO", "Inspection STOPPED by operator")

            def _on_pause():
                advance_ctl.on_pause()
                engine.pause()
                step_timer.stop()
                voice.clear_pending()
                logger.log_system("INFO", "Inspection PAUSED by operator")

            def _on_resume():
                engine.resume()
                if advance_ctl.on_resume(step_decided=bool(engine.guided_mode and step_timed_out[0])):
                    # Step was already decided before/during Pause: finish advancing cleanly.
                    logger.log_system("INFO", "Inspection RESUMED by operator (advancing decided step)")
                    return
                if not engine.guided_mode or _step_is_manual():
                    step_timer.stop()
                else:
                    step_timer.start()
                current_step = engine.get_current_guided_step()
                if current_step:
                    voice.announce_step_start(current_step, len(engine._guided_sequence or []))
                logger.log_system("INFO", "Inspection RESUMED by operator")

            def _on_next_unit():
                if hasattr(logger, "start_new_unit_session"):
                    new_sid = logger.start_new_unit_session()
                    print(f"[Main] Started fresh unit session S{new_sid:03d} -> {logger.session_dir}")

            dashboard.sig_start.connect(_on_start)
            dashboard.sig_stop.connect(_on_stop)
            dashboard.sig_pause.connect(_on_pause)
            dashboard.sig_resume.connect(_on_resume)
            if hasattr(dashboard, "sig_next_unit"):
                dashboard.sig_next_unit.connect(_on_next_unit)

            # Manual override handler
            def handle_override(rule_id: str, result: str, reason: str = ""):
                if engine._running and engine._paused:
                    logger.log_system("WARN", f"Override {rule_id} ignored while paused")
                    return
                if (engine.guided_mode and engine._running
                        and rule_id == engine._active_rule_id and step_timed_out[0]):
                    logger.log_system("WARN", f"Override {rule_id} ignored: step already decided")
                    return
                eval_result = engine.add_override(
                    rule_id, result, decision_source="manual_override", reason=reason
                )
                if eval_result:
                    logger.log_inspection(eval_result.to_dict())
                    dashboard.update_result(eval_result.to_dict())
                    print(f"[Main] Manual override: {rule_id} → {result}")
                    logger.log_system("INFO", f"Manual override: {rule_id} → {result}")
                    if engine.guided_mode and engine._running and rule_id == engine._active_rule_id and not step_timed_out[0]:
                        step_timed_out[0] = True
                        step_idx = engine._guided_step_index
                        seq_len = len(engine._guided_sequence or [])
                        passed = (result == "PASS")
                        if engine._guided_sequence and 0 <= step_idx < seq_len and hasattr(dashboard, "update_step_result"):
                            dashboard.update_step_result(step_idx, passed=passed)
                        has_next = (step_idx + 1) < seq_len
                        voice.announce_step_result(
                            step_num=step_idx + 1,
                            passed=passed,
                            has_next_step=has_next,
                            timed_out=False,
                        )
                        _schedule_advance()

            dashboard.sig_override.connect(handle_override)

            def handle_manual(rule_id: str, result: str):
                if not engine._running or engine._paused:
                    return
                if rule_id != engine._active_rule_id or not _step_is_manual():
                    return
                if step_timed_out[0]:
                    return
                step_timed_out[0] = True
                eval_result = engine.add_override(
                    rule_id, result, decision_source="manual_visual", reason="operator visual check"
                )
                if eval_result:
                    logger.log_inspection(eval_result.to_dict())
                    dashboard.update_result(eval_result.to_dict())
                logger.log_system("INFO", f"Manual check {rule_id} → {result}")
                step_idx = engine._guided_step_index
                seq_len = len(engine._guided_sequence or [])
                passed = (result == "PASS")
                if engine._guided_sequence and 0 <= step_idx < seq_len:
                    dashboard.update_step_result(step_idx, passed=passed)
                has_next = (step_idx + 1) < seq_len
                voice.announce_step_result(
                    step_num=step_idx + 1,
                    passed=passed,
                    has_next_step=has_next,
                    timed_out=False,
                )

                _schedule_advance()

            if hasattr(dashboard, "sig_manual_result"):
                dashboard.sig_manual_result.connect(handle_manual)

            def _on_prev_step():
                if not engine.guided_mode or not engine._guided_sequence:
                    return
                _cancel_advance()
                voice.clear_pending()
                new_idx = max(0, engine._guided_step_index - 1)
                step_timed_out[0] = False
                engine.set_guided_step(new_idx)
                dashboard.update_guided_step(new_idx)
                if engine._running and not engine._paused:
                    _arm_step_clock()

            def _on_next_step():
                if not engine.guided_mode or not engine._guided_sequence:
                    return
                if engine._running:
                    return  # Next is disabled during active runs: every step must be tested or overridden
                _cancel_advance()
                voice.clear_pending()
                seq_len = len(engine._guided_sequence)
                new_idx = min(seq_len - 1, engine._guided_step_index + 1)
                step_timed_out[0] = False
                engine.set_guided_step(new_idx)
                dashboard.update_guided_step(new_idx)
                if engine._running and not engine._paused:
                    _arm_step_clock()

            if hasattr(dashboard, "sig_prev_step"):
                dashboard.sig_prev_step.connect(_on_prev_step)
            if hasattr(dashboard, "sig_next_step"):
                dashboard.sig_next_step.connect(_on_next_step)

            def _on_reload_rules():
                if engine.is_running:
                    print("[Main] Ignore hole-connection reload while inspection is running")
                    return
                if not engine.load_rules(rule_file):
                    print(f"[Main] Failed to reload rules from {rule_file}")
                    return
                rebuilt = []
                if inspection_mode == "sequential":
                    rebuilt = engine.build_guided_sequence(
                        available_faces, roi_names_by_face=calibrated_rois
                    )
                    engine.guided_mode = True
                    if rebuilt:
                        engine.set_guided_step(0)
                elif inspection_mode == "custom":
                    rid = getattr(dashboard, "custom_rule_id", None)
                    if rid:
                        step = engine.build_single_guided_step(
                            rid,
                            available_faces,
                            step_num=1,
                            roi_names_by_face=calibrated_rois,
                        )
                        if step:
                            rebuilt = [step]
                            engine.guided_mode = True
                            engine._guided_sequence = rebuilt
                            engine.set_guided_step(0)
                        else:
                            engine.guided_mode = False
                if dashboard and hasattr(dashboard, "load_guided_sequence"):
                    dashboard.load_guided_sequence(rebuilt)
                dashboard.set_rule_ids(engine.get_all_rule_ids())
                for _q in (comm_queues or {}).values():
                    try:
                        _q.put_nowait({"action": "reload_rois"})
                    except Exception:
                        pass
                print(
                    f"[Main] Reloaded {len(engine.rules)} hole connections "
                    f"({len(rebuilt)} guided steps). Cameras were not restarted."
                )
                logger.log_system(
                    "INFO",
                    f"Reloaded {len(engine.rules)} hole connections; cameras stay open",
                )

            dashboard.sig_reload_rules.connect(_on_reload_rules)

            # Populate rule IDs for override dialog
            dashboard.set_rule_ids(engine.get_all_rule_ids())

            last_worker_diag = [0.0]

            def poll_queues():
                """Called ~60 times/sec by QTimer."""
                # 1. Drain display queue to latest frame per camera (zero lag, no queue buildup)
                if display_queue:
                    latest_frames = {}
                    drained = 0
                    while drained < 30:  # Drain pending burst up to 30 frames
                        try:
                            camera_id, frame = display_queue.get_nowait()
                            latest_frames[camera_id] = frame
                            drained += 1
                        except queue.Empty:
                            break

                    for camera_id, frame in latest_frames.items():
                        dashboard.update_frame(camera_id, frame)

                # 1b. Drain non-ROI worker ACKs from snapshot_queue so tracking command ACKs never pile up
                if not getattr(dashboard, "_roi_session_open", False):
                    ack_drained = 0
                    while ack_drained < 16:
                        try:
                            ack = snapshot_queue.get_nowait()
                            ack_drained += 1
                            if isinstance(ack, dict) and ack.get("action") == "lock_reference":
                                if hasattr(dashboard, "on_lock_reference_ack"):
                                    dashboard.on_lock_reference_ack(ack)
                        except queue.Empty:
                            break
                        except Exception:
                            break

                # 2. Drain result queue
                try:
                    result_drained = 0
                    while result_drained < 10: # Strict cap for logic engine
                        result = result_queue.get_nowait()
                        result_drained += 1
                        try:
                            evaluations = engine.update_state(result)
                        except Exception as ex:
                            logger.log_system("ERROR", f"update_state failed: {ex}")
                            evaluations = []

                        # Update camera health in dashboard
                        cid = result.get('camera_id', '')
                        fps = result.get('health', {}).get('fps', 0)
                        dets = sum(1 for d in result.get('detections', []) if d.get('laser'))
                        dashboard.update_health(cid, fps, dets)
                        if result.get('tracking') and hasattr(dashboard, 'update_tracking'):
                            dashboard.update_tracking(cid, result['tracking'])
                        # Show live detected holes so operator can see if pipeline has detections
                        detected = list(engine.get_state_summary().get('detected_holes', []))
                        dashboard.update_detected_state(detected)

                        # Show monitoring status (rules counting up to 2s window)
                        monitoring = engine.get_monitoring_status()
                        dashboard.update_monitoring(monitoring)
                        if (
                            engine.guided_mode
                            and engine._running
                            and not engine._paused
                            and hasattr(dashboard, 'update_monitoring_progress')
                        ):
                            active_tr = engine._rule_trackers.get(engine._active_rule_id)
                            if active_tr is not None and active_tr.state == RuleState.MONITORING:
                                elapsed_m = max(0.0, time.time() - active_tr.monitoring_start)
                                pct_m = min(
                                    100,
                                    int((elapsed_m / max(0.01, active_tr.stable_window_s)) * 100),
                                )
                                dashboard.update_monitoring_progress(pct_m)

                        for eval_result in evaluations:
                            logger.log_inspection(eval_result.to_dict())
                            # UI: show every PASS/FAIL (now one-shot per activation)
                            dashboard.update_result(eval_result.to_dict())
                            # Terminal: print result
                            rid = eval_result.rule_id
                            now_t = time.time()
                            if now_t - log_ui_throttle.get(rid, 0) >= LOG_UI_INTERVAL_SEC:
                                log_ui_throttle[rid] = now_t
                                res_str = eval_result.result.value
                                if res_str == "PASS":
                                    print(f"[Inspection]  {res_str}  {rid}")
                                else:
                                    miss = eval_result.missing_outputs
                                    print(f"[Inspection]  {res_str}  {rid}" + (f"  (missing: {miss})" if miss else ""))

                            # ── Guided mode: update step result and advance ──
                            if engine.guided_mode and hasattr(dashboard, 'update_step_result'):
                                step_idx = engine._guided_step_index
                                passed = (eval_result.result.value == "PASS")
                                dashboard.update_step_result(step_idx, passed)

                                # Only advance if timeout hasn't already fired for this step
                                if not step_timed_out[0]:
                                    step_timed_out[0] = True  # prevent timeout from also advancing
                                    seq_len = len(engine._guided_sequence or [])
                                    has_next = (step_idx + 1) < seq_len
                                    voice.announce_step_result(
                                        step_num=step_idx + 1,
                                        passed=passed,
                                        has_next_step=has_next,
                                        timed_out=False,
                                    )

                                    # Advance to next step after a short delay (cancellable, pause-safe)
                                    _schedule_advance()


                except queue.Empty:
                    pass

                # Update monitoring progress in instruction panel (direct active-tracker sync)
                if engine.guided_mode and engine._running and not engine._paused and hasattr(dashboard, 'update_monitoring_progress'):
                    current_step = engine.get_current_guided_step()
                    if current_step:
                        active_rule_id = engine._active_rule_id
                        tracker = engine._rule_trackers.get(active_rule_id)
                        if tracker is not None:
                            if tracker.state == RuleState.MONITORING:
                                elapsed = max(0.0, time.time() - tracker.monitoring_start)
                                pct = min(100, int((elapsed / max(0.01, tracker.stable_window_s)) * 100))
                                dashboard.update_monitoring_progress(pct)
                            elif (
                                tracker.state == RuleState.IDLE
                                and not step_timed_out[0]
                                and not _step_is_manual()
                            ):
                                panel = getattr(dashboard, "instruction_panel", None)
                                if getattr(panel, "_visual_state", "") == "monitoring":
                                    if hasattr(dashboard, "reset_monitoring_to_waiting"):
                                        dashboard.reset_monitoring_to_waiting(int(step_timeout_remaining[0]))
                                    elif panel is not None:
                                        panel.set_waiting()

                # Check if any workers died
                alive = [p for p in processes if p.is_alive()]
                if len(alive) == 0 and not control_event.is_set():
                    print("[Main] All workers stopped unexpectedly.")
                    logger.log_system("ERROR", "All camera workers stopped unexpectedly")
                now_w = time.time()
                if now_w - last_worker_diag[0] >= 10.0:
                    last_worker_diag[0] = now_w
                    bits = []
                    for face, proc in zip(worker_faces, processes):
                        bits.append(f"{face}={'alive' if proc.is_alive() else 'DEAD'}")
                    try:
                        dq = display_queue.qsize() if display_queue else -1
                        rq = result_queue.qsize()
                    except (NotImplementedError, OSError):
                        dq, rq = -1, -1
                    logger.log_system(
                        "INFO",
                        f"Workers {' '.join(bits)} display_q={dq} result_q={rq} alive={len(alive)}/{len(processes)}",
                    )

            timer = QTimer()
            timer.timeout.connect(poll_queues)
            timer.start(16)  # ~60fps UI refresh

            def _on_return_to_setup():
                print("[Main] Closing cameras and returning to the start screen...")
                logger.log_system("INFO", "Operator returned to start screen; stopping cameras")
                try:
                    voice.shutdown()
                except Exception:
                    pass
                try:
                    engine.stop()
                except Exception:
                    pass
                step_timer.stop()
                timer.stop()
                if qt_app:
                    qt_app.processEvents()
                _stop_camera_workers(
                    processes,
                    control_event,
                    ipc_queues=(result_queue, display_queue, ready_queue, snapshot_queue),
                )
                if dashboard and hasattr(dashboard, "unbind_worker_ipc"):
                    dashboard.unbind_worker_ipc()
                logger.stop()
                _relaunch_start_screen()

            dashboard.sig_return_to_setup.connect(_on_return_to_setup)

            dashboard.showMaximized()
            dashboard.raise_()
            dashboard.activateWindow()
            qt_app.exec()
            voice.shutdown()

        except KeyboardInterrupt:
            print("\n[Main] Shutdown requested...")
            logger.log_system("INFO", "Shutdown requested via KeyboardInterrupt")

    else:
        # OpenCV fallback / headless mode
        log_ui_throttle = {}
        LOG_UI_INTERVAL_SEC = 1.0
        try:
            while True:
                if dashboard and display_queue:
                    latest_frames = {}
                    try:
                        while True:
                            camera_id, frame = display_queue.get_nowait()
                            latest_frames[camera_id] = frame
                    except queue.Empty:
                        pass

                    for camera_id, frame in latest_frames.items():
                        dashboard.update_frame(camera_id, frame)

                    key = dashboard.show()
                    if key == ord('q'):
                        print("\n[Main] Quit requested.")
                        logger.log_system("INFO", "User requested quit")
                        break

                try:
                    while True:
                        result = result_queue.get_nowait()
                        try:
                            evaluations = engine.update_state(result)
                        except Exception as ex:
                            logger.log_system("ERROR", f"update_state failed: {ex}")
                            evaluations = []
                        for eval_result in evaluations:
                            logger.log_inspection(eval_result.to_dict())
                            if dashboard:
                                dashboard.update_result(eval_result.to_dict())
                            rid = eval_result.rule_id
                            now = time.time()
                            if now - log_ui_throttle.get(rid, 0) >= LOG_UI_INTERVAL_SEC:
                                log_ui_throttle[rid] = now
                                res_str = eval_result.result.value
                                if res_str == "PASS":
                                    print(f"[Inspection]  {res_str}  {rid}")
                                else:
                                    miss = eval_result.missing_outputs
                                    print(f"[Inspection]  {res_str}  {rid}" + (f"  (missing: {miss})" if miss else ""))
                except queue.Empty:
                    time.sleep(0.01)

        except KeyboardInterrupt:
            print("\n[Main] Shutdown requested...")
            logger.log_system("INFO", "Shutdown requested via KeyboardInterrupt")

    # ── Cleanup ──
    print("[Main] Stopping workers...")
    if dashboard:
        dashboard.close()

    _stop_camera_workers(
        processes,
        control_event,
        ipc_queues=(result_queue, display_queue, ready_queue, snapshot_queue),
    )

    logger.stop()
    print("[Main] System shutdown complete.")


if __name__ == "__main__":
    mp.freeze_support()
    main()
