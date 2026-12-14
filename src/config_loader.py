"""
Configuration Loader Module

Provides unified loading of all JSON configuration files for the
Multi-Camera Manifold Inspection System.

Files loaded:
- config/cameras.json   -> Camera definitions and mappings
- config/rois.json      -> ROI (hole) definitions per camera
- connectivity_rules.json -> Connectivity validation rules
"""

import json
import os
import re
import sys
from typing import List, Dict, Optional, Any, Tuple

def get_app_dir() -> str:
    """
    Directory containing mutable application data (`config/`, `logs/`).
    - Frozen PyInstaller `.exe`: directory containing `sys.executable`.
    - Normal Python execution: repository root (parent of `src/`).
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_bundle_dir() -> str:
    """
    Directory containing read-only bundled assets (`assets/godrej-logo.svg`).
    - Frozen PyInstaller `--onefile` / `--onedir`: `sys._MEIPASS` (falling back to `get_app_dir()`).
    - Normal Python execution: repository root (parent of `src/`).
    """
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return os.path.abspath(str(meipass))
        return get_app_dir()
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# Default paths (relative to project root)
CONFIG_DIR = "config"
CAMERAS_FILE = os.path.join(CONFIG_DIR, "cameras.json")
ROIS_FILE = os.path.join(CONFIG_DIR, "rois.json")
RULES_FILE = "connectivity_rules.json"
MANIFOLDS_REGISTRY_FILE = "manifolds_registry.json"

# Shipped defaults when registry file is missing or empty
DEFAULT_MANIFOLD_REGISTRY_ENTRIES: List[Dict[str, str]] = [
    {"label": "DALIA", "folder": "DALIA"},
]


def load_manifold_registry_entries(config_dir: str) -> List[Dict[str, Any]]:
    """Load manifold label → config folder mappings from config/manifolds_registry.json."""
    path = os.path.join(config_dir, MANIFOLDS_REGISTRY_FILE)
    if not os.path.isfile(path):
        return [dict(x) for x in DEFAULT_MANIFOLD_REGISTRY_ENTRIES]
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        ent = data.get("entries") or []
        if not ent:
            return [dict(x) for x in DEFAULT_MANIFOLD_REGISTRY_ENTRIES]
        return list(ent)
    except (json.JSONDecodeError, OSError):
        return [dict(x) for x in DEFAULT_MANIFOLD_REGISTRY_ENTRIES]


def save_manifold_registry_entries(config_dir: str, entries: List[Dict[str, Any]]) -> None:
    path = os.path.join(config_dir, MANIFOLDS_REGISTRY_FILE)
    os.makedirs(config_dir, exist_ok=True)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump({"entries": entries}, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp_path, path)


def manifold_labels(config_dir: str) -> List[str]:
    labels = [str(e["label"]) for e in load_manifold_registry_entries(config_dir) if e.get("label")]
    return labels if labels else ["DALIA"]


def manifold_folder_for_label(manifold_label: str, config_dir: str) -> Optional[str]:
    label = str(manifold_label).strip()
    for e in load_manifold_registry_entries(config_dir):
        if str(e.get("label", "")).strip() == label:
            return str(e.get("folder") or "DALIA")
    return None


def rename_manifold_entry(config_dir: str, old_label: str, new_label: str) -> Tuple[bool, str]:
    """
    Rename a manifold's display label in manifolds_registry.json and last_session.json
    while preserving its config/<folder>/ directory untouched.
    Shipped 'DALIA' is protected from renaming.
    """
    old_clean = str(old_label or "").strip()
    new_clean = str(new_label or "").strip()
    if not old_clean:
        return False, "Select a manifold to rename."
    if old_clean.upper() == "DALIA":
        return False, "The shipped 'DALIA' manifold cannot be renamed."
    if not new_clean:
        return False, "Enter a non-empty manifold name."
    if new_clean == old_clean:
        return True, ""

    entries = load_manifold_registry_entries(config_dir)
    target_idx = -1
    for idx, entry in enumerate(entries):
        lbl = str(entry.get("label", "")).strip()
        if lbl == old_clean:
            target_idx = idx
        elif lbl.lower() == new_clean.lower():
            return False, f"A manifold named '{lbl}' already exists."
    if target_idx < 0:
        return False, f"Manifold '{old_clean}' was not found in the registry."

    entries[target_idx] = dict(entries[target_idx], label=new_clean)
    save_manifold_registry_entries(config_dir, entries)

    session = load_last_session(config_dir)
    updates: Dict[str, Any] = {}
    if str(session.get("manifold") or "").strip() == old_clean:
        updates["manifold"] = new_clean
    completed = session.get("completed_manifolds")
    if isinstance(completed, list) and old_clean in completed:
        updates["completed_manifolds"] = [new_clean if x == old_clean else x for x in completed]
    if updates:
        save_last_session(config_dir, **updates)
    return True, ""


def delete_manifold_entry(
    config_dir: str, label: str, remove_files: bool = True
) -> Tuple[bool, str]:
    """
    Delete a custom manifold from manifolds_registry.json, update last_session.json,
    and optionally remove its config/<folder>/ directory (only if unshared and strictly
    inside config_dir). Shipped 'DALIA' and the last remaining manifold cannot be deleted.
    """
    import shutil

    clean = str(label or "").strip()
    if not clean:
        return False, "Select a manifold to delete."
    if clean.upper() == "DALIA":
        return False, "The shipped 'DALIA' manifold is protected and cannot be deleted."

    entries = load_manifold_registry_entries(config_dir)
    if len(entries) <= 1:
        return False, "Cannot delete the last remaining manifold."

    removed_entry: Optional[Dict[str, Any]] = None
    remaining: List[Dict[str, Any]] = []
    for entry in entries:
        if removed_entry is None and str(entry.get("label", "")).strip() == clean:
            removed_entry = entry
        else:
            remaining.append(entry)
    if removed_entry is None:
        return False, f"Manifold '{clean}' was not found in the registry."

    folder = str(removed_entry.get("folder") or "").strip()
    save_manifold_registry_entries(config_dir, remaining)

    # Clean up last_session.json references
    session = load_last_session(config_dir)
    updates: Dict[str, Any] = {}
    rem_labels = [str(e.get("label", "")).strip() for e in remaining if e.get("label")]
    fallback_label = "DALIA" if "DALIA" in rem_labels else (rem_labels[0] if rem_labels else "DALIA")
    if str(session.get("manifold") or "").strip() == clean:
        updates["manifold"] = fallback_label
    completed = session.get("completed_manifolds")
    if isinstance(completed, list):
        drop_keys = {clean}
        if folder and not any(str(e.get("folder") or "").strip() == folder for e in remaining):
            drop_keys.add(folder)
        new_completed = [x for x in completed if x not in drop_keys]
        if new_completed != completed:
            updates["completed_manifolds"] = new_completed
            updates["setup_complete"] = bool(new_completed)
    if updates:
        save_last_session(config_dir, **updates)

    # Safely remove config/<folder>/ only if no other entry points to it and it is inside config_dir
    if remove_files and folder and folder.upper() != "DALIA" and folder.lower() != "template":
        still_shared = any(
            str(e.get("folder") or "").strip().lower() == folder.lower() for e in remaining
        )
        if not still_shared:
            abs_cfg = os.path.abspath(config_dir)
            abs_target = os.path.abspath(os.path.join(abs_cfg, folder))
            if os.path.dirname(abs_target) == abs_cfg and os.path.isdir(abs_target):
                try:
                    shutil.rmtree(abs_target)
                except OSError as exc:
                    return True, f"Removed from registry, but could not delete folder '{folder}': {exc}"
    return True, ""


def list_config_subdirs_with_rules(config_dir: str) -> List[str]:
    """Folder names under config_dir that contain connectivity_rules.json (for copy template)."""
    out: List[str] = []
    if not os.path.isdir(config_dir):
        return out
    for name in sorted(os.listdir(config_dir)):
        if name.startswith(".") or name.lower() == "template":
            continue
        p = os.path.join(config_dir, name)
        if os.path.isdir(p) and os.path.isfile(os.path.join(p, "connectivity_rules.json")):
            out.append(name)
    return out


def slug_manifold_folder_id(display_name: str) -> str:
    """Filesystem-safe folder name from a display name (always valid per validate_manifold_folder_id)."""
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", (display_name or "").strip())
    s = re.sub(r"_+", "_", s).strip("_-")
    if not s or not re.match(r"^[A-Za-z0-9]", s):
        return "Manifold"
    return s


def unique_manifold_folder_id(config_dir: str, base_slug: str) -> str:
    """Return a case-insensitively unique folder id under config_dir / registry."""
    base = slug_manifold_folder_id(base_slug)
    used_lower = {
        str(e.get("folder", "")).strip().lower()
        for e in load_manifold_registry_entries(config_dir)
        if e.get("folder")
    }
    if os.path.isdir(config_dir):
        try:
            for name in os.listdir(config_dir):
                used_lower.add(name.lower())
        except OSError:
            pass
    if base.lower() not in used_lower:
        return base
    n = 2
    while f"{base}_{n}".lower() in used_lower:
        n += 1
    return f"{base}_{n}"


def validate_manifold_folder_id(folder_id: str) -> Tuple[bool, str]:
    if not folder_id or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]*$", folder_id):
        return False, "Use letters, numbers, underscore, or hyphen (must start with a letter or number)."
    if folder_id in (".", "..") or folder_id.lower() == "template":
        return False, "Reserved or invalid folder name."
    return True, ""


def load_all_cameras_from_file(cameras_file: str) -> List[Dict[str, Any]]:
    """All camera entries in cameras.json (including disabled), for face→USB and ROI filenames."""
    data = _load_json(cameras_file)
    if not data:
        return []
    return list(data.get("cameras", []))


def manifold_data_subdirectory(manifold: str, config_dir: Optional[str] = None) -> str:
    """
    Folder name under config/ where ROI files (hole_positions_*.json) live.
    If config_dir is set, resolves via manifolds_registry.json.
    Legacy fallback when config_dir is omitted (e.g. older call sites).
    """
    if config_dir:
        folder = manifold_folder_for_label(manifold, config_dir)
        if folder:
            return folder
    if not manifold:
        return "DALIA"
    m = str(manifold).strip()
    if m in ("Manifold 2", "Manifold 3"):
        return "DALIA"
    return m or "DALIA"


LAST_SESSION_FILE = "last_session.json"
FACE_ORDER = "ABCDEF"


def face_roi_basename(face: str) -> str:
    """Face A always uses hole_positions_cam0.json … Face F cam5.json (not USB index)."""
    letter = str(face).strip().upper()
    idx = FACE_ORDER.index(letter) if letter in FACE_ORDER else 0
    return f"hole_positions_cam{idx}.json"


def face_ref_image_basename(face: str) -> str:
    """Reference snapshot saved alongside hole_positions_cam{idx}.json for manifold offset tracking."""
    letter = str(face).strip().upper()
    idx = FACE_ORDER.index(letter) if letter in FACE_ORDER else 0
    return f"ref_cam{idx}.png"


def load_last_session(config_dir: str) -> Dict[str, Any]:
    path = os.path.join(config_dir, LAST_SESSION_FILE)
    data = _load_json(path) if os.path.isfile(path) else None
    return dict(data) if isinstance(data, dict) else {}


def save_last_session(config_dir: str, **updates: Any) -> None:
    """Merge fields into last_session.json. Does not drop setup_complete when saving a manifold."""
    path = os.path.join(config_dir, LAST_SESSION_FILE)
    data = load_last_session(config_dir)
    data.update(updates)
    try:
        os.makedirs(config_dir, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
    except OSError:
        pass


def load_last_manifold(config_dir: str, labels: Optional[List[str]] = None) -> str:
    known = labels or manifold_labels(config_dir)
    saved = str(load_last_session(config_dir).get("manifold") or "").strip()
    if saved and saved in known:
        return saved
    if "DALIA" in known:
        return "DALIA"
    return known[0] if known else "DALIA"


def save_last_manifold(config_dir: str, manifold: str) -> None:
    save_last_session(config_dir, manifold=str(manifold).strip())


def setup_is_complete(config_dir: str, manifold: Optional[str] = None) -> bool:
    session = load_last_session(config_dir)
    if manifold:
        folder = manifold_folder_for_label(manifold, config_dir) or slug_manifold_folder_id(manifold)
        completed = session.get("completed_manifolds")
        if isinstance(completed, list):
            if manifold in completed or folder in completed:
                return True
            return False
        # Backward compatibility: if global setup_complete is True and manifold matches saved manifold
        if session.get("setup_complete") and str(session.get("manifold") or "DALIA") == manifold:
            return True
        return False
    return bool(session.get("setup_complete"))


def mark_setup_complete(config_dir: str, complete: bool = True, manifold: Optional[str] = None) -> None:
    session = load_last_session(config_dir)
    target = str(manifold or session.get("manifold") or "DALIA").strip()
    folder = manifold_folder_for_label(target, config_dir) or slug_manifold_folder_id(target)
    has_list = isinstance(session.get("completed_manifolds"), list)
    completed = list(session.get("completed_manifolds") or [])
    if not has_list and session.get("setup_complete"):
        prev_m = str(session.get("manifold") or "DALIA").strip()
        prev_f = manifold_folder_for_label(prev_m, config_dir) or slug_manifold_folder_id(prev_m)
        for key in (prev_m, prev_f):
            if key and key not in completed:
                completed.append(key)
    if complete:
        for key in (target, folder):
            if key and key not in completed:
                completed.append(key)
    else:
        completed = [x for x in completed if x not in {target, folder}]
    save_last_session(
        config_dir,
        setup_complete=bool(complete) or bool(completed),
        completed_manifolds=completed,
    )


def hole_ids_for_face(rules: List[Dict[str, Any]], face: str) -> List[str]:
    """Unique hole_ids that appear as input or expected output on this face."""
    from connectivity_rules_io import hole_ids_for_face as _ids

    return _ids(rules, face)


def _load_json(filepath: str) -> Optional[Dict[str, Any]]:
    """
    Load and parse a JSON file.
    
    Args:
        filepath: Path to the JSON file
        
    Returns:
        Parsed JSON dict or None if file not found/invalid
    """
    if not os.path.exists(filepath):
        print(f"[ConfigLoader] Warning: File not found: {filepath}")
        return None
    
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        print(f"[ConfigLoader] Error parsing {filepath}: {e}")
        return None


def validate_enabled_cameras(cameras: List[Dict[str, Any]]) -> List[str]:
    """
    Return human-readable errors for enabled camera entries (missing fields).
    Does not reject unknown optional keys.
    """
    errors: List[str] = []
    for i, cam in enumerate(cameras):
        if not cam.get("enabled", True):
            continue
        prefix = f"Camera entry #{i + 1}"
        if cam.get("usb_index") is None:
            errors.append(f"{prefix}: missing usb_index")
        if not cam.get("face"):
            errors.append(f"{prefix}: missing face")
        if not cam.get("config"):
            errors.append(f"{prefix}: missing config (ROI filename)")
    return errors


def connectivity_rules_path_ok(config_dir: str, config_subfolder: str) -> tuple:
    """
    Return (True, path) if rules file exists under config_dir and contains a non-empty 'rules' list.
    Otherwise (False, path_or_expected).
    """
    path = os.path.normpath(
        os.path.join(os.path.abspath(config_dir), config_subfolder, RULES_FILE)
    )
    if not os.path.isfile(path):
        return False, path
    data = _load_json(path)
    if not data:
        return False, path
    rules = data.get("rules")
    if not isinstance(rules, list) or len(rules) == 0:
        return False, path
    return True, path


def load_cameras(filepath: str = CAMERAS_FILE) -> List[Dict[str, Any]]:
    """
    Load camera configurations.
    
    Returns:
        List of camera config dicts with keys:
        - usb_index: int
        - face: str (e.g., "A")
        - config: str (path to hole positions file)
        - hub: int (optional, hub number)
        - enabled: bool
    """
    data = _load_json(filepath)
    if data is None:
        return []
    
    cameras = data.get("cameras", [])
    
    # Filter to only enabled cameras
    enabled_cameras = [c for c in cameras if c.get("enabled", True)]
    
    print(f"[ConfigLoader] Loaded {len(enabled_cameras)}/{len(cameras)} enabled cameras.")
    return enabled_cameras


def get_camera_by_face(cameras: List[Dict], face: str) -> Optional[Dict]:
    """Find camera config for a specific face."""
    for cam in cameras:
        if cam.get("face") == face:
            return cam
    return None


def get_face_by_usb_index(cameras: List[Dict], usb_index: int) -> Optional[str]:
    """Get the face letter for a USB index."""
    for cam in cameras:
        if cam.get("usb_index") == usb_index:
            return cam.get("face")
    return None


def load_rois(filepath: str = ROIS_FILE, camera_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Load ROI (Region of Interest) definitions.
    
    Args:
        filepath: Path to rois.json
        camera_id: If provided, filter ROIs for this camera only
        
    Returns:
        List of ROI dicts with keys:
        - roi_id: str (e.g., "A_A1")
        - camera_id: str
        - face: str
        - hole_id: str
        - shape: str ("circle" or "rectangle")
        - cx, cy, radius (for circles)
        - x, y, width, height (for rectangles)
    """
    data = _load_json(filepath)
    if data is None:
        return []
    
    rois = data.get("rois", [])
    
    # Filter by camera_id if specified
    if camera_id:
        rois = [r for r in rois if r.get("camera_id") == camera_id]
        print(f"[ConfigLoader] Loaded {len(rois)} ROIs for {camera_id}.")
    else:
        print(f"[ConfigLoader] Loaded {len(rois)} total ROIs.")
    
    return rois


