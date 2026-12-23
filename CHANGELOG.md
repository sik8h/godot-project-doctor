# Changelog

## Unreleased

- Windows and macOS: a `res://` path written with the wrong letter casing
  is now reported as `case-mismatch`. It passed silently there before
- Security: the GitHub Action passes its inputs through environment
  variables instead of pasting them into the shell script, so a crafted
  `project` or `args` value can no longer run commands. `args` still
  honours shell quoting, but variables, globs and command
  substitutions in it are no longer expanded
- `--write-baseline` refuses to replace an existing file that is not an
  earlier baseline of this tool (exit 2, file untouched); pass the new
  `--force` flag to replace it anyway. Regenerating a baseline works as
  before
- Malformed scenes, scripts, shaders and project settings (unclosed
  tags, huge single-line values) no longer make the scan take minutes
  to hours; a few checks now run in linear time
- `format` in the config file accepts `markdown` and `gitlab`, like the
  command line, and all READMEs document the two formats
- Output is always UTF-8, so redirecting it on Windows no longer
  crashes on characters outside the system code page
- The Action uses `actions/setup-python@v7` (needs runner 2.327.1 or
  newer on self-hosted runners)
- Tests run in CI on Linux and Windows, Python 3.9 and 3.13

## 1.6.0 — 2026-12-21

- Line numbers end to end: findings now carry a 1-based `line` where
  the check knows it (script/scene/config/shader/C# scan sites and
  cross-file reference checks), shown as text `file:line`, GitHub
  annotation `line=`, real SARIF `startLine` (was fixed at 1), JSON
  `line` (null when unknown) and HTML `File:line`. File-level
  findings (orphans, filename hazards, cycles, missing settings...)
  have no line, and SARIF omits the optional `region` for them
  instead of inventing line 1. Config-file lines come from the
  actual section/key definition, so comments or earlier
  sections/presets repeating the same value no longer steal the
  line number. Duplicate findings uniformly point at the
  second/later, redundant occurrence (`duplicate-uid` and
  `duplicate-class-name` now attribute to the second owner file;
  refresh baselines holding those two codes; export presets are
  ordered by header line, so `preset.10` no longer sorts before
  `preset.2`). SARIF
  `partialFingerprints` distinguish findings that share a
  (code, file, reference) key with a `:N` occurrence suffix, so
  consumers no longer collapse them into one alert. Baseline keys
  are otherwise unchanged, so existing baselines keep matching and
  moving code within a file does not resurrect baselined findings
  (114 tests)
- New checks: `duplicate-input-binding`, `placeholder-project-name`
  (both warning; 101 tests)
- Overlong reference paths no longer crash (found by fuzz audit, 1,000 cases)
- New check: `unused-autoload` (warning)
- New output formats: `--format markdown`, `--format gitlab` (GitLab Code Quality)
- 116 tests

## 1.5.0 — 2026-12-19 (local; not yet uploaded)

- New checks: `duplicate-unique-name`, `missing-gdextension-library` (both error; 98 tests)

## 1.4.0 — 2026-12-19 (local; not yet uploaded)

- Unreadable files now produce an `unreadable-file` warning instead
  of crashing (found by a robustness audit; 93 tests)
- New checks: `res-write` (error), `secret-in-config` (error, value
  never printed), `undefined-feature-tag` (warning)
- Faster on large projects: one directory walk per scan instead of
  repeated traversals (validation project CPU time roughly halved,
  about 9s to 5s)

## 1.3.0 — 2026-12-19 (local; not yet uploaded)

- `--format html`: standalone HTML report with no external assets

92 tests (was 90).

## 1.2.0 — 2026-12-19 (local; not yet uploaded)

- `.pre-commit-hooks.yaml`: use the doctor as a pre-commit hook

## 1.1.0 — 2026-12-19 (local; not yet uploaded)

- `action.yml`: use the doctor as a GitHub Action directly,
  `uses: sik8h/godot-project-doctor@v1` with `project` and `args`
  inputs

## 1.0.0 — 2026-12-18 (local; not yet uploaded)

