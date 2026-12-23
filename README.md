# godot-project-doctor

[English](README.md) | [한국어](README.ko.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [Español](README.es.md)

Catch broken `res://` references in a Godot 4 project **before** export —
without running the engine. Pure Python 3 standard library, zero
dependencies, CI-friendly exit codes.

Godot opens a project happily even when the main scene, an autoload, a
scene's `ext_resource`, or a GDScript `preload` points at a file that was
renamed or deleted. The breakage tends to surface at export time, on a
teammate's machine, or in a player's hands. This tool scans the plain-text
project files and reports every dangling reference in seconds.

## What it checks

| Check | Severity |
| --- | --- |
| `run/main_scene`, autoload, editor-plugin paths in `project.godot` missing | error |
| `config/icon` missing, `config/name` / `run/main_scene` unset | warning |
| Any other `res://` path in project settings missing (translations, audio bus layout, boot splash, theme, … — Godot silently ignores some) | warning |
| `ext_resource` paths in `.tscn` / `.tres` missing, including relative (`./foo.png`) paths | error |
| `preload("res://…")` / `load("res://…")` literals and relative preloads in `.gd` missing | error |
| Duplicate UIDs (headers + `.uid` + `.import`), `ext_resource` UID that resolves to a *different* file than its path, `uid://` references that resolve to nothing | error |
| Stale `ext_resource` UID disagreeing with the target's declared UID (Godot falls back to the path) | warning |
| UID no file declares (exists only in the local `.godot` cache — breaks on a fresh clone), orphan `.uid` sidecar | warning |
| Duplicate `class_name` globals | error |
| `class_name` with the same name as an autoload singleton | warning |
| Input action literals (`is_action_pressed("jump")`, `get_axis(…)`, …) defined neither in `[input]` nor via `InputMap.add_action()` | warning |
| `preload` cycles between scripts (unsupported cyclic dependencies) | warning |
| Case-only path mismatch (`Hero.png` vs `hero.png` — breaks on Linux/Steam Deck) | warning |
| Filenames in one folder differing only by case; Windows-unsafe names (reserved device names, trailing dot/space, illegal characters) | error |
| `.import` file whose source is gone; referenced asset with no `.import` (settings/UID regenerate on a fresh clone) | warning |
| `.gitignore` not covering `.godot/`, or hiding `.uid`/`.import` sidecars that belong in version control | warning |
| `ExtResource("id")` / `SubResource("id")` with no matching definition, duplicate `ext_resource` ids | error |
| Editor `plugin.cfg` whose script file is missing | error |
| Shader `#include` missing, including a `.gdshader` (only `.gdshaderinc` allowed), include cycles | error |
| C# `GD.Load` / `ResourceLoader.Load` `res://` literals missing | error |
| Group queried (`get_nodes_in_group`, `is_in_group`, …) but never defined | warning |
| `tr()` / `tr_n()` key absent from translation CSVs, duplicate CSV keys | warning |
| Export preset duplicate name, missing options section, `include_filter` pattern matching no file | warning |
| Audio bus referenced but defined in no bus layout and never created with `set_bus_name()` (skipped when buses are created with computed names) | warning |
| `emit_signal("...")` for a signal the script and its base scripts never declared | warning |
| With `--orphans`: files unreachable from the main scene, autoloads, settings, plugins and export filters (`tests/` excluded; pair with `--exclude`/`--baseline` on asset-heavy projects) | warning |
| Scene `[connection]` whose method or signal does not exist on the target/source node's script | warning |
| `play("...")`/`queue("...")` animation defined in no animation library or sprite frames | warning |
| `config_version` other than 5 (not a Godot 4 project) | warning |
| With `--max-file-size MB`: files larger than the limit | warning |
| Leftover git merge-conflict markers in scripts, scenes or `project.godot` | error |
| Duplicate sibling node names within a scene | error |
| `.connect(_on_...)` / `Callable(self, "...")` target defined in no script in the chain | warning |
| With `--duplicates`: files with identical content | warning |
| With `--node-paths`: `$Node` / `get_node("...")` paths missing from every scene attaching the script | warning |
| Writing to `res://` (`FileAccess.open(..., WRITE)`, `ResourceSaver.save(..., "res://…")`) — read-only in exported games; `@tool` scripts exempt | error |
| Non-empty password/key stored in `export_presets.cfg` / `project.godot` (value never printed) | error |
| `OS.has_feature("...")` tag that is neither built-in nor defined in any preset's `custom_features` | warning |
| Two nodes in one scene sharing the same unique name (`%Name` ambiguity) | error |
| `.gdextension` library/dependency path missing | error |
| Same physical key bound to multiple input actions | warning |
| Project name still the Godot default (`New Game Project`) | warning |

`res://addons` is skipped by default (third-party code); pass
`--include-addons` to scan it too. References from `project.godot` into
addons (autoloads, plugins) are always checked, UIDs declared in addons
always resolve, and filename hazards are checked everywhere because they
break checkout regardless of whose code it is. Folders containing a
`.gdignore` file are not scanned, matching Godot.

These are deliberately the checks the editor does *not* give you: Godot
warns when you open a broken scene, but not in CI without the engine, not
for settings paths it silently ignores, not for stale UIDs, undefined
input actions, or filenames that only break on another OS.

## Usage

```bash
# No install needed:
python3 godot_project_doctor.py path/to/your-godot-project

# Or install the console script:
pip install .
godot-project-doctor path/to/your-godot-project --strict
```

Options: `--format text|json|github|sarif|html|markdown|gitlab` (`--json` is a shortcut;
`github` emits GitHub Actions annotations, `sarif` emits SARIF 2.1.0 for
code-scanning upload, `markdown` a table for job summaries, `gitlab` a
GitLab Code Quality report), `--strict` (warnings fail), `--include-addons`,
`--ignore CODE` (repeatable), `--exclude GLOB` (repeatable),
`--baseline FILE` / `--write-baseline FILE` (record known findings so
only new ones fail; stale baseline entries are reported; an existing file
that is not a baseline is only replaced with `--force`), `--orphans`
(opt-in unreachable-file report), `--max-file-size MB`,
`--duplicates`, `--node-paths`, `--all` (the three opt-ins),
`--config FILE` (JSON; `doctor.json` in the project root is picked up
automatically, command line wins), `--quiet`, `--version`.

Findings carry a 1-based line number where the check knows it (text `file:line`, GitHub annotation `line=`, SARIF `startLine`, JSON `line`, HTML `File:line`); file-level findings (orphans, filename hazards, cycles...) have none. Baseline keys stay (code, file, reference), so baselines written before line numbers existed keep matching, and moving code within a file does not resurrect baselined findings. Duplicate findings point at the second/later, redundant occurrence (every owner is named in the message). In SARIF output a finding without a line omits `region` instead of inventing line 1, and findings that share a (code, file, reference) key get distinct `partialFingerprints` via a `:N` occurrence suffix.

Exit codes: `0` clean · `1` findings · `2` no `project.godot` found or usage error.

Example output on a broken project:

```
ERROR   [missing-ext-resource] main.tscn:3: res://art/gone.png — referenced file does not exist
ERROR   [missing-autoload] project.godot:14: res://autoload/save.gd — referenced file does not exist
WARNING [case-mismatch] main.gd:27: res://art/hero.png — path casing differs from disk (res://art/Hero.png); breaks on case-sensitive filesystems
scanned 12 scenes, 3 resources, 20 scripts, 2 C# scripts, 3 shaders, 40 imports, 55 uids
2 errors, 1 warnings
```

## CI

```yaml
- uses: actions/checkout@v4
- uses: sik8h/godot-project-doctor@v1
  with:
    project: .
    args: --strict --format github
```

Or run the script directly:

```yaml
- uses: actions/checkout@v4
- uses: actions/setup-python@v5
- run: python3 godot_project_doctor.py . --strict --format github
```

As a [pre-commit](https://pre-commit.com) hook:

```yaml
- repo: https://github.com/sik8h/godot-project-doctor
  rev: v1.5.0
  hooks:
    - id: godot-project-doctor
      args: [--strict]
```

Adopting it on a project with existing findings? Record them once with
`--write-baseline baseline.json`, commit that file, and run CI with
`--baseline baseline.json --strict` so only new findings fail.

## Limitations

- Static analysis only: dynamically built paths (`load("res://" + name)`)
  are not checked. C# is checked for `res://`/`uid://` load literals only.
- Binary scenes/resources (`.scn`, `.res`) are not parsed; Godot's text
  formats (`.tscn`, `.tres`) are the default and fully covered.
- Godot's 63 built-in `ui_*` input actions are exempt; an unknown
  `ui_*` name is warned about as a likely typo. Actions added by addons
  or C# code are not seen (scan addons with `--include-addons`).
- `class_name` reference cycles and calls inside triple-quoted strings
  are not analysed.

## Development

```bash
python3 -m unittest discover -s tests   # 128 tests, stdlib only
python3 godot_project_doctor.py example-project
```

## License

MIT — see [LICENSE](LICENSE). 한국어 설명: [README.ko.md](README.ko.md)
