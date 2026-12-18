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
| `ext_resource` paths in `.tscn` / `.tres` missing | error |
| `preload("res://…")` / `load("res://…")` literals in `.gd` missing | error |
| Duplicate resource UIDs (scene/resource headers + `.uid` files) | error |
| Case-only path mismatch (`Hero.png` vs `hero.png` — breaks on Linux/Steam Deck) | warning |
| `.import` file whose source file is gone | warning |

`res://addons` is skipped by default (third-party code); pass
`--include-addons` to scan it too. References from `project.godot` into
addons (autoloads, plugins) are always checked.

## Usage

```bash
# No install needed:
python3 godot_project_doctor.py path/to/your-godot-project

# Or install the console script:
pip install .
godot-project-doctor path/to/your-godot-project --strict
```

Options: `--json` (machine-readable findings), `--strict` (warnings fail),
`--include-addons`, `--version`.

Exit codes: `0` clean · `1` findings · `2` no `project.godot` found.

Example output on a broken project:

```
ERROR   [missing-ext-resource] main.tscn: res://art/gone.png — referenced file does not exist
ERROR   [missing-autoload] project.godot: res://autoload/save.gd — referenced file does not exist
WARNING [case-mismatch] main.gd: res://art/hero.png — path casing differs from disk (res://art/Hero.png); breaks on case-sensitive filesystems
scanned 12 scenes, 3 resources, 20 scripts, 40 imports
2 errors, 1 warnings
```

## CI

```yaml
- uses: actions/checkout@v4
- uses: actions/setup-python@v5
- run: python3 godot_project_doctor.py . --strict
```

## Limitations

- Static analysis only: dynamically built paths (`load("res://" + name)`)
  and C# scripts are not checked.
- Binary scenes/resources (`.scn`, `.res`) are not parsed; Godot's text
  formats (`.tscn`, `.tres`) are the default and fully covered.

## Development

```bash
python3 -m unittest discover -s tests   # 16 tests, stdlib only
python3 godot_project_doctor.py example-project
```

## License

MIT — see [LICENSE](LICENSE). 한국어 설명: [README.ko.md](README.ko.md)