First stable release. The check set, CLI options, exit codes and
JSON/SARIF output shapes are now considered stable; new checks may be
added in minor versions, but existing codes and severities will not
change without a major bump.

Since the public 0.1.0 this adds, in short: UID integrity, undefined
input actions/groups/signals/animations/audio buses, duplicate
`class_name`, preload and shader-include cycles, scene-internal ID
and connection checks, translation keys, export presets, plugin
configs, filename hazards, `.gitignore` hygiene, merge-conflict
markers, GitHub/SARIF output, baselines, ignore/exclude, config file,
and opt-in orphan/duplicate/node-path/large-file reports. Every
version was validated against a real, large Godot project (548
scripts) with zero false positives in the default run, and reviewed
independently before release.

90 tests, standard library only, README in five languages.

## 0.9.0 — 2026-12-18 (local; not yet uploaded)

- Config file: `doctor.json` in the project root is picked up
  automatically (or `--config FILE`); keys `format`, `strict`,
  `include_addons`, `ignore`, `exclude`, `baseline`, `orphans`,
  `duplicates`, `node_paths`, `max_file_size`. Command-line options
  win; unknown keys are a usage error
- `--all` enables the opt-in checks (`--orphans`, `--duplicates`,
  `--node-paths`)
- `--quiet` prints only the summary in text format

90 tests (was 86).

## 0.8.0 — 2026-12-18 (local; not yet uploaded)

- `--node-paths` (opt-in): `$Node`, `$%UniqueName` and self
  `get_node("...")` paths checked against every scene attaching the
  script; `get_node_or_null()` and other objects' `get_node()` are
  not judged (measured false positives on the validation project)
- Project file list is cached per scan instead of re-walking the
  tree for each check

86 tests (was 84). Validation project with `--node-paths`: still
0 errors, 9 warnings.

## 0.7.0 — 2026-12-18 (local; not yet uploaded)

- `merge-conflict-marker` error: leftover `<<<<<<<` / `=======` /
  `>>>>>>>` lines in scripts, scenes, resources, shaders or
  `project.godot`
- `duplicate-node-name` error: two sibling nodes with the same
  name/path in one scene
- `undefined-connect-method` warning: `.connect(_on_...)` and
  `Callable(self, "...")` targets checked against the script and its
  base scripts (64 such references on the validation project, no
  false positives)
- `--duplicates` (opt-in): files with identical content

84 tests (was 80). Default run on the validation project unchanged:
0 errors, 9 warnings.

## 0.6.0 — 2026-12-18 (local; not yet uploaded)

- `undefined-connection-method` / `undefined-connection-signal` /
  `undefined-connection-node` warnings: scene `[connection]` entries
  checked against the target/source node's script and its GDScript
  base scripts; built-in methods and signals are exempt, addon bases
  and instanced-scene children are not judged
- `undefined-animation` warning: `play()`/`queue()` names defined in
  no animation library or sprite frames in scanned scenes; skipped
  when the project has no animation libraries at all
- `unsupported-config-version` warning when `config_version` is not 5
- `--max-file-size MB` (opt-in): warn about oversized files

80 tests (was 74). Default run on the validation project unchanged:
0 errors, 9 warnings.

## 0.5.0 — 2026-12-18 (local; not yet uploaded)

- `undefined-audio-bus` warning: bus referenced via `get_bus_index()`
  or a scene `bus = &"..."` property but defined in no bus layout and
  never created with `set_bus_name()`. Skipped entirely when buses are
  created with computed names, and existence checks
  (`get_bus_index("X") >= 0`) are not flagged — both patterns measured
  on the real validation project, which otherwise produced a false
  positive
- `undefined-signal` warning: `emit_signal("...")` for a signal the
  script and its GDScript base scripts never declared; not judged when
  the base class lives in addons
- `--orphans` (opt-in): files unreachable from the main scene,
  autoloads, project settings, plugins and export filters, following
  references, generic `res://` literals and `class_name` usage;
  `tests/` is excluded. On the asset-heavy validation project this
  reports 470 files (mostly unused asset packs and backup folders),
  which is why it is opt-in and pairs with `--exclude`/`--baseline`

