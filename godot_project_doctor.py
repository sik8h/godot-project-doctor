#!/usr/bin/env python3
"""godot-project-doctor: catch broken res:// references before export.

Godot happily opens a project whose main scene, autoloads, scene
ext_resources, or GDScript preloads point at files that no longer exist;
the breakage usually surfaces at export time or on a teammate's machine.
This tool scans a Godot 4 project (plain text formats only, no engine
required) and reports:

  * missing run/main_scene, config/icon, autoload and editor-plugin paths
    from project.godot
  * missing ext_resource paths in .tscn / .tres files
  * missing preload("res://...") / load("res://...") literals in .gd files
  * duplicate resource UIDs (scene/resource headers and .uid files)
  * case-only path mismatches (works on Windows, breaks on Linux/Steam Deck)
  * .import files whose source file is gone

Exit codes: 0 = clean, 1 = findings, 2 = not a Godot project / usage error.
Standard library only. MIT licensed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

__version__ = "0.1.0"

SKIP_DIRS = {".godot", ".git", "__pycache__"}
RES_RE = re.compile(r'res://[^"\'\s\)\]]+')
EXT_RESOURCE_RE = re.compile(r'\[ext_resource\b[^\]]*\bpath="(?P<path>res://[^"]+)"')
HEADER_UID_RE = re.compile(r'\[(?:gd_scene|gd_resource)\b[^\]]*\buid="(?P<uid>uid://[^"]+)"')
GD_LOAD_RE = re.compile(r'\b(?:preload|load)\s*\(\s*"(?P<path>res://[^"]+)"')
IMPORT_SOURCE_RE = re.compile(r'^source_file="(?P<path>res://[^"]+)"', re.MULTILINE)


@dataclass
class Finding:
    severity: str  # "error" | "warning"
    code: str
    file: str  # project-relative path of the file containing the reference
    reference: str  # the res:// path (or uid) in question
    message: str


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


def check_reference(root: Path, findings: list[Finding], source: str,
                    res: str, code: str, severity: str = "error") -> None:
    res = res.split("::")[0]  # strip sub-resource suffixes if any
    if res_to_path(root, res).exists():
        return
    actual = case_mismatch(root, res)
    if actual is not None:
        findings.append(Finding(
            "warning", "case-mismatch", source, res,
            f"path casing differs from disk (res://{actual}); "
            "breaks on case-sensitive filesystems"))
    else:
        findings.append(Finding(severity, code, source, res,
                                "referenced file does not exist"))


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
            sections[current][key.strip()] = value.strip()
    return sections


def unquote(value: str) -> str:
    return value[1:-1] if len(value) >= 2 and value[0] == value[-1] == '"' else value


def check_project_godot(root: Path, findings: list[Finding]) -> None:
    text = (root / "project.godot").read_text(encoding="utf-8", errors="replace")
    cfg = parse_project_godot(text)
    app = cfg.get("application", {})

    if not app.get("config/name"):
        findings.append(Finding("warning", "missing-name", "project.godot", "",
                                "application config/name is not set"))
    main_scene = unquote(app.get("run/main_scene", ""))
    if not main_scene:
        findings.append(Finding("warning", "missing-main-scene", "project.godot", "",
                                "application run/main_scene is not set"))
    elif main_scene.startswith("res://"):
        check_reference(root, findings, "project.godot", main_scene,
                        "missing-main-scene-file")
    icon = unquote(app.get("config/icon", ""))
    if icon.startswith("res://"):
        check_reference(root, findings, "project.godot", icon,
                        "missing-icon", severity="warning")

    for name, value in cfg.get("autoload", {}).items():
        path = unquote(value).lstrip("*")  # leading * = enabled singleton
        if path.startswith("res://"):
            check_reference(root, findings, "project.godot", path,
                            "missing-autoload")

    enabled = cfg.get("editor_plugins", {}).get("enabled", "")
    for res in RES_RE.findall(enabled):
        check_reference(root, findings, "project.godot", res,
                        "missing-editor-plugin")


def strip_gd_comment(line: str) -> str:
    """Remove a trailing # comment that is outside a string literal."""
    in_string = False
    for i, ch in enumerate(line):
        if ch == '"' and (i == 0 or line[i - 1] != "\\"):
            in_string = not in_string
        elif ch == "#" and not in_string:
            return line[:i]
    return line


