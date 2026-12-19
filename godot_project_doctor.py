#!/usr/bin/env python3
"""godot-project-doctor: catch broken references before export.

Godot happily opens a project whose main scene, autoloads, scene
ext_resources, or GDScript preloads point at files that no longer exist;
the breakage usually surfaces at export time or on a teammate's machine.
This tool scans a Godot 4 project (plain text formats only, no engine
required, so it runs in CI) and reports problems the editor does not
surface until you open the affected scene, run the game, or clone the
repo on another OS:

  * missing run/main_scene, config/icon, autoload and editor-plugin paths
    from project.godot, plus any other res:// path in project settings
    (translations, audio bus layout, boot splash, theme, ...) -- Godot
    silently ignores several of those when the file is gone
  * missing ext_resource paths in .tscn / .tres files, including
    relative ("./foo.png") paths
  * missing preload("res://...") / load("res://...") literals and
    relative preloads in .gd files
  * duplicate resource UIDs (scene/resource headers, .uid and .import
    files), ext_resource UIDs that disagree with the target file's
    declared UID, UIDs no file declares (breaks on a fresh clone), and
    uid:// references that resolve to nothing
  * duplicate class_name globals, and class_name / autoload collisions
  * Input action string literals that are defined neither in
    project.godot [input] nor via InputMap.add_action() in scanned code
  * preload cycles between scripts (unsupported cyclic dependencies)
  * case-only path mismatches (works on Windows, breaks on Linux/Steam
    Deck), filenames that collide when only letter case differs, and
    Windows-unsafe filenames (reserved names, trailing dot/space,
    illegal characters) that break checkout on Windows
  * .import files whose source file is gone, and referenced importable
    assets with no .import file (import settings and UID regenerate
    differently on a fresh clone)
  * a .git repo whose .gitignore does not cover .godot/, or hides
    .uid/.import sidecars that belong in version control
  * scene-internal ExtResource("id") / SubResource("id") references to
    ids that are not defined, and duplicate ext_resource ids
  * editor plugin.cfg files whose script is missing
  * shader #include paths and C# GD.Load/ResourceLoader.Load literals
    pointing at missing files
  * group names queried but never defined (add_to_group, scene groups,
    [global_group]), and tr("KEY") literals absent from the project's
    translation CSVs
  * export_presets.cfg problems: duplicate preset names, a preset with
    no options section, include_filter patterns matching no file
  * audio bus names referenced but not defined in a bus layout or
    created with AudioServer.set_bus_name()
  * emit_signal("...") for a signal the script (or its base scripts)
    never declared
  * scene [connection] entries whose method or signal does not exist
    on the target/source node's script
  * AnimationPlayer/AnimatedSprite play("...") names defined in no
    animation library or sprite frames in the project
  * project.godot config_version other than 5 (not a Godot 4 project)
  * leftover git merge-conflict markers in scripts and scenes
  * duplicate sibling node names within a scene
  * signal .connect(_on_...) / Callable(self, "...") targets that no
    function in the script or its base scripts defines

Adoption in existing projects / CI:
  --format github   GitHub Actions workflow-command annotations
  --format sarif    SARIF 2.1.0 for code-scanning upload
  --format html     standalone HTML report
  --ignore CODE     suppress a finding code (repeatable, comma lists ok)
  --exclude GLOB    suppress findings in matching files (repeatable)
  --baseline FILE   suppress findings recorded in a baseline JSON file
  --write-baseline FILE  record current findings as the baseline, exit 0
  --orphans         also warn about files unreachable from the main
                    scene, autoloads, settings and references (opt-in;
                    dynamically loaded files will show up here)
  --max-file-size MB  warn about files larger than MB (opt-in)
  --duplicates      warn about files with identical content (opt-in)
  --node-paths      warn about $Node / get_node("...") paths that do
                    not exist in any scene attaching the script (opt-in;
                    runtime-added children will show up here)
  --all             enable --orphans, --duplicates and --node-paths
  --config FILE     JSON config (default: doctor.json in the project
                    root if present); keys: format, strict,
                    include_addons, ignore, exclude, baseline, orphans,
                    duplicates, node_paths, max_file_size. Command-line
                    options win over the config file
  --quiet           print only the summary line (text format)

Exit codes: 0 = clean, 1 = findings, 2 = not a Godot project / usage error.
Standard library only. MIT licensed.
"""

from __future__ import annotations

import argparse
import csv
import fnmatch
import hashlib
import html
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath

__version__ = "1.4.0"

SKIP_DIRS = {".godot", ".git", "__pycache__"}
RES_RE = re.compile(r'res://[^"\'\s\)\]]+')
EXT_RESOURCE_RE = re.compile(r"\[ext_resource\b[^\]]*\]")
ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
HEADER_UID_RE = re.compile(r'\[(?:gd_scene|gd_resource)\b[^\]]*\buid="(?P<uid>uid://[^"]+)"')
# The (?!\s*\+) guards skip string concatenation: preload("res://a/" + x)
# is a runtime-built path, not a literal reference.
GD_LOAD_RE = re.compile(
    r"\b(?P<fn>preload|load)\s*\(\s*(?P<q>[\"'])(?P<path>[^\"']+)(?P=q)(?!\s*\+)")
IMPORT_SOURCE_RE = re.compile(r'^source_file="(?P<path>res://[^"]+)"', re.MULTILINE)
IMPORT_UID_RE = re.compile(r'^uid="(?P<uid>uid://[^"]+)"', re.MULTILINE)
CLASS_NAME_RE = re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*class_name\s+([A-Za-z_]\w*)")
ADD_ACTION_RE = re.compile(
    r"\bInputMap\.add_action\s*\(\s*([\"'])([^\"']+)\1(?!\s*\+)")
# Input methods whose first string argument is an action name.
ACTION_METHODS = (
    "is_action_pressed", "is_action_just_pressed", "is_action_just_released",
    "get_action_strength", "get_action_raw_strength",
    "action_press", "action_release", "is_action",
)
ACTION_REF_RE = re.compile(
    r"\b(?:" + "|".join(ACTION_METHODS)
    + r")\s*\(\s*([\"'])([^\"']+)\1(?!\s*\+)")
ACTION_MULTI_RE = re.compile(
    r"\b(?:get_axis|get_vector)\s*\(\s*([\"'])([^\"']+)\1(?!\s*\+)"
    r"\s*,\s*([\"'])([^\"']+)\3(?!\s*\+)"
    r"(?:\s*,\s*([\"'])([^\"']+)\5(?!\s*\+)"
    r"\s*,\s*([\"'])([^\"']+)\7(?!\s*\+))?")