74 tests (was 67). Default run on the validation project unchanged:
0 errors, 9 warnings.

## 0.4.0 — 2026-12-18 (local; not yet uploaded)

CI adoption features, so existing projects can turn the doctor on
without fixing everything first:

- `--format github`: GitHub Actions workflow-command annotations
- `--format sarif`: SARIF 2.1.0 with rules, levels and stable
  partial fingerprints, for code-scanning upload
- `--ignore CODE` (repeatable, comma lists) and `--exclude GLOB`
  (repeatable) suppression; suppressed count is reported
- `--write-baseline FILE` / `--baseline FILE`: record known findings
  (code + file + reference + count) and fail only on new ones.
  Baselined problems that no longer occur are reported as
  `stale-baseline-entry` so the baseline shrinks over time

67 tests (was 58). On the real validation project, writing a baseline
of its 9 warnings makes `--strict` pass with 9 suppressed.

## 0.3.0 — 2026-12-18 (local; not yet uploaded)

More references Godot only resolves at load/run time:

- `ExtResource("id")` / `SubResource("id")` references with no matching
  definition, and duplicate `ext_resource` ids in one file
- Editor `plugin.cfg` files whose script is missing (checked even when
  addons are otherwise skipped)
- Shader `#include` paths: missing targets, including a `.gdshader`
  (only `.gdshaderinc` may be included), and include cycles
- C# `GD.Load` / `ResourceLoader.Load` / `LoadThreadedRequest`
  `res://` and `uid://` literals
- Group names queried but never defined (`add_to_group`, scene
  `groups=[...]`, `[global_group]`)
- `tr()` / `tr_n()` keys absent from translation CSVs (locale-header
  CSVs only), and duplicate CSV keys
- `export_presets.cfg`: duplicate preset names, presets with no
  options section, `include_filter` patterns matching no file
- Stats gain `csharp_scripts` and `shaders`

58 tests (was 44). Real-project validation unchanged: 0 errors,
9 warnings, no new false positives.

## 0.2.0 — 2026-12-18 (local; superseded by 0.3.0 before upload)

Checks the Godot editor does not surface until a scene is opened, the
game runs, or the repo is cloned on another OS:

- Any `res://` path in project settings (translations, audio bus
  layout, boot splash, theme, …), not just main scene/autoloads/plugins
- Relative `ext_resource` and `preload` paths
- `ext_resource` UID resolving to a different file than its path
  (error) or stale against the target's declared UID (warning), UIDs no
  file declares (fresh-clone breakage), unresolvable `uid://`
  references, duplicate UIDs from `.import` files, orphan `.uid`
  sidecars
- Duplicate `class_name` globals and `class_name`/autoload collisions
- Input action literals defined neither in `[input]` nor via
  `InputMap.add_action()` (the 63 built-in `ui_*` actions exempt;
  unknown `ui_*` names warned as likely typos)
- `preload` cycles between scripts (warning: unsupported cyclic
  dependencies)
- Filenames differing only by case in one folder, and Windows-unsafe
  filenames (reserved names, trailing dot/space, illegal characters)
- Referenced importable assets with no `.import` file
- `.gitignore` not covering `.godot/`, or hiding `.uid`/`.import`
  sidecars that belong in version control
- `.gdignore` folders are not scanned, matching Godot; addon
  `class_name`s join the collision check
- Single-quoted GDScript strings are checked; calls inside string
  literals and concatenated paths are not mistaken for literals
- JSON output gains `version` and a `uids` stat

44 tests (was 16). Validated read-only on a real project (547 scripts,
1,191 UIDs): 0 errors, 9 warnings, all true positives (8 orphan `.uid`
sidecars, 1 orphan `.import`).

## 0.1.0 — 2026-12-18

First release: missing main scene/autoload/plugin/icon paths,
`ext_resource` and `preload`/`load` literals, duplicate UIDs,
case-only path mismatches, orphan `.import` files. 16 tests.