def load_rules(filepath: str = RULES_FILE) -> List[Dict[str, Any]]:
    """
    Load connectivity validation rules.
    
    Returns:
        List of rule dicts with keys:
        - rule_id: str (e.g., "FACE_A_A1")
        - input: {face: str, hole_id: str}
        - expected_outputs: [{face, hole_id, mandatory}, ...]
        - logic: str ("AND" or "OR")
        - timing: {max_delay_ms: int, min_stable_frames: int}
    """
    data = _load_json(filepath)
    if data is None:
        return []
    
    rules = data.get("rules", [])
    print(f"[ConfigLoader] Loaded {len(rules)} connectivity rules.")
    return rules


def save_rules(filepath: str, rules: List[Dict[str, Any]], backup: bool = True) -> str:
    """Atomic write of connectivity_rules.json (backup to .bak)."""
    from connectivity_rules_io import save_rules_atomic

    return save_rules_atomic(filepath, rules, backup=backup)


def get_rules_by_face(rules: List[Dict], face: str) -> List[Dict]:
    """
    Filter rules by input face.
    
    Args:
        rules: List of all rules
        face: Face to filter by (e.g., "A")
        
    Returns:
        Rules where input.face matches
    """
    return [r for r in rules if r.get("input", {}).get("face") == face]