IMPORTABLE_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".webp", ".svg", ".bmp", ".tga", ".exr", ".hdr",
    ".wav", ".ogg", ".mp3", ".glb", ".gltf", ".fbx", ".dae",
    ".ttf", ".otf", ".woff", ".woff2",
}
# Suffixes whose files can declare a UID (header, .uid sidecar, or .import).
UID_BEARING_SUFFIXES = IMPORTABLE_SUFFIXES | {
    ".tscn", ".tres", ".gd", ".cs", ".shader", ".gdshader",
}
WINDOWS_RESERVED = (
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
WINDOWS_ILLEGAL = set('<>:"|?*')
# Godot 4 built-in input actions (ProjectSettings input/ui_*). An
# ui_-prefixed name outside this list is probably a typo, so it is
# warned about like any other undefined action.
BUILTIN_UI_ACTIONS = {
    "ui_accept", "ui_cancel", "ui_copy", "ui_cut", "ui_down", "ui_end",
    "ui_filedialog_refresh", "ui_filedialog_show_hidden",
    "ui_filedialog_up_one_level", "ui_focus_next", "ui_focus_prev",
    "ui_graph_delete", "ui_graph_duplicate", "ui_home", "ui_left",
    "ui_menu", "ui_page_down", "ui_page_up", "ui_paste", "ui_redo",
    "ui_right", "ui_select", "ui_swap_input_direction",
    "ui_text_add_selection_for_next_occurrence", "ui_text_backspace",
    "ui_text_backspace_all_to_left", "ui_text_backspace_word",
    "ui_text_caret_add_above", "ui_text_caret_add_below",
    "ui_text_caret_document_end", "ui_text_caret_document_start",
    "ui_text_caret_down", "ui_text_caret_left", "ui_text_caret_line_end",
    "ui_text_caret_line_start", "ui_text_caret_page_down",
    "ui_text_caret_page_up", "ui_text_caret_right", "ui_text_caret_up",
    "ui_text_caret_word_left", "ui_text_caret_word_right",
    "ui_text_clear_carets_and_selection",
    "ui_text_completion_accept", "ui_text_completion_query",
    "ui_text_completion_replace", "ui_text_dedent", "ui_text_delete",
    "ui_text_delete_all_to_right", "ui_text_delete_word", "ui_text_indent",
    "ui_text_newline", "ui_text_newline_above", "ui_text_newline_blank",
    "ui_text_scroll_down", "ui_text_scroll_up", "ui_text_select_all",
    "ui_text_select_word_under_caret",
    "ui_text_skip_selection_for_next_occurrence", "ui_text_submit",
    "ui_text_toggle_insert_mode", "ui_undo", "ui_unicode_start", "ui_up",
}
ACTION_NAME_RE = re.compile(r"[\w./\- ]+")
SUB_RESOURCE_RE = re.compile(r"\[sub_resource\b[^\]]*\]")
EXT_REF_RE = re.compile(r'\bExtResource\(\s*"([^"]+)"\s*\)')
SUB_REF_RE = re.compile(r'\bSubResource\(\s*"([^"]+)"\s*\)')
NODE_GROUPS_RE = re.compile(r"\bgroups=\[([^\]]*)\]")
SHADER_INCLUDE_RE = re.compile(r'^\s*#include\s+"([^"]+)"', re.MULTILINE)
CS_LOAD_RE = re.compile(
    r"\b(?:GD\.Load(?:<[^>]+>)?|ResourceLoader\.(?:Load|LoadThreadedRequest)"
    r"(?:<[^>]+>)?)"
    r'\s*\(\s*"([^"]+)"(?!\s*\+)')
GROUP_DEF_RE = re.compile(
    r"\badd_to_group\s*\(\s*([\"'])([^\"']+)\1(?!\s*\+)")
GROUP_REF_RE = re.compile(
    r"\b(?:get_nodes_in_group|get_first_node_in_group|is_in_group|"
    r"call_group|set_group)\s*\(\s*([\"'])([^\"']+)\1(?!\s*\+)")
TR_RE = re.compile(
    r"\btr\s*\(\s*([\"'])([^\"']+)\1(?!\s*\+)")
TR_N_RE = re.compile(
    r"\btr_n\s*\(\s*([\"'])([^\"']+)\1(?!\s*\+)"
    r"\s*,\s*([\"'])([^\"']+)\3(?!\s*\+)")
LOCALE_HEADER_RE = re.compile(r"[a-z]{2,3}(?:[_-][A-Za-z]{2,})?")
BUS_REF_RE = re.compile(
    r"\bget_bus_index\s*\(\s*([\"'])([^\"']+)\1(?!\s*\+)")
BUS_DEF_RE = re.compile(
    r"\bset_bus_name\s*\([^,]+,\s*([\"'])([^\"']+)\1(?!\s*\+)")
BUS_DEF_DYNAMIC_RE = re.compile(
    r"\bset_bus_name\s*\([^,]+,\s*(?![\"'])[A-Za-z_]")
BUS_GUARD_RE = re.compile(r"^\s*\)\s*(?:>=|<=|!=|==|<|>)\s*-?\d")
BUS_LAYOUT_NAME_RE = re.compile(r'^bus/\d+/name\s*=\s*&?"([^"]+)"', re.MULTILINE)
BUS_PROPERTY_RE = re.compile(r'^bus\s*=\s*&"([^"]+)"', re.MULTILINE)
SIGNAL_DEF_RE = re.compile(r"^\s*signal\s+([A-Za-z_]\w*)")
EXTENDS_RE = re.compile(
    r'^\s*(?:@\w+\s+)?(?:class_name\s+\w+\s+)?extends\s+'
    r'(?:"([^"]+)"|([A-Za-z_][\w.]*))')
EMIT_SIGNAL_RE = re.compile(
    r"(?:(?<![\w.])|self\.)emit_signal\s*\(\s*([\"'])([^\"']+)\1(?!\s*\+)")
# Common built-in signals: emitting one by name is unusual but legal.
BUILTIN_SIGNALS = {
    "ready", "tree_entered", "tree_exiting", "tree_exited",
    "child_entered_tree", "child_exiting_tree", "renamed", "script_changed",
    "property_list_changed", "visibility_changed", "hidden", "draw",
    "resized", "gui_input", "mouse_entered", "mouse_exited",
    "focus_entered", "focus_exited", "pressed", "toggled", "button_down",
    "button_up", "timeout", "body_entered", "body_exited", "area_entered",
    "area_exited", "input_event", "finished", "animation_finished",
    "animation_started", "value_changed", "text_changed", "item_selected",
    "node_added", "node_removed", "process_frame", "physics_frame",
}
RES_LITERAL_RE = re.compile(r"res://[^\"'\s)\]]+")
IDENT_RE = re.compile(r"[A-Za-z_]\w*")
FUNC_DEF_RE = re.compile(r"^\s*(?:static\s+)?func\s+([A-Za-z_]\w*)")
CONNECTION_RE = re.compile(r"^\[connection\s+([^\]]+)\]", re.MULTILINE)
NODE_SECTION_RE = re.compile(r"^\[node\s+([^\]]+)\]", re.MULTILINE)
SCRIPT_ASSIGN_RE = re.compile(r'^script\s*=\s*ExtResource\("([^"]+)"\)',
                              re.MULTILINE)
ANIM_LIBRARY_DATA_RE = re.compile(r"_data\s*=\s*\{([^}]*)\}", re.DOTALL)
ANIM_KEY_RE = re.compile(r'"([^"]+)"\s*:')
SPRITE_FRAME_NAME_RE = re.compile(r'"name"\s*:\s*&"([^"]+)"')
ANIM_PLAY_RE = re.compile(
    r"\.(?:play|play_backwards|queue)\s*\(\s*([\"'])([^\"']+)\1(?!\s*\+)")
RES_WRITE_RE = re.compile(
    r"(?:FileAccess\.open\s*\(\s*([\"'])(res://[^\"']+)\1\s*,\s*"
    r"(?:FileAccess\.)?(?:WRITE|WRITE_READ|READ_WRITE)\b"
    r"|ResourceSaver\.save\s*\((?:[^,()]|\([^()]*\))+,\s*"
    r"([\"'])(res://[^\"']+)\3)")
FEATURE_TAG_RE = re.compile(
    r"OS\.has_feature\s*\(\s*([\"'])([^\"']+)\1\s*\)")
BUILTIN_FEATURE_TAGS = {
    "windows", "linux", "macos", "android", "ios", "web", "bsd",
    "editor", "debug", "release", "template", "template_debug",
    "template_release", "x86_32", "x86_64", "arm32", "arm64",
    "riscv64", "wasm32", "wasm64", "pc", "mobile", "movie",
    "dedicated_server", "double", "single", "threads", "nothreads",
    "etc2", "s3tc", "astc", "bptc", "vulkan", "opengl3", "opengl3_es",
    "d3d12", "metal", "forward_plus", "mobile_rendering",
    "gl_compatibility", "64", "32",
}
CONFIG_VERSION_RE = re.compile(r"^config_version\s*=\s*(\d+)", re.MULTILINE)
CONFLICT_MARKER_RE = re.compile(r"^(?:<{7} |>{7} |={7}$)", re.MULTILINE)
CONNECT_CALLABLE_RE = re.compile(
    r"\.connect\s*\(\s*(_on_[A-Za-z0-9_]*)\s*[.,)]")
CALLABLE_SELF_RE = re.compile(
    r"Callable\s*\(\s*self\s*,\s*([\"'])([A-Za-z_]\w*)\1")
NODE_REF_RE = re.compile(
    r"\$%([A-Za-z_]\w*)"
    r"|\$\"([^\"]+)\""
    r"|\$([A-Za-z_]\w*(?:/[A-Za-z_]\w*)*)"
    r"|(?:(?<![\w.])|self\.)get_node\s*\(\s*([\"'])([^\"']+)\4(?!\s*\+)")
UNIQUE_NAME_RE = re.compile(r"^unique_name_in_owner\s*=\s*true", re.MULTILINE)
BUILTIN_METHODS = {
    "queue_free", "show", "hide", "play", "stop", "pause", "grab_focus",
    "release_focus", "set_visible", "set_text", "clear", "popup",
    "popup_centered", "close", "open", "select", "deselect", "reset",
    "restart", "start", "set_paused", "toggle", "accept", "cancel",
}
ORPHAN_SUFFIXES = IMPORTABLE_SUFFIXES | {
    ".tscn", ".tres", ".gd", ".cs", ".gdshader", ".gdshaderinc",
    ".translation", ".csv", ".json", ".txt", ".fontdata",
}


@dataclass
class Finding:
    severity: str  # "error" | "warning"
    code: str
    file: str  # project-relative path of the file containing the reference
    reference: str  # the res:// path (or uid / name) in question
    message: str


@dataclass
class Scan:
    """Mutable state shared across the checks of one diagnose() run."""

    root: Path
    include_addons: bool
    findings: list[Finding] = field(default_factory=list)
    # res:// path -> first file that referenced it (existing files only
    # are kept for the missing-.import check, decided later).
    referenced: dict[str, str] = field(default_factory=dict)
    checked_refs: set[str] = field(default_factory=set)
    # uid -> resource paths it resolves to; path -> uids it declares.
    uid_to_paths: dict[str, set[str]] = field(default_factory=dict)
    path_to_uids: dict[str, set[str]] = field(default_factory=dict)
    autoload_names: set[str] = field(default_factory=set)
    input_actions: set[str] = field(default_factory=set)
    runtime_actions: set[str] = field(default_factory=set)
    action_refs: list[tuple[str, str]] = field(default_factory=list)
    class_names: dict[str, list[str]] = field(default_factory=dict)
    addon_class_names: dict[str, list[str]] = field(default_factory=dict)
    gdignored: tuple[str, ...] = ()  # rel dir prefixes Godot ignores
    group_defs: set[str] = field(default_factory=set)
    group_refs: list[tuple[str, str]] = field(default_factory=list)
    tr_refs: list[tuple[str, str]] = field(default_factory=list)
    shader_graph: dict[str, set[str]] = field(default_factory=dict)
    edges: dict[str, set[str]] = field(default_factory=dict)
    bus_defs: set[str] = field(default_factory=lambda: {"Master"})
    bus_refs: list[tuple[str, str]] = field(default_factory=list)
    bus_dynamic: bool = False
    script_signals: dict[str, set[str]] = field(default_factory=dict)
    script_extends: dict[str, str] = field(default_factory=dict)
    emit_refs: list[tuple[str, str]] = field(default_factory=list)
    orphans: bool = False
    script_texts: dict[str, str] = field(default_factory=dict)
    script_funcs: dict[str, set[str]] = field(default_factory=dict)
    scene_node_scripts: dict[str, dict[str, str]] = field(
        default_factory=dict)
    scene_nodes: dict[str, set[str]] = field(default_factory=dict)
    scene_instances: dict[str, set[str]] = field(default_factory=dict)
    connections: list[tuple[str, str, str, str, str]] = field(
        default_factory=list)
    animation_names: set[str] = field(default_factory=set)
    animation_refs: list[tuple[str, str]] = field(default_factory=list)
    feature_refs: list[tuple[str, str]] = field(default_factory=list)
    custom_feature_tags: set[str] = field(default_factory=set)
    max_file_size_mb: float | None = None
    connect_refs: list[tuple[str, str]] = field(default_factory=list)
    duplicates: bool = False
    node_paths_check: bool = False
    node_refs: list[tuple[str, str]] = field(default_factory=list)
    scene_unique_names: dict[str, set[str]] = field(default_factory=dict)
    _file_cache: dict = field(default_factory=dict, repr=False)

    def files(self, include_addons: bool | None = None,
              gdignored: tuple[str, ...] | None = None) -> list[Path]:
        if include_addons is None:
            include_addons = self.include_addons
        if gdignored is None:
            gdignored = self.gdignored
        key = (include_addons, gdignored)
        if key not in self._file_cache:
            if "_all" not in self._file_cache:
                self._file_cache["_all"] = list_project_rel_paths(self.root)
            self._file_cache[key] = [
                self.root / rel for rel in self._file_cache["_all"]
                if (include_addons or rel.split("/")[0] != "addons")
                and not any(rel.startswith(prefix) for prefix in gdignored)]
        return self._file_cache[key]
    preload_graph: dict[str, set[str]] = field(default_factory=dict)

    def add(self, severity: str, code: str, file: str, reference: str,
            message: str) -> None:
        self.findings.append(Finding(severity, code, file, reference, message))


def res_to_path(root: Path, res: str) -> Path:
    return root / res[len("res://"):]


def case_mismatch(root: Path, res: str) -> str | None:
    """Return the on-disk relative path if `res` exists only with different
    letter casing, else None. Exact matches return None too."""
    rel = res[len("res://"):]
    if (root / rel).exists():
        return None
    current = root
    actual_parts: list[str] = []
    for part in Path(rel).parts:
        if not current.is_dir():
            return None
        match = None
        for entry in current.iterdir():
            if entry.name.lower() == part.lower():
                match = entry
                break
        if match is None:
            return None
        actual_parts.append(match.name)
        current = match
    return "/".join(actual_parts)


def check_reference(scan: Scan, source: str, res: str, code: str,
                    severity: str = "error") -> bool:
    """Check a res:// reference. Returns True if the exact path exists."""
    res = res.split("::")[0]  # strip sub-resource suffixes if any
    scan.edges.setdefault(source, set()).add(res[len("res://"):])
    scan.checked_refs.add(res)
    scan.referenced.setdefault(res, source)
    if res_to_path(scan.root, res).exists():
        return True
    actual = case_mismatch(scan.root, res)
    if actual is not None:
        scan.add("warning", "case-mismatch", source, res,
                 f"path casing differs from disk (res://{actual}); "
                 "breaks on case-sensitive filesystems")
    else:
        scan.add(severity, code, source, res,
                 "referenced file does not exist")
    return False


def check_uid_reference(scan: Scan, source: str, uid: str) -> None:
    for target in scan.uid_to_paths.get(uid, set()):
        scan.edges.setdefault(source, set()).add(target)
    if uid not in scan.uid_to_paths:
        scan.add("error", "unresolved-uid", source, uid,
                 "uid:// reference does not resolve to any file in the project")


def parse_project_godot(text: str) -> dict[str, dict[str, str]]:
    """Minimal section/key parser for project.godot.

    Values may span multiple lines (input maps); only single-line
    key=value pairs are captured, which covers every key we check.
    """
    sections: dict[str, dict[str, str]] = {}
    current = ""
    sections[current] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            current = stripped[1:-1]
            sections.setdefault(current, {})
        elif "=" in stripped and not stripped.startswith(";"):
            key, _, value = stripped.partition("=")
            sections[current][key.strip().strip('"')] = value.strip()
    return sections


def unquote(value: str) -> str:
    return value[1:-1] if len(value) >= 2 and value[0] == value[-1] == '"' else value


def read_text_safe(scan: Scan, path: Path, rel: str) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        scan.add("warning", "unreadable-file", rel, "",
                 f"file could not be read ({exc.strerror or exc}); "
                 "it was skipped")
        return ""


def check_project_godot(scan: Scan) -> None:
    text = read_text_safe(scan, scan.root / "project.godot",
                          "project.godot")
    cfg = parse_project_godot(text)
    app = cfg.get("application", {})
    if CONFLICT_MARKER_RE.search(text):
        scan.add("error", "merge-conflict-marker", "project.godot", "",
                 "leftover git merge-conflict markers; the file will "
                 "not parse")
    version_match = CONFIG_VERSION_RE.search(text)
    if version_match and version_match.group(1) != "5":
        scan.add("warning", "unsupported-config-version", "project.godot",
                 "config_version=" + version_match.group(1),
                 "config_version is not 5, so this is not a Godot 4 "
                 "project (4 = Godot 3); this tool's checks target "
                 "Godot 4 and results may be misleading")

    if not app.get("config/name"):
        scan.add("warning", "missing-name", "project.godot", "",
                 "application config/name is not set")
    main_scene = unquote(app.get("run/main_scene", ""))
    if not main_scene:
        scan.add("warning", "missing-main-scene", "project.godot", "",
                 "application run/main_scene is not set")
    elif main_scene.startswith("res://"):
        check_reference(scan, "project.godot", main_scene,
                        "missing-main-scene-file")
    elif main_scene.startswith("uid://"):
        check_uid_reference(scan, "project.godot", main_scene)
    icon = unquote(app.get("config/icon", ""))
    if icon.startswith("res://"):
        check_reference(scan, "project.godot", icon,
                        "missing-icon", severity="warning")

    for name, value in cfg.get("autoload", {}).items():
        scan.autoload_names.add(name)
        path = unquote(value).lstrip("*")  # leading * = enabled singleton
        if path.startswith("res://"):
            check_reference(scan, "project.godot", path, "missing-autoload")
        elif path.startswith("uid://"):
            check_uid_reference(scan, "project.godot", path)

    enabled = cfg.get("editor_plugins", {}).get("enabled", "")
    for res in RES_RE.findall(enabled):
        check_reference(scan, "project.godot", res, "missing-editor-plugin")

    scan.group_defs.update(cfg.get("global_group", {}).keys())

    for key, value in cfg.get("input", {}).items():
        if value.startswith("{"):
            scan.input_actions.add(key)

    # Every other res:// path in project settings (translations, audio
    # bus layout, boot splash, custom theme/font, default environment,
    # ...). Godot silently ignores several of these when missing.
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(";"):
            continue
        key = stripped.partition("=")[0].strip() if "=" in stripped else ""
        for res in RES_RE.findall(line):
            res = res.rstrip(",")
            if res in scan.checked_refs or res == "res://":
                continue
            if any(ch in res for ch in "*?%{}") or res.endswith("/"):
                continue  # pattern / template / directory, not a file path
            where = f" ({key})" if key else ""
            scan.checked_refs.add(res)
            scan.referenced.setdefault(res, "project.godot")
            if res_to_path(scan.root, res).exists():
                continue
            actual = case_mismatch(scan.root, res)
            if actual is not None:
                scan.add("warning", "case-mismatch", "project.godot", res,
                         f"path casing differs from disk (res://{actual}); "
                         "breaks on case-sensitive filesystems")
            else:
                scan.add("warning", "missing-project-resource",
                         "project.godot", res,
                         f"project setting{where} points at a file that "
                         "does not exist; Godot silently ignores some "
                         "missing setting paths")


def strip_gd_comment(line: str) -> str:
    """Remove a trailing # comment that is outside a string literal."""
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            if ch == quote and (i == 0 or line[i - 1] != "\\"):
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "#":
            return line[:i]
    return line


def inside_string(code: str, pos: int) -> bool:
    """True if pos sits inside a string literal on this line, e.g. a test
    asserting source.contains("Input.is_action_pressed(\"jump\")")."""
    quote = ""
    i = 0
    while i < pos:
        ch = code[i]
        if quote:
            if ch == quote and code[i - 1] != "\\":
                quote = ""
        elif ch in "\"'":
            quote = ch
        i += 1
    return bool(quote)


def find_gdignored(root: Path) -> tuple[str, ...]:
    """Directories containing a .gdignore file: Godot does not import or
    scan anything under them, so neither do we."""
    ignored = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        if ".gdignore" in filenames:
            rel = Path(dirpath).relative_to(root).as_posix()
            ignored.append("" if rel == "." else rel + "/")
            dirnames[:] = []  # everything below is ignored too
    return tuple(ignored)


def iter_project_files(root: Path, include_addons: bool,
                       gdignored: tuple[str, ...] = ()):
    for rel in list_project_rel_paths(root):
        if not include_addons and rel.split("/")[0] == "addons":
            continue
        if any(rel.startswith(prefix) for prefix in gdignored):
            continue
        yield root / rel


def list_project_rel_paths(root: Path) -> list[str]:
    """One os.walk pass; relative POSIX paths, sorted. This is the
    hot path on large projects, so avoid pathlib per-file overhead."""
    rel_paths: list[str] = []
    root_str = str(root)
    for dirpath, dirnames, filenames in os.walk(root_str):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        rel_dir = os.path.relpath(dirpath, root_str)
        prefix = "" if rel_dir == "." else rel_dir.replace(os.sep, "/") + "/"
        for filename in filenames:
            rel_paths.append(prefix + filename)
    rel_paths.sort()
    return rel_paths


def read_head(path: Path, limit: int = 16384) -> str:
    try:
        with path.open("rb") as fh:
            return fh.read(limit).decode("utf-8", errors="replace")
    except OSError:
        return ""


def build_uid_registry(scan: Scan) -> None:
    """Map every declared UID to its resource path, and vice versa.

    Addons are always registered (so references into them resolve) even
    when they are not scanned for findings; duplicate-UID findings are
    only reported among scanned files.
    """
    declaring: dict[str, list[str]] = {}

    def register(uid: str, resource_rel: str, declaring_rel: str,
                 scanned: bool) -> None:
        scan.uid_to_paths.setdefault(uid, set()).add(resource_rel)
        scan.path_to_uids.setdefault(resource_rel, set()).add(uid)
        if scanned:
            declaring.setdefault(uid, []).append(declaring_rel)

    for path in scan.files(include_addons=True):
        rel = path.relative_to(scan.root).as_posix()
        scanned = scan.include_addons or not rel.startswith("addons/")
        suffix = path.suffix.lower()
        if suffix in (".tscn", ".tres"):
            header = HEADER_UID_RE.search(read_head(path))
            if header:
                register(header.group("uid"), rel, rel, scanned)
        elif suffix == ".uid":
            uid = read_head(path).strip()
            if uid.startswith("uid://"):
                register(uid, rel[: -len(".uid")], rel, scanned)
        elif suffix == ".gd" and not scanned:
            # Addon class_names join Godot's global registry, so a
            # scanned script colliding with one is a real conflict even
            # though addon internals are not scanned for findings.
            text = read_text_safe(scan, path, rel)
            for line in text.splitlines():
                match = CLASS_NAME_RE.match(strip_gd_comment(line))
                if match:
                    scan.addon_class_names.setdefault(
                        match.group(1), []).append(rel)
                    break
        elif suffix == ".import":
            head = read_head(path)
            match = IMPORT_UID_RE.search(head)
            if match:
                source = IMPORT_SOURCE_RE.search(head)
                resource_rel = (source.group("path")[len("res://"):]
                                if source else rel[: -len(".import")])
                register(match.group("uid"), resource_rel, rel, scanned)

    for uid, owners in sorted(declaring.items()):
        if len(owners) > 1:
            scan.add("error", "duplicate-uid", owners[0], uid,
                     "same UID declared by: " + ", ".join(owners))


def check_ext_resource_uid(scan: Scan, source: str, uid: str,
                           target_rel: str) -> None:
    declared = scan.path_to_uids.get(target_rel, set())
    if uid in declared:
        return
    if declared:
        resolves_elsewhere = scan.uid_to_paths.get(uid, set()) - {target_rel}
        if resolves_elsewhere:
            scan.add("error", "uid-mismatch", source, uid,
                     f"ext_resource UID resolves to "
                     f"{', '.join(sorted(resolves_elsewhere))}, not "
                     f"res://{target_rel} (which declares "
                     f"{', '.join(sorted(declared))}); Godot prefers the "
                     "UID, so this may silently load the wrong resource")
        else:
            scan.add("warning", "uid-mismatch", source, uid,
                     f"ext_resource UID disagrees with res://{target_rel}, "
                     f"which declares {', '.join(sorted(declared))}; "
                     "Godot falls back to the text path with a warning, "
                     "and the stale UID may break after a reimport")
    elif Path(target_rel).suffix.lower() in UID_BEARING_SUFFIXES:
        # A referenced importable asset without .import gets its own
        # finding; do not double-report the same root cause.
        if (Path(target_rel).suffix.lower() in IMPORTABLE_SUFFIXES
                and not (scan.root / (target_rel + ".import")).exists()):
            return
        scan.add("warning", "uid-not-declared", source, uid,
                 f"no file declares this UID for res://{target_rel} "
                 "(no header/.uid/.import entry); it may only exist in "
                 "the local .godot UID cache and break on a fresh clone")


def resolve_relative(source_rel: str, ref: str) -> str | None:
    """Resolve a path relative to the referencing file, project-relative.
    Returns None if it escapes the project root."""
    parts = list(PurePosixPath(source_rel).parent.parts)
    if parts == ["."]:
        parts = []
    for part in PurePosixPath(ref).parts:
        if part in (".", ""):
            continue
        if part == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(part)
    return "/".join(parts)


def check_scene_file(scan: Scan, rel: str, text: str) -> None:
    ext_ids: list[str] = []
    ext_paths: dict[str, str] = {}
    for match in EXT_RESOURCE_RE.finditer(text):
        attrs = dict(ATTR_RE.findall(match.group(0)))
        if attrs.get("id"):
            ext_ids.append(attrs["id"])
        path, uid = attrs.get("path", ""), attrs.get("uid", "")
        if attrs.get("id") and path:
            if path.startswith("res://"):
                ext_paths[attrs["id"]] = path[len("res://"):]
            elif not path.startswith("uid://"):
                resolved = resolve_relative(rel, path)
                if resolved:
                    ext_paths[attrs["id"]] = resolved
        if path.startswith("res://"):
            if check_reference(scan, rel, path, "missing-ext-resource") and uid:
                check_ext_resource_uid(scan, rel, uid, path[len("res://"):])
        elif path.startswith("uid://"):
            check_uid_reference(scan, rel, path)
        elif path:
            target_rel = resolve_relative(rel, path)
            if target_rel is None:
                scan.add("error", "missing-ext-resource", rel, path,
                         "relative ext_resource path escapes the project root")
            else:
                check_reference(scan, rel, "res://" + target_rel,
                                "missing-ext-resource")
                if uid and (scan.root / target_rel).exists():
                    check_ext_resource_uid(scan, rel, uid, target_rel)
        elif uid:
            check_uid_reference(scan, rel, uid)

    for ext_id in sorted({i for i in ext_ids if ext_ids.count(i) > 1}):
        scan.add("error", "duplicate-ext-resource-id", rel, ext_id,
                 "ext_resource id is defined more than once in this file")
    sub_ids = {dict(ATTR_RE.findall(m.group(0))).get("id", "")
               for m in SUB_RESOURCE_RE.finditer(text)}
    for ref in sorted(set(EXT_REF_RE.findall(text)) - set(ext_ids)):
        scan.add("error", "undefined-ext-resource-id", rel, ref,
                 'ExtResource("%s") has no matching ext_resource '
                 "definition; the scene fails to load" % ref)
    for ref in sorted(set(SUB_REF_RE.findall(text)) - sub_ids):
        scan.add("error", "undefined-sub-resource-id", rel, ref,
                 'SubResource("%s") has no matching sub_resource '
                 "definition; the scene fails to load" % ref)
    for groups in NODE_GROUPS_RE.findall(text):
        scan.group_defs.update(re.findall(r'"([^"]+)"', groups))
    scan.bus_defs.update(BUS_LAYOUT_NAME_RE.findall(text))
    if scan.orphans:
        for literal in RES_LITERAL_RE.findall(text):
            scan.edges.setdefault(rel, set()).add(
                literal[len("res://"):].split("::")[0])
    for bus in BUS_PROPERTY_RE.findall(text):
        scan.bus_refs.append((rel, bus))
    for data in ANIM_LIBRARY_DATA_RE.findall(text):
        scan.animation_names.update(ANIM_KEY_RE.findall(data))
    if "SpriteFrames" in text:
        scan.animation_names.update(SPRITE_FRAME_NAME_RE.findall(text))
    node_scripts: dict[str, str] = {}
    node_paths: set[str] = set()
    instance_paths: set[str] = set()
    sections = re.split(r"(?=^\[)", text, flags=re.MULTILINE)
    for section in sections:
        node_match = NODE_SECTION_RE.match(section)
        if not node_match:
            continue
        attrs = dict(ATTR_RE.findall(node_match.group(1)))
        name, parent = attrs.get("name", ""), attrs.get("parent")
        if parent is None:
            node_path = "."
        elif parent == ".":
            node_path = name
        else:
            node_path = parent + "/" + name
        if node_path in node_paths:
            scan.add("error", "duplicate-node-name", rel, node_path,
                     "two sibling nodes share this name/path; Godot "
                     "node paths must be unique within a scene")
        if UNIQUE_NAME_RE.search(section):
            scan.scene_unique_names.setdefault(rel, set()).add(name)
        node_paths.add(node_path)
        if "instance" in node_match.group(1):
            instance_paths.add(node_path)
        script_match = SCRIPT_ASSIGN_RE.search(section)
        if script_match and script_match.group(1) in ext_paths:
            node_scripts[node_path] = ext_paths[script_match.group(1)]
    if node_scripts:
        scan.scene_node_scripts[rel] = node_scripts
    if node_paths:
        scan.scene_nodes[rel] = node_paths
        scan.scene_instances[rel] = instance_paths
    for match in CONNECTION_RE.finditer(text):
        attrs = dict(ATTR_RE.findall(match.group(1)))
        scan.connections.append((
            rel, attrs.get("signal", ""), attrs.get("from", "."),
            attrs.get("to", "."), attrs.get("method", "")))


def check_script_file(scan: Scan, rel: str, text: str) -> None:
    is_tool_script = any(
        line.strip() == "@tool" for line in text.splitlines()[:5])
    if scan.orphans:
        scan.script_texts[rel] = text
        for literal in RES_LITERAL_RE.findall(text):
            scan.edges.setdefault(rel, set()).add(
                literal[len("res://"):].split("::")[0])
    for line in text.splitlines():
        code = strip_gd_comment(line)
        if not code.strip():
            continue
        class_match = CLASS_NAME_RE.match(code)
        if class_match:
            scan.class_names.setdefault(class_match.group(1), []).append(rel)
        for match in ADD_ACTION_RE.finditer(code):
            if not inside_string(code, match.start()):
                scan.runtime_actions.add(match.group(2))
        for match in ACTION_REF_RE.finditer(code):
            if not inside_string(code, match.start()):
                scan.action_refs.append((rel, match.group(2)))
        for match in ACTION_MULTI_RE.finditer(code):
            if inside_string(code, match.start()):
                continue
            for group in (2, 4, 6, 8):
                if match.group(group):
                    scan.action_refs.append((rel, match.group(group)))
        for match in GROUP_DEF_RE.finditer(code):
            if not inside_string(code, match.start()):
                scan.group_defs.add(match.group(2))
        for match in GROUP_REF_RE.finditer(code):
            if not inside_string(code, match.start()):
                scan.group_refs.append((rel, match.group(2)))
        for match in TR_RE.finditer(code):
            if not inside_string(code, match.start()):
                scan.tr_refs.append((rel, match.group(2)))
        for match in TR_N_RE.finditer(code):
            if not inside_string(code, match.start()):
                scan.tr_refs.append((rel, match.group(2)))
                scan.tr_refs.append((rel, match.group(4)))
        func_match = FUNC_DEF_RE.match(code)
        if func_match:
            scan.script_funcs.setdefault(rel, set()).add(func_match.group(1))
        if scan.node_paths_check:
            for match in NODE_REF_RE.finditer(code):
                if inside_string(code, match.start()):
                    continue
                ref = (("%" + match.group(1)) if match.group(1)
                       else match.group(2) or match.group(3)
                       or match.group(5))
                if ref:
                    scan.node_refs.append((rel, ref))
        for match in CONNECT_CALLABLE_RE.finditer(code):
            if not inside_string(code, match.start()):
                scan.connect_refs.append((rel, match.group(1)))
        for match in CALLABLE_SELF_RE.finditer(code):
            if not inside_string(code, match.start()):
                scan.connect_refs.append((rel, match.group(2)))
        for match in ANIM_PLAY_RE.finditer(code):
            if not inside_string(code, match.start()):
                scan.animation_refs.append((rel, match.group(2)))
        for match in FEATURE_TAG_RE.finditer(code):
            if not inside_string(code, match.start()):
                scan.feature_refs.append((rel, match.group(2)))
        if not is_tool_script:
            for match in RES_WRITE_RE.finditer(code):
                if inside_string(code, match.start()):
                    continue
                target = match.group(2) or match.group(4)
                scan.add("error", "res-write", rel, target,
                         "writing to res:// fails in an exported game "
                         "(read-only); use user:// for saved data")
        signal_match = SIGNAL_DEF_RE.match(code)
        if signal_match:
            scan.script_signals.setdefault(rel, set()).add(
                signal_match.group(1))
        extends_match = EXTENDS_RE.match(code)
        if extends_match and rel not in scan.script_extends:
            scan.script_extends[rel] = (extends_match.group(1)
                                        or extends_match.group(2))
        for match in BUS_DEF_RE.finditer(code):
            if not inside_string(code, match.start()):
                scan.bus_defs.add(match.group(2))
        if BUS_DEF_DYNAMIC_RE.search(code):
            # Buses are created with computed names at runtime; which
            # names exist cannot be known statically.
            scan.bus_dynamic = True
        for match in BUS_REF_RE.finditer(code):
            if inside_string(code, match.start()):
                continue
            if BUS_GUARD_RE.match(code[match.end():]):
                continue  # existence check, e.g. get_bus_index("X") >= 0
            scan.bus_refs.append((rel, match.group(2)))
        for match in EMIT_SIGNAL_RE.finditer(code):
            if not inside_string(code, match.start()):
                scan.emit_refs.append((rel, match.group(2)))
        for match in GD_LOAD_RE.finditer(code):
            if inside_string(code, match.start()):
                continue
            fn, ref = match.group("fn"), match.group("path")
            if "%" in ref or "{" in ref:
                continue  # format-string template, resolved at runtime
            if ref.startswith("res://"):
                exists = check_reference(scan, rel, ref, "missing-script-load")
                if fn == "preload" and exists and ref.endswith(".gd"):
                    scan.preload_graph.setdefault(rel, set()).add(
                        ref[len("res://"):])
            elif ref.startswith("uid://"):
                check_uid_reference(scan, rel, ref)
                if fn == "preload":
                    for target in scan.uid_to_paths.get(ref, set()):
                        if target.endswith(".gd"):
                            scan.preload_graph.setdefault(rel, set()).add(target)
            elif fn == "preload" and "://" not in ref:
                # preload() paths may be relative to the script.
                target_rel = resolve_relative(rel, ref)
                if target_rel is None:
                    scan.add("error", "missing-script-load", rel, ref,
                             "relative preload path escapes the project root")
                elif check_reference(scan, rel, "res://" + target_rel,
                                     "missing-script-load"):
                    if target_rel.endswith(".gd"):
                        scan.preload_graph.setdefault(rel, set()).add(target_rel)


def check_conflict_markers(scan: Scan, rel: str, text: str) -> None:
    if CONFLICT_MARKER_RE.search(text):
        scan.add("error", "merge-conflict-marker", rel, "",
                 "leftover git merge-conflict markers; the file will "
                 "not parse")


def check_files(scan: Scan) -> dict[str, int]:
    stats = {"scenes": 0, "scripts": 0, "resources": 0, "imports": 0,
             "uids": len(scan.uid_to_paths), "csharp_scripts": 0,
             "shaders": 0}
    for path in scan.files():
        rel = path.relative_to(scan.root).as_posix()
        suffix = path.suffix.lower()
        if suffix in (".tscn", ".tres"):
            stats["scenes" if suffix == ".tscn" else "resources"] += 1
            text = read_text_safe(scan, path, rel)
            check_conflict_markers(scan, rel, text)
            check_scene_file(scan, rel, text)
        elif suffix == ".gd":
            stats["scripts"] += 1
            text = read_text_safe(scan, path, rel)
            check_conflict_markers(scan, rel, text)
            check_script_file(scan, rel, text)
        elif suffix == ".cs":
            stats["csharp_scripts"] += 1
            text = read_text_safe(scan, path, rel)
            check_conflict_markers(scan, rel, text)
            check_csharp_file(scan, rel, text)
        elif suffix in (".gdshader", ".gdshaderinc"):
            stats["shaders"] += 1
            text = read_text_safe(scan, path, rel)
            check_conflict_markers(scan, rel, text)
            check_shader_file(scan, rel, text)
        elif suffix == ".uid":
            if not (scan.root / rel[: -len(".uid")]).exists():
                scan.add("warning", "orphan-uid", rel, rel[: -len(".uid")],
                         ".uid sidecar whose script/resource file is gone")
        elif suffix == ".import":
            stats["imports"] += 1
            text = read_text_safe(scan, path, rel)
            match = IMPORT_SOURCE_RE.search(text)
            if match:
                check_reference(scan, rel, match.group("path"),
                                "orphan-import", severity="warning")
    return stats


def check_csharp_file(scan: Scan, rel: str, text: str) -> None:
    for line in text.splitlines():
        # Strip // comments without eating the // in res:// literals:
        # a comment starts at the first // that is outside a string.
        quote = ""
        cut = len(line)
        i = 0
        while i < len(line) - 1:
            ch = line[i]
            if quote:
                if ch == quote and line[i - 1] != "\\":
                    quote = ""
            elif ch == '"':
                quote = ch
            elif ch == "/" and line[i + 1] == "/":
                cut = i
                break
            i += 1
        code = line[:cut]
        for match in CS_LOAD_RE.finditer(code):
            if inside_string(code, match.start()):
                continue
            ref = match.group(1)
            if "%" in ref or "{" in ref:
                continue
            if ref.startswith("res://"):
                check_reference(scan, rel, ref, "missing-script-load")
            elif ref.startswith("uid://"):
                check_uid_reference(scan, rel, ref)


def check_shader_file(scan: Scan, rel: str, text: str) -> None:
    for ref in SHADER_INCLUDE_RE.findall(text):
        if ref.startswith("res://"):
            target_rel = ref[len("res://"):]
            exists = check_reference(scan, rel, ref, "missing-shader-include")
        elif "://" not in ref:
            target_rel = resolve_relative(rel, ref)
            if target_rel is None:
                scan.add("error", "missing-shader-include", rel, ref,
                         "relative #include path escapes the project root")
                continue
            exists = check_reference(scan, rel, "res://" + target_rel,
                                     "missing-shader-include")
        else:
            continue
        if not exists:
            continue
        if not target_rel.lower().endswith(".gdshaderinc"):
            scan.add("error", "shader-include-not-inc", rel, ref,
                     "only .gdshaderinc files can be #included; including "
                     "a .gdshader is a shader compile error")
        else:
            scan.shader_graph.setdefault(rel, set()).add(target_rel)


def check_plugin_configs(scan: Scan) -> None:
    """addons/*/plugin.cfg script paths, checked even when addons are
    not scanned: an enabled plugin with a missing script breaks the
    editor, and a broken plugin.cfg is broken whoever wrote it."""
    addons = scan.root / "addons"
    if not addons.is_dir():
        return
    for cfg_path in sorted(addons.glob("*/plugin.cfg")):
        rel = cfg_path.relative_to(scan.root).as_posix()
        if any(rel.startswith(prefix) for prefix in scan.gdignored):
            continue
        cfg = parse_project_godot(read_text_safe(scan, cfg_path, rel))
        script = unquote(cfg.get("plugin", {}).get("script", ""))
        if not script:
            scan.add("warning", "plugin-missing-script-key", rel, "",
                     "plugin.cfg has no [plugin] script entry")
        elif (cfg_path.parent / script).exists():
            scan.edges.setdefault(rel, set()).add(
                (cfg_path.parent.relative_to(scan.root) / script).as_posix())
        else:
            scan.add("error", "missing-plugin-script", rel, script,
                     "plugin.cfg script does not exist relative to the "
                     "plugin folder; the editor cannot load this plugin")


def check_export_presets(scan: Scan) -> None:
    presets_path = scan.root / "export_presets.cfg"
    if not presets_path.is_file():
        return
    cfg = parse_project_godot(read_text_safe(
        scan, presets_path, "export_presets.cfg"))
    preset_sections = {k: v for k, v in cfg.items()
                       if re.fullmatch(r"preset\.\d+", k)}
    names: dict[str, list[str]] = {}
    all_files = [p.relative_to(scan.root).as_posix()
                 for p in scan.files(include_addons=True, gdignored=())]
    for section, values in sorted(preset_sections.items()):
        name = unquote(values.get("name", ""))
        options = cfg.get(section + ".options", {})
        for tag in unquote(options.get("custom_features", "")).split(","):
            if tag.strip():
                scan.custom_feature_tags.add(tag.strip())
        if name:
            names.setdefault(name, []).append(section)
        if f"{section}.options" not in cfg:
            scan.add("warning", "export-preset-missing-options",
                     "export_presets.cfg", section,
                     "export preset has no .options section; Godot may "
                     "reset or drop this preset")
        include = unquote(values.get("include_filter", ""))
        for pattern in [p.strip() for p in include.split(",") if p.strip()]:
            rel_pattern = pattern[len("res://"):] if pattern.startswith(
                "res://") else pattern
            matched = [f for f in all_files
                       if fnmatch.fnmatchcase(f, rel_pattern)
                       or fnmatch.fnmatchcase(f, rel_pattern.lstrip("/"))]
            scan.edges.setdefault("export_presets.cfg", set()).update(matched)
            if not matched:
                scan.add("warning", "export-include-no-match",
                         "export_presets.cfg", pattern,
                         "include_filter pattern matches no file in the "
                         "project; the files it meant to ship are missing "
                         "from exports")
    for name, sections in sorted(names.items()):
        if len(sections) > 1:
            scan.add("warning", "duplicate-export-preset",
                     "export_presets.cfg", name,
                     "export preset name used by multiple presets: "
                     + ", ".join(sections))


SECRET_KEY_RE = re.compile(r"(password|secret|encryption_key)", re.I)


def check_secrets(scan: Scan) -> None:
    """Non-empty passwords/keys committed in config files. The value
    itself is never printed."""
    for filename in ("export_presets.cfg", "project.godot"):
        path = scan.root / filename
        if not path.is_file():
            continue
        cfg = parse_project_godot(read_text_safe(scan, path, filename))
        for section, values in cfg.items():
            for key, raw in values.items():
                if not SECRET_KEY_RE.search(key):
                    continue
                value = unquote(raw).strip()
                if value:
                    scan.add(
                        "error", "secret-in-config", filename,
                        f"{section}/{key}",
                        "a non-empty password/key is stored in this "
                        "file; anyone with the repo can read it. Move "
                        "it to an environment variable or local-only "
                        "config and rotate it if it was shared")


def check_translation_keys(scan: Scan) -> None:
    """tr("KEY") literals absent from translation CSVs. Only runs when
    the project has CSV translation sources (first column = key)."""
    keys: set[str] = set()
    csv_files = 0
    for path in scan.files():
        if path.suffix.lower() != ".csv":
            continue
        try:
            with path.open(newline="", encoding="utf-8",
                           errors="replace") as fh:
                rows = list(csv.reader(fh))
        except OSError:
            continue
        # A translation CSV: header row whose columns after the first
        # are locale codes (en, ko, zh-Hans, ...). The first header
        # cell is ignored by Godot whatever it says.
        if not rows or len(rows[0]) < 2 or not any(
                LOCALE_HEADER_RE.fullmatch(cell.strip())
                for cell in rows[0][1:] if cell.strip()):
            continue
        csv_files += 1
        rel = path.relative_to(scan.root).as_posix()
        for row in rows[1:]:
            if row and row[0].strip():
                key = row[0].strip()
                if key in keys:
                    scan.add("warning", "duplicate-translation-key", rel,
                             key,
                             "translation key is defined more than once; "
                             "Godot requires unique keys")
                keys.add(key)
    if not csv_files:
        return
    reported: set[tuple[str, str]] = set()
    for rel, key in scan.tr_refs:
        if key in keys or (rel, key) in reported or "%" in key:
            continue
        reported.add((rel, key))
        scan.add("warning", "undefined-translation-key", rel, key,
                 "tr() key is not in any translation CSV; players will "
                 "see the raw key instead of translated text")


def check_filenames(scan: Scan) -> None:
    """Repo-level filename hazards, addons included: they break checkout
    on Windows/macOS regardless of whose code it is."""
    for dirpath, dirnames, filenames in os.walk(scan.root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        rel_dir = Path(dirpath).relative_to(scan.root)
        entries = sorted(dirnames) + sorted(filenames)
        by_lower: dict[str, list[str]] = {}
        for name in entries:
            by_lower.setdefault(name.lower(), []).append(name)
            rel = (rel_dir / name).as_posix()
            stem = name.split(".")[0].lower()
            problems = []
            if stem in WINDOWS_RESERVED:
                problems.append(f"'{name.split('.')[0]}' is a reserved "
                                "Windows device name")
            if name != name.rstrip(". "):
                problems.append("name ends with a dot or space")
            illegal = sorted(set(name) & WINDOWS_ILLEGAL)
            if illegal:
                problems.append("name contains Windows-illegal "
                                f"character(s): {' '.join(illegal)}")
            if problems:
                scan.add("error", "windows-unsafe-name", rel, name,
                         "; ".join(problems)
                         + "; breaks checkout on Windows")
        for names in by_lower.values():
            if len(names) > 1:
                first = (rel_dir / names[0]).as_posix()
                scan.add("error", "case-collision", first,
                         ", ".join(names),
                         "names in the same folder differ only by letter "
                         "case; they collide on Windows/macOS filesystems")


def check_gitignore(scan: Scan) -> None:
    if not (scan.root / ".git").exists():
        return
    gitignore = scan.root / ".gitignore"
    covered = False
    if gitignore.is_file():
        for line in read_text_safe(
                scan, gitignore, ".gitignore").splitlines():
            pattern = line.strip().lstrip("/").removeprefix("**/")
            if pattern in (".godot", ".godot/", ".godot/*"):
                covered = True
    if not covered:
        scan.add("warning", "gitignore-missing-godot", ".gitignore", ".godot/",
                 ".gitignore does not cover .godot/; the generated UID/"
                 "import cache (and export credentials) will churn in git")
    if gitignore.is_file():
        for line in read_text_safe(
                scan, gitignore, ".gitignore").splitlines():
            pattern = line.strip()
            if pattern in ("*.uid", "**/*.uid", "*.import", "**/*.import"):
                scan.add("warning", "gitignore-ignores-sidecar",
                         ".gitignore", pattern,
                         f".gitignore pattern {pattern} hides sidecar "
                         "files Godot expects in version control; fresh "
                         "clones will regenerate different UIDs/settings")


def declared_signals(scan: Scan, rel: str) -> tuple[set[str], bool]:
    return _chain_values(scan, rel, scan.script_signals)


def declared_methods(scan: Scan, rel: str) -> tuple[set[str], bool]:
    return _chain_values(scan, rel, scan.script_funcs)


def _chain_values(scan: Scan, rel: str,
                  table: dict[str, set[str]]) -> tuple[set[str], bool]:
    """Values declared by a script and its GDScript base scripts.
    Second value is False when the chain leaves scanned code (addon
    base class), in which case the caller must not judge."""
    declared: set[str] = set()
    seen: set[str] = set()
    current: str | None = rel
    while current and current not in seen:
        seen.add(current)
        declared.update(table.get(current, set()))
        extends = scan.script_extends.get(current, "")
        if not extends:
            return declared, True
        if extends.startswith("res://"):
            current = extends[len("res://"):]
        elif extends in scan.class_names:
            current = scan.class_names[extends][0]
        elif extends in scan.addon_class_names:
            return declared, False
        else:
            return declared, True  # native base class
    return declared, True


def check_orphans(scan: Scan) -> None:
    """Opt-in: files unreachable from project roots through references."""
    roots = {"project.godot", "export_presets.cfg"}
    roots.update(scan.edges.get("project.godot", set()))
    roots.update(scan.edges.get("export_presets.cfg", set()))
    for source in list(scan.edges):
        if source.endswith("plugin.cfg"):
            roots.add(source)
            roots.update(scan.edges[source])
    reachable: set[str] = set()
    stack = list(roots)
    while stack:
        current = stack.pop()
        if current in reachable:
            continue
        reachable.add(current)
        # Sidecars travel with their owner file.
        reachable.add(current + ".uid")
        reachable.add(current + ".import")
        stack.extend(scan.edges.get(current, set()))
        text = scan.script_texts.get(current)
        if text:
            for word in set(IDENT_RE.findall(text)):
                for target in scan.class_names.get(word, []):
                    if target != current:
                        stack.append(target)
    for path in scan.files():
        rel = path.relative_to(scan.root).as_posix()
        if path.suffix.lower() not in ORPHAN_SUFFIXES:
            continue
        if rel.split("/")[0] in ("tests", "test"):
            continue  # test code is not shipped in the game
        if rel in reachable:
            continue
        scan.add("warning", "orphan-file", rel, "res://" + rel,
                 "file is not reachable from the main scene, autoloads, "
                 "project settings, plugins, export filters or any "
                 "reference chain from them; it may be loaded "
                 "dynamically, or it is dead weight in exports")


def check_duplicates(scan: Scan) -> None:
    """Opt-in: identical file content under different paths."""
    by_hash: dict[tuple[int, str], list[str]] = {}
    for path in scan.files():
        if path.suffix.lower() in (".uid", ".import"):
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if not data:
            continue
        key = (len(data), hashlib.sha256(data).hexdigest())
        by_hash.setdefault(key, []).append(
            path.relative_to(scan.root).as_posix())
    for (_size, _digest), paths in sorted(by_hash.items()):
        if len(paths) < 2:
            continue
        paths.sort()
        for extra in paths[1:]:
            scan.add("warning", "duplicate-content", extra, paths[0],
                     "file content is identical to " + paths[0] +
                     "; duplicated assets bloat exports and drift "
                     "out of sync")


def check_node_paths(scan: Scan) -> None:
    """Opt-in: $Node / get_node() paths vs scenes attaching the script."""
    attachments: dict[str, list[tuple[str, str]]] = {}
    for scene_rel, node_scripts in scan.scene_node_scripts.items():
        for node_path, script_rel in node_scripts.items():
            attachments.setdefault(script_rel, []).append(
                (scene_rel, node_path))
    reported: set[tuple[str, str]] = set()
    for script_rel, ref in scan.node_refs:
        if (script_rel, ref) in reported or ref.startswith("/"):
            continue
        reported.add((script_rel, ref))
        scenes = attachments.get(script_rel, [])
        if not scenes:
            continue
        if any(_node_ref_resolves(scan, scene_rel, node_path, ref)
               for scene_rel, node_path in scenes):
            continue
        scan.add("warning", "undefined-node-path", script_rel, ref,
                 "node path does not exist in any scene attaching "
                 "this script; get_node() will fail at runtime "
                 "(runtime-added children are not visible here)")


def _node_ref_resolves(scan: Scan, scene_rel: str, node_path: str,
                       ref: str) -> bool:
    if ref.startswith("%"):
        return ref[1:] in scan.scene_unique_names.get(scene_rel, set())
    parts = [] if node_path == "." else node_path.split("/")
    for part in ref.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return False
            parts.pop()
        else:
            parts.append(part)
    target = "/".join(parts) if parts else "."
    if target in scan.scene_nodes.get(scene_rel, set()):
        return True
    return any(target == inst or target.startswith(inst + "/")
               for inst in scan.scene_instances.get(scene_rel, set()))


def check_cross_file(scan: Scan) -> None:
    for name, owners in sorted(scan.class_names.items()):
        addon_owners = scan.addon_class_names.get(name, [])
        if len(owners) > 1 or addon_owners:
            scan.add("error", "duplicate-class-name", owners[0], name,
                     "class_name declared by multiple scripts: "
                     + ", ".join(owners + addon_owners))
        if name in scan.autoload_names:
            scan.add("warning", "class-autoload-collision", owners[0], name,
                     "class_name has the same name as an autoload singleton; "
                     "one of them shadows the other")

    defined = scan.input_actions | scan.runtime_actions | BUILTIN_UI_ACTIONS
    reported: set[tuple[str, str]] = set()
    for rel, action in scan.action_refs:
        if (not action or action in defined
                or not ACTION_NAME_RE.fullmatch(action)
                or (rel, action) in reported):
            continue
        reported.add((rel, action))
        scan.add("warning", "undefined-input-action", rel, action,
                 "input action is not defined in project.godot [input], "
                 "is not a Godot built-in, and is never added with "
                 "InputMap.add_action() in scanned scripts (it may be "
                 "registered at runtime by unscanned code); querying an "
                 "undefined action errors at runtime")

    # Referenced importable assets without a .import sidecar.
    for res, source in sorted(scan.referenced.items()):
        rel = res[len("res://"):]
        if (Path(rel).suffix.lower() in IMPORTABLE_SUFFIXES
                and (scan.root / rel).is_file()
                and not (scan.root / (rel + ".import")).exists()):
            scan.add("warning", "missing-import", source, res,
                     "referenced asset has no .import file; its import "
                     "settings and UID will be regenerated on a fresh clone")

    reported_groups: set[tuple[str, str]] = set()
    for rel, group in scan.group_refs:
        if (group in scan.group_defs or "%" in group or "{" in group
                or (rel, group) in reported_groups):
            continue
        reported_groups.add((rel, group))
        scan.add("warning", "undefined-group", rel, group,
                 "group is queried but never defined (no add_to_group, "
                 "scene groups=[...], or [global_group] entry in scanned "
                 "files); the query will always come back empty")

    reported_bus: set[tuple[str, str]] = set()
    for rel, bus in ([] if scan.bus_dynamic else scan.bus_refs):
        if bus in scan.bus_defs or (rel, bus) in reported_bus:
            continue
        reported_bus.add((rel, bus))
        scan.add("warning", "undefined-audio-bus", rel, bus,
                 "audio bus is referenced but not defined in any bus "
                 "layout and never created with "
                 "AudioServer.set_bus_name() in scanned scripts; "
                 "get_bus_index() returns -1 for it")

    for rel, signal_name in scan.emit_refs:
        if signal_name in BUILTIN_SIGNALS:
            continue
        declared, known = declared_signals(scan, rel)
        if known and signal_name not in declared:
            scan.add("warning", "undefined-signal", rel, signal_name,
                     "emit_signal() names a signal this script and its "
                     "base scripts never declared; Godot prints an "
                     "error and nothing is emitted")

    for rel, signal_name, from_path, to_path, method in scan.connections:
        node_scripts = scan.scene_node_scripts.get(rel, {})
        known_nodes = scan.scene_nodes.get(rel, set())
        instances = scan.scene_instances.get(rel, set())
        for endpoint in (from_path, to_path):
            if (endpoint in known_nodes or endpoint.startswith("%")
                    or any(endpoint == inst
                           or endpoint.startswith(inst + "/")
                           for inst in instances)):
                continue
            scan.add("warning", "undefined-connection-node", rel,
                     endpoint,
                     "scene connection endpoint node does not exist "
                     "in this scene; Godot silently drops such "
                     "connections")
            break
        target_script = node_scripts.get(to_path)
        if target_script and method and method not in BUILTIN_METHODS:
            methods, known = declared_methods(scan, target_script)
            if known and method not in methods:
                scan.add("warning", "undefined-connection-method", rel,
                         method,
                         f"scene connection targets node '{to_path}' "
                         f"whose script ({target_script}) and its base "
                         "scripts define no such method; the "
                         "connection will not work")
        source_script = node_scripts.get(from_path)
        if (source_script and signal_name
                and signal_name not in BUILTIN_SIGNALS):
            signals, known = declared_signals(scan, source_script)
            if known and signal_name not in signals:
                scan.add("warning", "undefined-connection-signal", rel,
                         signal_name,
                         f"scene connection listens on node "
                         f"'{from_path}' whose script ({source_script}) "
                         "and its base scripts declare no such signal "
                         "(built-in signals are exempt)")

    for rel, tag in scan.feature_refs:
        if (tag not in BUILTIN_FEATURE_TAGS
                and tag not in scan.custom_feature_tags):
            scan.add("warning", "undefined-feature-tag", rel, tag,
                     "OS.has_feature() tag is not a built-in tag "
                     "and no export preset defines it in "
                     "custom_features; check for a typo")

    if scan.animation_names:
        reported_anim: set[tuple[str, str]] = set()
        for rel, name in scan.animation_refs:
            if (name in scan.animation_names or name == "RESET"
                    or name.rsplit("/", 1)[-1] in scan.animation_names
                    or (rel, name) in reported_anim):
                continue
            reported_anim.add((rel, name))
            scan.add("warning", "undefined-animation", rel, name,
                     "play()/queue() names an animation defined in no "
                     "animation library or sprite frames in scanned "
                     "scenes; imported or runtime-created animations "
                     "are not visible to this check")

    if scan.max_file_size_mb:
        limit = scan.max_file_size_mb * 1024 * 1024
        for dirpath, dirnames, filenames in os.walk(scan.root):
            dirnames[:] = [d for d in dirnames
                           if d not in (".git", ".godot")]
            for filename in filenames:
                path = Path(dirpath) / filename
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                if size > limit:
                    scan.add("warning", "large-file",
                             path.relative_to(scan.root).as_posix(),
                             f"{size / 1024 / 1024:.1f} MB",
                             f"file exceeds the "
                             f"{scan.max_file_size_mb:g} MB limit; large "
                             "files bloat exports and git history")

    reported_connect: set[tuple[str, str]] = set()
    for rel, method in scan.connect_refs:
        if (rel, method) in reported_connect:
            continue
        reported_connect.add((rel, method))
        methods, known = declared_methods(scan, rel)
        if known and method not in methods:
            scan.add("warning", "undefined-connect-method", rel, method,
                     "signal is connected to a callable this script "
                     "and its base scripts do not define; the "
                     "connection fails at runtime")

    if scan.node_paths_check:
        check_node_paths(scan)

    if scan.duplicates:
        check_duplicates(scan)

    if scan.orphans:
        check_orphans(scan)

    for cycle in find_preload_cycles(scan.shader_graph):
        scan.add("error", "shader-include-cycle", cycle[0],
                 " -> ".join(cycle + [cycle[0]]),
                 "shader #include cycle; Godot forbids cyclic includes")

    for cycle in find_preload_cycles(scan.preload_graph):
        scan.add("warning", "preload-cycle", cycle[0],
                 " -> ".join(cycle + [cycle[0]]),
                 "scripts preload each other in a cycle; cyclic preload "
                 "dependencies are unsupported in Godot and can fail to "
                 "parse (break the cycle with load())")


def find_preload_cycles(graph: dict[str, set[str]]) -> list[list[str]]:
    """Iterative DFS (script chains can exceed the recursion limit)."""
    cycles: list[list[str]] = []
    seen: set[tuple[str, ...]] = set()
    state: dict[str, int] = {}  # 1=in stack 2=done; absent=unvisited
    for start in sorted(graph):
        if state.get(start, 0) != 0:
            continue
        stack = [start]
        iterators = [iter(sorted(graph.get(start, set())))]
        state[start] = 1
        while stack:
            advanced = False
            for nxt in iterators[-1]:
                if state.get(nxt, 0) == 0:
                    state[nxt] = 1
                    stack.append(nxt)
                    iterators.append(iter(sorted(graph.get(nxt, set()))))
                    advanced = True
                    break
                if state.get(nxt) == 1:
                    cycle = stack[stack.index(nxt):]
                    pivot = cycle.index(min(cycle))
                    canonical = tuple(cycle[pivot:] + cycle[:pivot])
                    if canonical not in seen:
                        seen.add(canonical)
                        cycles.append(list(canonical))
            if not advanced:
                state[stack.pop()] = 2
                iterators.pop()
    return cycles


def finding_key(f: Finding) -> tuple[str, str, str]:
    return (f.code, f.file, f.reference)


def load_baseline(path: Path) -> dict[tuple[str, str, str], int]:
    """Baseline entries keyed by (code, file, reference) with a count:
    only that many occurrences are suppressed, so a new occurrence of a
    baselined problem still fails the run."""
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data["findings"] if isinstance(data, dict) else data
    counts: dict[tuple[str, str, str], int] = {}
    for e in entries:
        key = (e["code"], e["file"], e.get("reference", ""))
        counts[key] = counts.get(key, 0) + int(e.get("count", 1))
    return counts


def write_baseline(path: Path, findings: list[Finding]) -> None:
    counts: dict[tuple[str, str, str], int] = {}
    for f in findings:
        counts[finding_key(f)] = counts.get(finding_key(f), 0) + 1
    payload = {
        "version": 1,
        "tool": f"godot-project-doctor {__version__}",
        "findings": [
            {"code": code, "file": file, "reference": reference,
             "count": count}
            for (code, file, reference), count in sorted(counts.items())
        ],
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")


def diagnose(root: Path, include_addons: bool = False,
             ignore_codes: tuple[str, ...] = (),
             exclude_patterns: tuple[str, ...] = (),
             baseline: dict[tuple[str, str, str], int] | None = None,
             orphans: bool = False,
             max_file_size_mb: float | None = None,
             duplicates: bool = False,
             node_paths: bool = False,
             ) -> tuple[list[Finding], dict[str, int]]:
    scan = Scan(root=root, include_addons=include_addons,
                gdignored=find_gdignored(root), orphans=orphans,
                max_file_size_mb=max_file_size_mb, duplicates=duplicates, node_paths_check=node_paths)
    build_uid_registry(scan)
    check_project_godot(scan)
    stats = check_files(scan)
    check_filenames(scan)
    check_gitignore(scan)
    check_plugin_configs(scan)
    check_export_presets(scan)
    check_secrets(scan)
    check_translation_keys(scan)
    check_cross_file(scan)
    kept: list[Finding] = []
    suppressed = 0
    remaining = dict(baseline) if baseline else {}
    occurring = {finding_key(f) for f in scan.findings}
    for f in scan.findings:
        key = finding_key(f)
        if (f.code in ignore_codes
                or any(fnmatch.fnmatchcase(f.file, pat)
                       for pat in exclude_patterns)):
            suppressed += 1
        elif remaining.get(key, 0) > 0:
            remaining[key] -= 1
            suppressed += 1
        else:
            kept.append(f)
    if baseline:
        # Baselined problems that no longer occur: report them so the
        # baseline shrinks instead of rotting (PHPStan/ESLint practice).
        for code, file, reference in sorted(set(baseline) - occurring):
            if "stale-baseline-entry" not in ignore_codes:
                kept.append(Finding(
                    "warning", "stale-baseline-entry", file, reference,
                    f"baseline entry [{code}] no longer occurs; remove "
                    "it from the baseline file"))
    kept.sort(key=lambda f: (f.severity != "error", f.file, f.code,
                             f.reference))
    stats["suppressed"] = suppressed
    return kept, stats


def _gh_escape_data(text: str) -> str:
    return (text.replace("%", "%25").replace("\r", "%0D")
            .replace("\n", "%0A"))


def _gh_escape_property(text: str) -> str:
    return (_gh_escape_data(text).replace(":", "%3A").replace(",", "%2C"))


def github_annotation(f: Finding) -> str:
    level = "error" if f.severity == "error" else "warning"
    ref = f" {f.reference}" if f.reference else ""
    return (f"::{level} file={_gh_escape_property(f.file)},"
            f"title={_gh_escape_property(f.code)}::"
            f"{_gh_escape_data(f'[{f.code}]{ref} — {f.message}')}")


def sarif_report(findings: list[Finding]) -> dict:
    """SARIF 2.1.0 for GitHub code scanning and other SARIF consumers."""
    levels: dict[str, str] = {}
    for f in findings:
        if levels.get(f.code) != "error":
            levels[f.code] = f.severity
    rules = [{
        "id": code,
        "name": "".join(part.capitalize() for part in code.split("-")),
        "shortDescription": {"text": code.replace("-", " ")},
        "defaultConfiguration": {"level": levels[code]},
    } for code in sorted(levels)]
    results = []
    for f in findings:
        fingerprint = hashlib.sha256(
            "|".join(finding_key(f)).encode("utf-8")).hexdigest()
        ref = f" {f.reference}" if f.reference else ""
        results.append({
            "ruleId": f.code,
            "level": f.severity,
            "message": {"text": f"[{f.code}]{ref} — {f.message}"},
            "locations": [{
                "physicalLocation": {
                    "artifactLocation": {"uri": f.file},
                    "region": {"startLine": 1},
                },
            }],
            "partialFingerprints": {
                "godotProjectDoctor/v1": fingerprint,
            },
        })
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {"driver": {
                "name": "godot-project-doctor",
                "version": __version__,
                "semanticVersion": __version__,
                "informationUri":
                    "https://github.com/sik8h/godot-project-doctor",
                "rules": rules,
            }},
            "results": results,
        }],
    }