def iter_project_files(root: Path, include_addons: bool):
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        if not include_addons and rel_parts and rel_parts[0] == "addons":
            continue
        yield path


def check_files(root: Path, findings: list[Finding],
                include_addons: bool) -> dict[str, int]:
    stats = {"scenes": 0, "scripts": 0, "resources": 0, "imports": 0}
    uid_owners: dict[str, list[str]] = {}

    for path in iter_project_files(root, include_addons):
        rel = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()
        if suffix in (".tscn", ".tres"):
            stats["scenes" if suffix == ".tscn" else "resources"] += 1
            text = path.read_text(encoding="utf-8", errors="replace")
            header = HEADER_UID_RE.search(text)
            if header:
                uid_owners.setdefault(header.group("uid"), []).append(rel)
            for match in EXT_RESOURCE_RE.finditer(text):
                check_reference(root, findings, rel, match.group("path"),
                                "missing-ext-resource")
        elif suffix == ".gd":
            stats["scripts"] += 1
            text = path.read_text(encoding="utf-8", errors="replace")
            for line in text.splitlines():
                for match in GD_LOAD_RE.finditer(strip_gd_comment(line)):
                    ref = match.group("path")
                    if "%" in ref or "{" in ref:
                        continue  # format-string template, resolved at runtime
                    check_reference(root, findings, rel, ref,
                                    "missing-script-load")
        elif suffix == ".uid":
            uid = path.read_text(encoding="utf-8", errors="replace").strip()
            if uid.startswith("uid://"):
                uid_owners.setdefault(uid, []).append(rel)
        elif suffix == ".import":
            stats["imports"] += 1
            text = path.read_text(encoding="utf-8", errors="replace")
            match = IMPORT_SOURCE_RE.search(text)
            if match:
                check_reference(root, findings, rel, match.group("path"),
                                "orphan-import", severity="warning")

    for uid, owners in sorted(uid_owners.items()):
        if len(owners) > 1:
            findings.append(Finding(
                "error", "duplicate-uid", owners[0], uid,
                "same UID declared by: " + ", ".join(owners)))
    return stats


def diagnose(root: Path, include_addons: bool = False) -> tuple[list[Finding], dict[str, int]]:
    findings: list[Finding] = []
    check_project_godot(root, findings)
    stats = check_files(root, findings, include_addons)
    findings.sort(key=lambda f: (f.severity != "error", f.file, f.code, f.reference))
    return findings, stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="godot-project-doctor",
        description="Catch broken res:// references and duplicate UIDs "
                    "in a Godot 4 project, without running the engine.")
    parser.add_argument("project", nargs="?", default=".",
                        help="path to the Godot project folder (default: .)")
    parser.add_argument("--json", action="store_true",
                        help="emit findings as JSON")
    parser.add_argument("--strict", action="store_true",
                        help="treat warnings as failures (exit 1)")
    parser.add_argument("--include-addons", action="store_true",
                        help="also scan res://addons (skipped by default)")
    parser.add_argument("--version", action="version",
                        version=f"godot-project-doctor {__version__}")
    args = parser.parse_args(argv)

    root = Path(args.project).resolve()
    if not (root / "project.godot").is_file():
        print(f"error: no project.godot in {root}", file=sys.stderr)
        return 2

    findings, stats = diagnose(root, include_addons=args.include_addons)
    errors = sum(1 for f in findings if f.severity == "error")
    warnings = len(findings) - errors

    if args.json:
        print(json.dumps({
            "project": str(root),
            "stats": stats,
            "errors": errors,
            "warnings": warnings,
            "findings": [asdict(f) for f in findings],
        }, indent=2, ensure_ascii=False))
    else:
        for f in findings:
            ref = f" {f.reference}" if f.reference else ""
            print(f"{f.severity.upper():7} [{f.code}] {f.file}:{ref} — {f.message}")
        print(f"scanned {stats['scenes']} scenes, {stats['resources']} resources, "
              f"{stats['scripts']} scripts, {stats['imports']} imports")
        print(f"{errors} errors, {warnings} warnings")

    if errors or (args.strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