def get_rules_by_input_hole(rules: List[Dict], face: str, hole_id: str) -> List[Dict]:
    """
    Find rules that match a specific input hole.
    
    Args:
        rules: List of all rules
        face: Input face
        hole_id: Input hole ID
        
    Returns:
        Matching rules
    """
    return [
        r for r in rules 
        if r.get("input", {}).get("face") == face 
        and r.get("input", {}).get("hole_id") == hole_id
    ]


# --- Validation Helpers ---

def validate_cameras(cameras: List[Dict]) -> bool:
    """Check that all cameras have required fields."""
    required = {"camera_id", "usb_index", "face", "resolution", "fps"}
    for cam in cameras:
        if not required.issubset(cam.keys()):
            print(f"[ConfigLoader] Invalid camera config: {cam}")
            return False
    return True


def validate_rois(rois: List[Dict]) -> bool:
    """Check that all ROIs have required fields."""
    required = {"roi_id", "camera_id", "face", "hole_id", "shape"}
    for roi in rois:
        if not required.issubset(roi.keys()):
            print(f"[ConfigLoader] Invalid ROI config: {roi}")
            return False
        
        # Check shape-specific fields
        if roi["shape"] == "circle":
            if not all(k in roi for k in ["cx", "cy", "radius"]):
                print(f"[ConfigLoader] Circle ROI missing coords: {roi['roi_id']}")
                return False
    return True


# --- Main (for testing) ---

if __name__ == "__main__":
    print("=" * 50)
    print("CONFIG LOADER TEST")
    print("=" * 50)
    
    cameras = load_cameras()
    print(f"\nCameras: {[c['camera_id'] for c in cameras]}")
    
    rois = load_rois()
    print(f"Total ROIs: {len(rois)}")
    
    # Test filtering
    rois_a = load_rois(camera_id="CAM_A")
    print(f"ROIs for CAM_A: {len(rois_a)}")
    
    rules = load_rules()
    print(f"Total Rules: {len(rules)}")
    
    # Test rule lookup
    face_a_rules = get_rules_by_face(rules, "A")
    print(f"Rules for Face A: {len(face_a_rules)}")
    
    print("\n" + "=" * 50)
    print("Validation:")
    print(f"  Cameras valid: {validate_cameras(cameras)}")
    print(f"  ROIs valid: {validate_rois(rois)}")