CONFIG_KEYS = {"format", "strict", "include_addons", "ignore", "exclude",
               "baseline", "orphans", "duplicates", "node_paths",
               "max_file_size"}


def load_config(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("config must be a JSON object")
    unknown = set(data) - CONFIG_KEYS
    if unknown:
        raise ValueError("unknown config keys: "
                         + ", ".join(sorted(unknown)))
    return data


def html_report(findings: list[Finding], stats: dict[str, int],
                project: str) -> str:
    """Standalone HTML report; no external assets."""
    errors = sum(1 for f in findings if f.severity == "error")
    warnings = len(findings) - errors
    rows = []
    for f in findings:
        rows.append(
            f'<tr class="{f.severity}"><td>{f.severity}</td>'
            f"<td><code>{html.escape(f.code)}</code></td>"
            f"<td>{html.escape(f.file)}</td>"
            f"<td>{html.escape(f.reference)}</td>"
            f"<td>{html.escape(f.message)}</td></tr>")
    body = ("\n".join(rows) if rows else
            '<tr><td colspan="5">No findings.</td></tr>')
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>godot-project-doctor report</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 2rem; }}
table {{ border-collapse: collapse; width: 100%; }}
th, td {{ border: 1px solid #ccc; padding: 0.4rem 0.6rem;
  text-align: left; vertical-align: top; }}
tr.error td:first-child {{ color: #b00020; font-weight: bold; }}
tr.warning td:first-child {{ color: #9a6a00; font-weight: bold; }}
</style>
</head>
<body>
<h1>godot-project-doctor {__version__}</h1>
<p>Project: {html.escape(project)}</p>
<p>Scanned {stats['scenes']} scenes, {stats['resources']} resources,
{stats['scripts']} scripts, {stats['csharp_scripts']} C# scripts,
{stats['shaders']} shaders, {stats['imports']} imports,
{stats['uids']} UIDs.</p>
<p><strong>{errors} errors, {warnings} warnings, {stats.get('suppressed', 0)} suppressed</strong></p>
<table>
<tr><th>Severity</th><th>Code</th><th>File</th><th>Reference</th>
<th>Message</th></tr>
{body}
</table>
</body>
</html>"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="godot-project-doctor",
        description="Catch broken res:// references, stale UIDs, undefined "
                    "input actions and other cross-file problems in a "
                    "Godot 4 project, without running the engine.")
    parser.add_argument("project", nargs="?", default=".",
                        help="path to the Godot project folder (default: .)")
    parser.add_argument("--json", action="store_true",
                        help="emit findings as JSON (same as --format json)")
    parser.add_argument("--format",
                        choices=("text", "json", "github", "sarif", "html"),
                        default=None,
                        help="output format (default: text; github = "
                             "GitHub Actions annotations)")
    parser.add_argument("--ignore", action="append", default=[],
                        metavar="CODE",
                        help="suppress a finding code; repeatable, "
                             "comma-separated lists accepted")
    parser.add_argument("--exclude", action="append", default=[],
                        metavar="GLOB",
                        help="suppress findings in files matching this "
                             "project-relative glob; repeatable")
    parser.add_argument("--baseline", metavar="FILE",
                        help="suppress findings recorded in this baseline "
                             "JSON file")
    parser.add_argument("--write-baseline", metavar="FILE",
                        help="write current findings to this baseline "
                             "JSON file and exit 0")
    parser.add_argument("--strict", action="store_true",
                        help="treat warnings as failures (exit 1)")
    parser.add_argument("--include-addons", action="store_true",
                        help="also scan res://addons (skipped by default)")
    parser.add_argument("--orphans", action="store_true",
                        help="also warn about files unreachable from "
                             "project roots (opt-in)")
    parser.add_argument("--max-file-size", type=float, metavar="MB",
                        help="warn about files larger than MB (opt-in)")
    parser.add_argument("--duplicates", action="store_true",
                        help="warn about identical file content (opt-in)")
    parser.add_argument("--node-paths", action="store_true",
                        help="warn about $Node/get_node paths missing "
                             "from attaching scenes (opt-in)")
    parser.add_argument("--all", action="store_true",
                        help="enable --orphans, --duplicates and "
                             "--node-paths")
    parser.add_argument("--config", metavar="FILE",
                        help="JSON config file (default: doctor.json "
                             "in the project root if present)")
    parser.add_argument("--quiet", action="store_true",
                        help="print only the summary line (text format)")
    parser.add_argument("--version", action="version",
                        version=f"godot-project-doctor {__version__}")
    args = parser.parse_args(argv)

    root = Path(args.project).resolve()
    if not (root / "project.godot").is_file():
        print(f"error: no project.godot in {root}", file=sys.stderr)
        return 2

    config: dict = {}
    config_path = Path(args.config) if args.config else root / "doctor.json"
    if args.config or config_path.is_file():
        try:
            config = load_config(config_path)
        except (OSError, ValueError) as exc:
            print(f"error: cannot read config {config_path}: {exc}",
                  file=sys.stderr)
            return 2
    if args.all:
        args.orphans = args.duplicates = args.node_paths = True
    # Command-line options win; config fills in the rest.
    args.strict = args.strict or bool(config.get("strict"))
    args.include_addons = (args.include_addons
                           or bool(config.get("include_addons")))
    args.orphans = args.orphans or bool(config.get("orphans"))
    args.duplicates = args.duplicates or bool(config.get("duplicates"))
    args.node_paths = args.node_paths or bool(config.get("node_paths"))
    if args.format is None and config.get("format"):
        if config["format"] not in ("text", "json", "github",
                                        "sarif", "html"):
            print(f"error: bad format in config: {config['format']}",
                  file=sys.stderr)
            return 2
        args.format = config["format"]
    if args.baseline is None and config.get("baseline"):
        baseline_value = str(config["baseline"])
        args.baseline = (baseline_value if Path(baseline_value).is_absolute()
                         else str(root / baseline_value))
    if args.max_file_size is None and config.get("max_file_size"):
        args.max_file_size = float(config["max_file_size"])
    args.ignore = list(config.get("ignore", [])) + args.ignore
    args.exclude = list(config.get("exclude", [])) + args.exclude

    ignore_codes = tuple(
        code.strip() for chunk in args.ignore
        for code in chunk.split(",") if code.strip())
    if args.write_baseline:
        findings, _ = diagnose(root, include_addons=args.include_addons,
                               ignore_codes=ignore_codes,
                               exclude_patterns=tuple(args.exclude),
                               orphans=args.orphans,
                               max_file_size_mb=args.max_file_size,
                               duplicates=args.duplicates,
                               node_paths=args.node_paths)
        write_baseline(Path(args.write_baseline), findings)
        print(f"wrote {len(findings)} findings to baseline "
              f"{args.write_baseline}")
        return 0
    baseline = None
    if args.baseline:
        try:
            baseline = load_baseline(Path(args.baseline))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"error: cannot read baseline {args.baseline}: {exc}",
                  file=sys.stderr)
            return 2
    findings, stats = diagnose(root, include_addons=args.include_addons,
                               ignore_codes=ignore_codes,
                               exclude_patterns=tuple(args.exclude),
                               baseline=baseline, orphans=args.orphans,
                               max_file_size_mb=args.max_file_size,
                               duplicates=args.duplicates,
                               node_paths=args.node_paths)
    errors = sum(1 for f in findings if f.severity == "error")
    warnings = len(findings) - errors
    output_format = args.format or ("json" if args.json else "text")

    if output_format == "json":
        print(json.dumps({
            "project": str(root),
            "version": __version__,
            "stats": stats,
            "errors": errors,
            "warnings": warnings,
            "suppressed": stats.get("suppressed", 0),
            "findings": [asdict(f) for f in findings],
        }, indent=2, ensure_ascii=False))
    elif output_format == "html":
        print(html_report(findings, stats, str(root)))
    elif output_format == "sarif":
        print(json.dumps(sarif_report(findings), indent=2,
                         ensure_ascii=False))
    elif output_format == "github":
        for f in findings:
            print(github_annotation(f))
        print(f"{errors} errors, {warnings} warnings, "
              f"{stats.get('suppressed', 0)} suppressed")
    else:
        if not args.quiet:
            for f in findings:
                ref = f" {f.reference}" if f.reference else ""
                print(f"{f.severity.upper():7} [{f.code}] {f.file}:{ref} "
                      f"— {f.message}")
        print(f"scanned {stats['scenes']} scenes, {stats['resources']} resources, "
              f"{stats['scripts']} scripts, {stats['csharp_scripts']} C# scripts, "
              f"{stats['shaders']} shaders, {stats['imports']} imports, "
              f"{stats['uids']} uids")
        suppressed = stats.get("suppressed", 0)
        suffix = f", {suppressed} suppressed" if suppressed else ""
        print(f"{errors} errors, {warnings} warnings{suffix}")

    if errors or (args.strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
