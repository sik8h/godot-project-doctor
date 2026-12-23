"""Tests for godot-project-doctor. Run: python3 -m unittest discover -s tests"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import godot_project_doctor as doctor


def make_project(root: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


BASE = {
    "project.godot": (
        "config_version=5\n\n[application]\n\n"
        'config/name="Demo"\nrun/main_scene="res://main.tscn"\n'
    ),
    "main.tscn": '[gd_scene format=3 uid="uid://main0001"]\n\n[node name="Main" type="Node"]\n',
}


class DoctorTest(unittest.TestCase):
    def run_doctor(self, files, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), files)
            findings, stats = doctor.diagnose(root, **kwargs)
            return findings, stats

    def codes(self, findings):
        return [f.code for f in findings]

    def test_clean_project_has_no_findings(self):
        findings, stats = self.run_doctor(BASE)
        self.assertEqual(findings, [])
        self.assertEqual(stats["scenes"], 1)

    def test_missing_main_scene_file(self):
        files = {**BASE, "main.tscn": None}
        files = {k: v for k, v in files.items() if v is not None}
        findings, _ = self.run_doctor(files)
        self.assertIn("missing-main-scene-file", self.codes(findings))

    def test_missing_autoload_and_plugin(self):
        files = {**BASE, "project.godot": BASE["project.godot"] + (
            '\n[autoload]\n\nSave="*res://autoload/save.gd"\n'
            '\n[editor_plugins]\n\nenabled=PackedStringArray("res://addons/x/plugin.cfg")\n'
        )}
        findings, _ = self.run_doctor(files)
        self.assertIn("missing-autoload", self.codes(findings))
        self.assertIn("missing-editor-plugin", self.codes(findings))

    def test_missing_ext_resource(self):
        files = {**BASE, "main.tscn": (
            '[gd_scene load_steps=2 format=3 uid="uid://main0001"]\n'
            '[ext_resource type="Texture2D" path="res://art/gone.png" id="1"]\n'
        )}
        findings, _ = self.run_doctor(files)
        self.assertIn("missing-ext-resource", self.codes(findings))

    def test_existing_ext_resource_is_clean(self):
        files = {**BASE,
                 "art/hero.png": "fake",
                 "art/hero.png.import": '[remap]\n\nuid="uid://hero0001"\n'
                                        'source_file="res://art/hero.png"\n',
                 "main.tscn": (
                     '[gd_scene load_steps=2 format=3 uid="uid://main0001"]\n'
                     '[ext_resource type="Texture2D" uid="uid://hero0001" '
                     'path="res://art/hero.png" id="1"]\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_missing_preload_and_load(self):
        files = {**BASE, "main.gd": (
            'extends Node\n'
            'const A = preload("res://scenes/gone.tscn")\n'
            'func _ready():\n\tvar b = load("res://also_gone.tres")\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(self.codes(findings).count("missing-script-load"), 2)

    def test_commented_preload_ignored_and_user_path_ignored(self):
        files = {**BASE, "main.gd": (
            '# const A = preload("res://gone.tscn")\n'
            'func f():\n\tload("user://save.dat")  # preload("res://gone2.tscn")\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_format_string_load_ignored(self):
        files = {**BASE, "main.gd": (
            'func f(n):\n\tload("res://art/%s.png" % n)\n'
            '\tload("res://art/{0}.png".format([n]))\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_duplicate_uid_across_scenes_and_uid_file(self):
        files = {**BASE,
                 "other.tscn": '[gd_scene format=3 uid="uid://main0001"]\n',
                 "script.gd.uid": "uid://main0001\n"}
        findings, _ = self.run_doctor(files)
        dup = [f for f in findings if f.code == "duplicate-uid"]
        self.assertEqual(len(dup), 1)
        self.assertIn("other.tscn", dup[0].message)

    def test_ext_resource_uid_is_not_a_definition(self):
        # Referencing a UID in ext_resource must not count as owning it.
        files = {**BASE, "other.tscn": (
            '[gd_scene load_steps=2 format=3 uid="uid://other001"]\n'
            '[ext_resource type="PackedScene" uid="uid://main0001" '
            'path="res://main.tscn" id="1"]\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_case_mismatch_is_warning_not_error(self):
        files = {**BASE, "art/Hero.png": "fake", "main.gd":
                 'const A = preload("res://art/hero.png")\n'}
        findings, _ = self.run_doctor(files)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].code, "case-mismatch")
        self.assertEqual(findings[0].severity, "warning")
        self.assertIn("art/Hero.png", findings[0].message)

    def test_orphan_import_warning(self):
        files = {**BASE, "art/gone.png.import":
                 '[remap]\n\nsource_file="res://art/gone.png"\n'}
        findings, _ = self.run_doctor(files)
        self.assertIn("orphan-import", self.codes(findings))

    def test_addons_skipped_by_default_scanned_on_request(self):
        files = {**BASE, "addons/bad/plugin.gd":
                 'const A = preload("res://addons/bad/gone.tscn")\n'}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])
        findings, _ = self.run_doctor(files, include_addons=True)
        self.assertIn("missing-script-load", self.codes(findings))

    def test_missing_name_and_main_scene_warnings(self):
        files = {"project.godot": "config_version=5\n"}
        findings, _ = self.run_doctor(files)
        self.assertIn("missing-name", self.codes(findings))
        self.assertIn("missing-main-scene", self.codes(findings))

    def test_cli_exit_codes_and_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), BASE)
            self.assertEqual(doctor.main([str(root)]), 0)
            (root / "main.tscn").unlink()
            self.assertEqual(doctor.main([str(root)]), 1)
            self.assertEqual(doctor.main([str(root / "nope")]), 2)

    def test_json_output_shape(self):
        import io
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), BASE)
            buf = io.StringIO()
            with redirect_stdout(buf):
                doctor.main([str(root), "--json"])
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["errors"], 0)
            self.assertEqual(payload["findings"], [])


class DoctorV02Test(unittest.TestCase):
    """Checks added in 0.2.0: things the Godot editor does not surface
    until a scene is opened, the game runs, or the repo is cloned."""

    def run_doctor(self, files, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), files)
            return doctor.diagnose(root, **kwargs)

    def codes(self, findings):
        return [f.code for f in findings]

    def test_missing_project_setting_resource(self):
        files = {**BASE, "project.godot": BASE["project.godot"] + (
            '\n[internationalization]\n\n'
            'locale/translations=PackedStringArray("res://i18n/ko.translation")\n'
            '\n[audio]\n\nbuses/default_bus_layout="res://audio/bus.tres"\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(self.codes(findings).count("missing-project-resource"), 2)

    def test_existing_project_setting_resource_is_clean(self):
        files = {**BASE, "i18n/ko.translation": "x",
                 "project.godot": BASE["project.godot"] + (
                     '\n[internationalization]\n\n'
                     'locale/translations=PackedStringArray("res://i18n/ko.translation")\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_relative_ext_resource(self):
        files = {**BASE,
                 "scenes/level.tscn": (
                     '[gd_scene format=3 uid="uid://level001"]\n'
                     '[ext_resource type="Texture2D" path="./gone.png" id="1"]\n'
                     '[ext_resource type="Script" path="../main.gd" id="2"]\n'),
                 "main.gd": "extends Node\n"}
        findings, _ = self.run_doctor(files)
        missing = [f for f in findings if f.code == "missing-ext-resource"]
        self.assertEqual(len(missing), 1)
        self.assertIn("scenes/gone.png", missing[0].reference)

    def test_uid_mismatch_stale_uid_is_warning(self):
        files = {**BASE,
                 "other.tscn": '[gd_scene format=3 uid="uid://other001"]\n',
                 "main.tscn": (
                     '[gd_scene format=3 uid="uid://main0001"]\n'
                     '[ext_resource type="PackedScene" uid="uid://stale0001" '
                     'path="res://other.tscn" id="1"]\n')}
        findings, _ = self.run_doctor(files)
        mismatch = [f for f in findings if f.code == "uid-mismatch"]
        self.assertEqual(len(mismatch), 1)
        # Stale UID resolves nowhere: Godot falls back to the path.
        self.assertEqual(mismatch[0].severity, "warning")

    def test_uid_not_declared_is_warning(self):
        files = {**BASE,
                 "hero.gd": "extends Node\n",
                 "main.tscn": (
                     '[gd_scene format=3 uid="uid://main0001"]\n'
                     '[ext_resource type="Script" uid="uid://hero0001" '
                     'path="res://hero.gd" id="1"]\n')}
        findings, _ = self.run_doctor(files)
        self.assertIn("uid-not-declared", self.codes(findings))
        # Declaring it in a .uid sidecar clears the warning.
        files["hero.gd.uid"] = "uid://hero0001\n"
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_unresolved_uid_references(self):
        files = {**BASE,
                 "main.gd": 'const A = preload("uid://nope00001")\n',
                 "project.godot": BASE["project.godot"].replace(
                     'run/main_scene="res://main.tscn"',
                     'run/main_scene="uid://nope00002"')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(self.codes(findings).count("unresolved-uid"), 2)

    def test_resolved_uid_preload_is_clean(self):
        files = {**BASE,
                 "main.gd": 'const A = preload("uid://main0001")\n'}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_duplicate_import_uid(self):
        files = {**BASE,
                 "a.png": "x", "b.png": "x",
                 "a.png.import": '[remap]\n\nuid="uid://same00001"\n'
                                 'source_file="res://a.png"\n',
                 "b.png.import": '[remap]\n\nuid="uid://same00001"\n'
                                 'source_file="res://b.png"\n'}
        findings, _ = self.run_doctor(files)
        self.assertIn("duplicate-uid", self.codes(findings))

    def test_orphan_uid_sidecar(self):
        files = {**BASE, "gone.gd.uid": "uid://gone00001\n"}
        findings, _ = self.run_doctor(files)
        self.assertIn("orphan-uid", self.codes(findings))

    def test_duplicate_class_name(self):
        files = {**BASE,
                 "a.gd": "class_name Hero\nextends Node\n",
                 "b.gd": "@tool\nclass_name Hero\nextends Node2D\n",
                 "c.gd": "# class_name Hero\nextends Node\n"}
        findings, _ = self.run_doctor(files)
        dup = [f for f in findings if f.code == "duplicate-class-name"]
        self.assertEqual(len(dup), 1)
        self.assertIn("a.gd", dup[0].message)
        self.assertIn("b.gd", dup[0].message)
        self.assertNotIn("c.gd", dup[0].message)

    def test_class_name_autoload_collision(self):
        files = {**BASE,
                 "save.gd": "class_name Save\nextends Node\n",
                 "project.godot": BASE["project.godot"] + (
                     '\n[autoload]\n\nSave="*res://save.gd"\n')}
        findings, _ = self.run_doctor(files)
        self.assertIn("class-autoload-collision", self.codes(findings))

    def test_undefined_input_action(self):
        files = {**BASE,
                 "main.gd": (
                     "func _physics_process(_d):\n"
                     '\tif Input.is_action_just_pressed("jump"):\n\t\tpass\n'
                     '\tvar axis = Input.get_axis("move_left", "move_right")\n'
                     '\tif Input.is_action_pressed("ui_accept"):\n\t\tpass\n'),
                 "project.godot": BASE["project.godot"] + (
                     '\n[input]\n\njump={\n"deadzone": 0.5,\n"events": []\n}\n')}
        findings, _ = self.run_doctor(files)
        undefined = [f.reference for f in findings
                     if f.code == "undefined-input-action"]
        self.assertEqual(sorted(undefined), ["move_left", "move_right"])

    def test_runtime_added_input_action_is_defined(self):
        files = {**BASE,
                 "main.gd": (
                     'func _ready():\n\tInputMap.add_action("dash")\n'
                     'func f():\n\tInput.action_press("dash")\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_preload_cycle(self):
        files = {**BASE,
                 "a.gd": 'const B = preload("res://b.gd")\n',
                 "b.gd": 'const A = preload("res://a.gd")\n',
                 "c.gd": 'const A = preload("res://a.gd")\n'}
        findings, _ = self.run_doctor(files)
        cycles = [f for f in findings if f.code == "preload-cycle"]
        self.assertEqual(len(cycles), 1)
        self.assertIn("a.gd -> b.gd -> a.gd", cycles[0].reference)

    def test_relative_preload(self):
        files = {**BASE,
                 "scenes/player.gd": 'const H = preload("helper.gd")\n'
                                     'const G = preload("gone.gd")\n',
                 "scenes/helper.gd": "extends Node\n"}
        findings, _ = self.run_doctor(files)
        missing = [f for f in findings if f.code == "missing-script-load"]
        self.assertEqual(len(missing), 1)
        self.assertIn("scenes/gone.gd", missing[0].reference)

    @unittest.skipIf(os.name == "nt", "Windows cannot create these names")
    def test_case_collision_and_windows_unsafe_names(self):
        files = {**BASE,
                 "art/Hero.png": "x", "art/hero.png": "x",
                 "art/hero.png.import": '[remap]\n\nsource_file="res://art/hero.png"\n',
                 "con.gd": "extends Node\n",
                 "notes.txt ": "x"}
        findings, _ = self.run_doctor(files)
        self.assertIn("case-collision", self.codes(findings))
        unsafe = [f for f in findings if f.code == "windows-unsafe-name"]
        self.assertEqual(len(unsafe), 2)

    def test_missing_import_for_referenced_asset_only(self):
        files = {**BASE,
                 "art/used.png": "x", "art/unused.png": "x",
                 "main.gd": 'const T = preload("res://art/used.png")\n'}
        findings, _ = self.run_doctor(files)
        missing = [f for f in findings if f.code == "missing-import"]
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0].reference, "res://art/used.png")

    def test_gitignore_must_cover_godot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), BASE)
            (root / ".git").mkdir()
            findings, _ = doctor.diagnose(root)
            self.assertIn("gitignore-missing-godot",
                          [f.code for f in findings])
            (root / ".gitignore").write_text(".godot/\n", encoding="utf-8")
            findings, _ = doctor.diagnose(root)
            self.assertEqual(findings, [])

    def test_concatenated_strings_are_not_literals(self):
        files = {**BASE,
                 "main.gd": (
                     'func f(dir_name, suffix):\n'
                     '\tInput.is_action_pressed("move_" + dir_name)\n'
                     '\tvar a = preload("res://art/" + suffix)\n'
                     '\tvar b = load("res://scenes/" + suffix + ".tscn")\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_calls_inside_string_literals_ignored(self):
        files = {**BASE,
                 "main.gd": (
                     'func f(src):\n'
                     '\tassert(src.contains("Input.is_action_pressed(\\"jump\\")"))\n'
                     "\tassert(src.contains('preload(\"res://gone.tscn\")'))\n")}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_single_quoted_preload_checked(self):
        files = {**BASE,
                 "main.gd": "const A = preload('res://gone.tscn')\n"}
        findings, _ = self.run_doctor(files)
        self.assertIn("missing-script-load", self.codes(findings))

    def test_uid_resolving_elsewhere_is_error(self):
        files = {**BASE,
                 "other.tscn": '[gd_scene format=3 uid="uid://other001"]\n',
                 "third.tscn": '[gd_scene format=3 uid="uid://third001"]\n',
                 "main.tscn": (
                     '[gd_scene format=3 uid="uid://main0001"]\n'
                     '[ext_resource type="PackedScene" uid="uid://third001" '
                     'path="res://other.tscn" id="1"]\n')}
        findings, _ = self.run_doctor(files)
        mismatch = [f for f in findings if f.code == "uid-mismatch"]
        self.assertEqual(len(mismatch), 1)
        self.assertEqual(mismatch[0].severity, "error")

    def test_gdignore_folder_is_not_scanned(self):
        files = {**BASE,
                 "raw/.gdignore": "",
                 "raw/broken.gd": 'const A = preload("res://gone.tscn")\n'
                                  'class_name Hero\n',
                 "hero.gd": "class_name Hero\nextends Node\n",
                 "raw/tex.jpg": "x",
                 "raw/mat.tres": (
                     '[gd_resource format=3 uid="uid://mat000001"]\n'
                     '[ext_resource type="Texture2D" uid="uid://tex000001" '
                     'path="./tex.jpg" id="1"]\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_gitignore_ignoring_sidecars_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), BASE)
            (root / ".git").mkdir()
            (root / ".gitignore").write_text(".godot/\n*.uid\n*.import\n",
                                             encoding="utf-8")
            findings, _ = doctor.diagnose(root)
            sidecar = [f for f in findings
                       if f.code == "gitignore-ignores-sidecar"]
            self.assertEqual(len(sidecar), 2)

    def test_unknown_ui_action_is_warned_builtin_is_not(self):
        files = {**BASE,
                 "main.gd": (
                     'func f():\n'
                     '\tInput.is_action_pressed("ui_accept")\n'
                     '\tInput.is_action_pressed("ui_accep")\n')}
        findings, _ = self.run_doctor(files)
        undefined = [f.reference for f in findings
                     if f.code == "undefined-input-action"]
        self.assertEqual(undefined, ["ui_accep"])

    def test_addon_class_name_collision(self):
        files = {**BASE,
                 "addons/lib/hero.gd": "class_name Hero\nextends Node\n",
                 "hero.gd": "class_name Hero\nextends Node\n"}
        findings, _ = self.run_doctor(files)
        self.assertIn("duplicate-class-name", self.codes(findings))
        # Duplicates purely inside addons are not reported by default.
        files = {**BASE,
                 "addons/a/hero.gd": "class_name Hero\nextends Node\n",
                 "addons/b/hero.gd": "class_name Hero\nextends Node\n"}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])
        findings, _ = self.run_doctor(files, include_addons=True)
        self.assertIn("duplicate-class-name", self.codes(findings))

    def test_preload_cycle_is_warning(self):
        files = {**BASE,
                 "a.gd": 'const B = preload("res://b.gd")\n',
                 "b.gd": 'const A = preload("res://a.gd")\n'}
        findings, _ = self.run_doctor(files)
        cycles = [f for f in findings if f.code == "preload-cycle"]
        self.assertEqual(len(cycles), 1)
        self.assertEqual(cycles[0].severity, "warning")

    def test_no_git_no_gitignore_finding(self):
        findings, _ = self.run_doctor(BASE)
        self.assertNotIn("gitignore-missing-godot", self.codes(findings))


class DoctorV03Test(unittest.TestCase):
    """Checks added in 0.3.0."""

    def run_doctor(self, files, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), files)
            return doctor.diagnose(root, **kwargs)

    def codes(self, findings):
        return [f.code for f in findings]

    def test_undefined_ext_and_sub_resource_ids(self):
        files = {**BASE, "main.tscn": (
            '[gd_scene format=3 uid="uid://main0001"]\n'
            '[ext_resource type="Script" path="res://main.gd" id="1"]\n'
            '[sub_resource type="BoxShape3D" id="Box_1"]\n'
            '[node name="Main" type="Node"]\n'
            'script = ExtResource("1")\n'
            'other = ExtResource("9_missing")\n'
            'shape = SubResource("Box_1")\n'
            'bad = SubResource("Nope_1")\n'),
            "main.gd": "extends Node\n"}
        findings, _ = self.run_doctor(files)
        self.assertIn("undefined-ext-resource-id", self.codes(findings))
        self.assertIn("undefined-sub-resource-id", self.codes(findings))
        self.assertEqual(len(findings), 2)

    def test_duplicate_ext_resource_id(self):
        files = {**BASE, "main.tscn": (
            '[gd_scene format=3 uid="uid://main0001"]\n'
            '[ext_resource type="Script" path="res://a.gd" id="1"]\n'
            '[ext_resource type="Script" path="res://b.gd" id="1"]\n'),
            "a.gd": "extends Node\n", "b.gd": "extends Node\n"}
        findings, _ = self.run_doctor(files)
        self.assertIn("duplicate-ext-resource-id", self.codes(findings))

    def test_plugin_cfg_script_missing(self):
        files = {**BASE,
                 "addons/cool/plugin.cfg":
                     '[plugin]\nname="Cool"\nscript="plugin.gd"\n',
                 "addons/ok/plugin.cfg":
                     '[plugin]\nname="Ok"\nscript="ok.gd"\n',
                 "addons/ok/ok.gd": "@tool\nextends EditorPlugin\n"}
        findings, _ = self.run_doctor(files)
        missing = [f for f in findings if f.code == "missing-plugin-script"]
        self.assertEqual(len(missing), 1)
        self.assertIn("addons/cool", missing[0].file)

    def test_shader_include_missing(self):
        files = {**BASE,
                 "shaders/main.gdshader":
                     'shader_type spatial;\n#include "res://shaders/common.gdshaderinc"\n'
                     '#include "local.gdshaderinc"\n',
                 "shaders/local.gdshaderinc": "// ok\n"}
        findings, stats = self.run_doctor(files)
        self.assertEqual(stats["shaders"], 2)
        missing = [f for f in findings if f.code == "missing-shader-include"]
        self.assertEqual(len(missing), 1)
        self.assertIn("common", missing[0].reference)

    def test_csharp_load_literals(self):
        files = {**BASE,
                 "Main.cs": (
                     'using Godot;\n'
                     'public partial class Main : Node {\n'
                     '  void Ready() {\n'
                     '    var a = GD.Load<PackedScene>("res://gone.tscn");\n'
                     '    var b = ResourceLoader.Load("res://main.tscn");\n'
                     '    // var c = GD.Load<PackedScene>("res://commented.tscn");\n'
                     '  }\n}\n')}
        findings, stats = self.run_doctor(files)
        self.assertEqual(stats["csharp_scripts"], 1)
        missing = [f for f in findings if f.code == "missing-script-load"]
        self.assertEqual(len(missing), 1)
        self.assertIn("gone.tscn", missing[0].reference)

    def test_undefined_group(self):
        files = {**BASE,
                 "main.gd": (
                     'func _ready():\n\tadd_to_group("enemies")\n'
                     'func f():\n'
                     '\tget_tree().get_nodes_in_group("enemies")\n'
                     '\tget_tree().get_nodes_in_group("pickups")\n'
                     '\tif is_in_group("player"):\n\t\tpass\n'),
                 "main.tscn": (
                     '[gd_scene format=3 uid="uid://main0001"]\n'
                     '[node name="Main" type="Node" groups=["player"]]\n')}
        findings, _ = self.run_doctor(files)
        undefined = [f.reference for f in findings
                     if f.code == "undefined-group"]
        self.assertEqual(undefined, ["pickups"])

    def test_global_group_definition(self):
        files = {**BASE,
                 "main.gd": 'func f():\n\tget_tree().call_group("ui", "refresh")\n',
                 "project.godot": BASE["project.godot"] + (
                     '\n[global_group]\n\nui=""\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_undefined_translation_key(self):
        files = {**BASE,
                 "i18n/strings.csv": "key,en,ko\nmenu.start,Start,시작\n",
                 "main.gd": (
                     'func f():\n'
                     '\tvar a = tr("menu.start")\n'
                     '\tvar b = tr("menu.quit")\n')}
        findings, _ = self.run_doctor(files)
        undefined = [f.reference for f in findings
                     if f.code == "undefined-translation-key"]
        self.assertEqual(undefined, ["menu.quit"])

    def test_no_translation_csv_no_key_check(self):
        files = {**BASE, "main.gd": 'func f():\n\tvar b = tr("menu.quit")\n'}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_export_presets_problems(self):
        files = {**BASE,
                 "data/keep.txt": "x",
                 "export_presets.cfg": (
                     '[preset.0]\nname="Windows"\nplatform="Windows Desktop"\n'
                     'include_filter="res://data/*.txt,res://missing/*.bin"\n'
                     '\n[preset.0.options]\n\n'
                     '[preset.1]\nname="Windows"\nplatform="Windows Desktop"\n')}
        findings, _ = self.run_doctor(files)
        self.assertIn("duplicate-export-preset", self.codes(findings))
        self.assertIn("export-include-no-match", self.codes(findings))
        self.assertIn("export-preset-missing-options", self.codes(findings))

    def test_shader_include_cycle_and_wrong_target(self):
        files = {**BASE,
                 "a.gdshaderinc": '#include "b.gdshaderinc"\n',
                 "b.gdshaderinc": '#include "a.gdshaderinc"\n',
                 "main.gdshader": 'shader_type spatial;\n#include "other.gdshader"\n',
                 "other.gdshader": "shader_type spatial;\n"}
        findings, _ = self.run_doctor(files)
        self.assertIn("shader-include-cycle", self.codes(findings))
        self.assertIn("shader-include-not-inc", self.codes(findings))

    def test_tr_n_and_duplicate_translation_key(self):
        files = {**BASE,
                 "i18n/strings.csv": (
                     "keys,en,ko\nitem.one,One,하나\nitem.one,Uno,하나\n"),
                 "main.gd": (
                     'func f(n):\n'
                     '\tvar a = tr_n("item.one", "item.many", n)\n')}
        findings, _ = self.run_doctor(files)
        self.assertIn("duplicate-translation-key", self.codes(findings))
        undefined = [f.reference for f in findings
                     if f.code == "undefined-translation-key"]
        self.assertEqual(undefined, ["item.many"])

    def test_data_csv_is_not_translation_csv(self):
        files = {**BASE,
                 "data/items.csv": "name,damage,weight\nsword,10,3\n",
                 "main.gd": 'func f():\n\tvar b = tr("menu.quit")\n'}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_clean_export_presets(self):
        files = {**BASE,
                 "data/keep.txt": "x",
                 "export_presets.cfg": (
                     '[preset.0]\nname="Windows"\nplatform="Windows Desktop"\n'
                     'include_filter="res://data/*.txt"\n'
                     '\n[preset.0.options]\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])


class DoctorV04Test(unittest.TestCase):
    """CI adoption features added in 0.4.0."""

    BROKEN = {**BASE,
              "main.gd": 'const A = preload("res://gone.tscn")\n'
                         'func f():\n\tInput.is_action_pressed("jump")\n'}

    def test_ignore_code_and_exclude_glob(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), self.BROKEN)
            findings, stats = doctor.diagnose(
                root, ignore_codes=("undefined-input-action",))
            self.assertEqual([f.code for f in findings],
                             ["missing-script-load"])
            self.assertEqual(stats["suppressed"], 1)
            findings, stats = doctor.diagnose(
                root, exclude_patterns=("main.gd",))
            self.assertEqual(findings, [])
            self.assertEqual(stats["suppressed"], 2)

    def test_baseline_round_trip_via_cli(self):
        import io
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), self.BROKEN)
            baseline = Path(tmp) / "baseline.json"
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = doctor.main([str(root), "--write-baseline",
                                    str(baseline)])
            self.assertEqual(code, 0)
            self.assertIn("wrote 2 findings", buf.getvalue())
            # Baselined findings no longer fail the run.
            with redirect_stdout(io.StringIO()):
                code = doctor.main([str(root), "--baseline", str(baseline),
                                    "--strict"])
            self.assertEqual(code, 0)
            # A new finding still fails.
            (root / "extra.gd").write_text(
                'const B = preload("res://also_gone.tscn")\n',
                encoding="utf-8")
            with redirect_stdout(io.StringIO()):
                code = doctor.main([str(root), "--baseline", str(baseline)])
            self.assertEqual(code, 1)

    def test_bad_baseline_is_usage_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), BASE)
            bad = Path(tmp) / "bad.json"
            bad.write_text("not json", encoding="utf-8")
            self.assertEqual(
                doctor.main([str(root), "--baseline", str(bad)]), 2)

    def test_github_format_annotations(self):
        import io
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), self.BROKEN)
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = doctor.main([str(root), "--format", "github"])
            self.assertEqual(code, 1)
            out = buf.getvalue()
            self.assertIn("::error file=main.gd,line=1,"
                          "title=missing-script-load::", out)
            self.assertIn("::warning file=main.gd,line=3,"
                          "title=undefined-input-action::", out)
            self.assertIn("1 errors, 1 warnings, 0 suppressed", out)

    def test_github_escaping(self):
        finding = doctor.Finding("error", "x-code", "a,b:c.gd",
                                 "res://a%b", "line1\nline2")
        line = doctor.github_annotation(finding)
        self.assertIn("file=a%2Cb%3Ac.gd", line)
        self.assertIn("res://a%25b", line)
        self.assertIn("line1%0Aline2", line)
        self.assertNotIn("\n", line)

    def test_stale_baseline_entry_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), BASE)
            baseline = Path(tmp) / "baseline.json"
            baseline.write_text(json.dumps({"version": 1, "findings": [
                {"code": "missing-script-load", "file": "main.gd",
                 "reference": "res://gone.tscn", "count": 1}]}),
                encoding="utf-8")
            findings, _ = doctor.diagnose(
                root, baseline=doctor.load_baseline(baseline))
            self.assertEqual([f.code for f in findings],
                             ["stale-baseline-entry"])
            self.assertEqual(findings[0].severity, "warning")

    def test_baseline_count_suppresses_only_that_many(self):
        files = {**BASE, "main.gd":
                 'const A = preload("res://gone.tscn")\n'
                 'const B = preload("res://gone.tscn")\n'}
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), files)
            baseline = {("missing-script-load", "main.gd",
                         "res://gone.tscn"): 1}
            findings, stats = doctor.diagnose(root, baseline=baseline)
            self.assertEqual(len(findings), 1)
            self.assertEqual(stats["suppressed"], 1)

    def test_sarif_structure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), self.BROKEN)
            findings, _ = doctor.diagnose(root)
            report = doctor.sarif_report(findings)
            self.assertEqual(report["version"], "2.1.0")
            run = report["runs"][0]
            self.assertEqual(run["tool"]["driver"]["name"],
                             "godot-project-doctor")
            rule_ids = {r["id"] for r in run["tool"]["driver"]["rules"]}
            self.assertEqual(rule_ids, {"missing-script-load",
                                        "undefined-input-action"})
            self.assertEqual(len(run["results"]), 2)
            for result in run["results"]:
                self.assertIn(result["level"], ("error", "warning"))
                self.assertIn("godotProjectDoctor/v1",
                              result["partialFingerprints"])
                uri = (result["locations"][0]["physicalLocation"]
                       ["artifactLocation"]["uri"])
                self.assertEqual(uri, "main.gd")

    def test_ignore_cli_comma_list(self):
        import io
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), self.BROKEN)
            with redirect_stdout(io.StringIO()):
                code = doctor.main(
                    [str(root), "--strict",
                     "--ignore", "missing-script-load,undefined-input-action"])
            self.assertEqual(code, 0)


class DoctorV05Test(unittest.TestCase):
    """Checks added in 0.5.0."""

    def run_doctor(self, files, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), files)
            return doctor.diagnose(root, **kwargs)

    def codes(self, findings):
        return [f.code for f in findings]

    def test_undefined_audio_bus(self):
        files = {**BASE,
                 "default_bus_layout.tres": (
                     '[gd_resource type="AudioBusLayout" format=3]\n'
                     'bus/0/name = &"Master"\nbus/1/name = &"Music"\n'),
                 "main.gd": (
                     'func f():\n'
                     '\tAudioServer.get_bus_index("Music")\n'
                     '\tAudioServer.get_bus_index("SFX")\n'
                     '\tAudioServer.set_bus_name(2, "Voice")\n'
                     '\tAudioServer.get_bus_index("Voice")\n')}
        findings, _ = self.run_doctor(files)
        undefined = [f.reference for f in findings
                     if f.code == "undefined-audio-bus"]
        self.assertEqual(undefined, ["SFX"])

    def test_dynamic_bus_creation_skips_bus_check(self):
        files = {**BASE, "main.gd": (
            "func f(bus_name):\n"
            "\tAudioServer.set_bus_name(1, bus_name)\n"
            '\tAudioServer.get_bus_index("SFX")\n')}
        findings, _ = self.run_doctor(files)
        self.assertNotIn("undefined-audio-bus", self.codes(findings))

    def test_guarded_bus_reference_is_existence_check(self):
        files = {**BASE, "main.gd": (
            "func f():\n"
            '\tvar bus = "SFX" if AudioServer.get_bus_index("SFX") >= 0 '
            'else "Master"\n')}
        findings, _ = self.run_doctor(files)
        self.assertNotIn("undefined-audio-bus", self.codes(findings))

    def test_bus_property_in_scene(self):
        files = {**BASE, "main.tscn": (
            '[gd_scene format=3 uid="uid://main0001"]\n'
            '[node name="Player" type="AudioStreamPlayer" parent="."]\n'
            'bus = &"Echo"\n')}
        findings, _ = self.run_doctor(files)
        self.assertIn("undefined-audio-bus", self.codes(findings))

    def test_undefined_signal_emit(self):
        files = {**BASE,
                 "base.gd": "class_name Base\nextends Node\n"
                            "signal health_changed(value)\n",
                 "main.gd": (
                     "extends Base\n"
                     "signal died\n"
                     "func f():\n"
                     '\temit_signal("died")\n'
                     '\temit_signal("health_changed", 3)\n'
                     '\temit_signal("exploded")\n'
                     '\tother.emit_signal("whatever")\n')}
        findings, _ = self.run_doctor(files)
        undefined = [f.reference for f in findings
                     if f.code == "undefined-signal"]
        self.assertEqual(undefined, ["exploded"])

    def test_emit_with_addon_base_is_not_judged(self):
        files = {**BASE,
                 "addons/lib/base.gd": "class_name AddonBase\nextends Node\n",
                 "main.gd": 'extends AddonBase\nfunc f():\n'
                            '\temit_signal("from_addon")\n'}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_orphans_opt_in(self):
        files = {**BASE,
                 "used.gd": "extends Node\n",
                 "dead.gd": "extends Node\n",
                 "art/used.png": "x",
                 "art/used.png.import":
                     '[remap]\n\nsource_file="res://art/used.png"\n',
                 "art/dead.png": "x",
                 "main.tscn": (
                     '[gd_scene format=3 uid="uid://main0001"]\n'
                     '[ext_resource type="Script" path="res://used.gd" id="1"]\n'
                     '[ext_resource type="Texture2D" path="res://art/used.png" id="2"]\n'
                     '[node name="Main" type="Node"]\n')}
        findings, _ = self.run_doctor(files)
        self.assertNotIn("orphan-file", self.codes(findings))
        findings, _ = self.run_doctor(files, orphans=True)
        orphans = sorted(f.file for f in findings
                         if f.code == "orphan-file")
        self.assertEqual(orphans, ["art/dead.png", "dead.gd"])


class DoctorV06Test(unittest.TestCase):
    """Checks added in 0.6.0."""

    def run_doctor(self, files, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), files)
            return doctor.diagnose(root, **kwargs)

    def codes(self, findings):
        return [f.code for f in findings]

    SCENE = (
        '[gd_scene format=3 uid="uid://main0001"]\n'
        '[ext_resource type="Script" path="res://main.gd" id="1"]\n'
        '[node name="Main" type="Node"]\n'
        'script = ExtResource("1")\n'
        '[node name="Button" type="Button" parent="."]\n'
        '[connection signal="pressed" from="Button" to="." '
        'method="_on_button_pressed"]\n'
        '[connection signal="pressed" from="Button" to="." '
        'method="_on_missing"]\n'
        '[connection signal="exploded" from="." to="." '
        'method="_on_button_pressed"]\n')

    def test_connection_method_and_signal(self):
        files = {**BASE, "main.tscn": self.SCENE,
                 "main.gd": "extends Node\nsignal exploded\n"
                            "func _on_button_pressed():\n\tpass\n"}
        findings, _ = self.run_doctor(files)
        self.assertEqual(
            [f.reference for f in findings
             if f.code == "undefined-connection-method"],
            ["_on_missing"])
        self.assertNotIn("undefined-connection-signal",
                         self.codes(findings))
        files["main.gd"] = ("extends Node\n"
                            "func _on_button_pressed():\n\tpass\n")
        findings, _ = self.run_doctor(files)
        self.assertIn("undefined-connection-signal", self.codes(findings))

    def test_connection_missing_node(self):
        files = {**BASE, "main.tscn": (
            '[gd_scene format=3 uid="uid://main0001"]\n'
            '[ext_resource type="PackedScene" path="res://main.tscn" id="9"]\n'
            '[node name="Main" type="Node"]\n'
            '[node name="Child" parent="." instance=ExtResource("9")]\n'
            '[connection signal="pressed" from="Ghost" to="." '
            'method="queue_free"]\n'
            '[connection signal="pressed" from="Child/Inner" to="." '
            'method="queue_free"]\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(
            [f.reference for f in findings
             if f.code == "undefined-connection-node"], ["Ghost"])

    def test_undefined_animation(self):
        files = {**BASE,
                 "main.tscn": (
                     '[gd_scene format=3 uid="uid://main0001"]\n'
                     '[sub_resource type="AnimationLibrary" id="lib"]\n'
                     '_data = {\n"idle": SubResource("a"),\n'
                     '"run": SubResource("b")\n}\n'
                     '[node name="Main" type="Node"]\n'),
                 "main.gd": (
                     "func f(player):\n"
                     '\tplayer.play("idle")\n'
                     '\tplayer.play("jump")\n'
                     '\tplayer.queue("RESET")\n'
                     '\tplayer.play("lib/idle")\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(
            [f.reference for f in findings
             if f.code == "undefined-animation"], ["jump"])

    def test_animation_check_skipped_without_libraries(self):
        files = {**BASE,
                 "main.gd": 'func f(p):\n\tp.play("anything")\n'}
        findings, _ = self.run_doctor(files)
        self.assertEqual(findings, [])

    def test_unsupported_config_version(self):
        files = {**BASE, "project.godot": BASE["project.godot"].replace(
            "config_version=5", "config_version=4")}
        findings, _ = self.run_doctor(files)
        self.assertIn("unsupported-config-version", self.codes(findings))

    def test_large_file_opt_in(self):
        files = {**BASE, "big.bin": "x" * 2048}
        findings, _ = self.run_doctor(files)
        self.assertNotIn("large-file", self.codes(findings))
        findings, _ = self.run_doctor(files, max_file_size_mb=0.001)
        large = [f for f in findings if f.code == "large-file"]
        self.assertEqual([f.file for f in large], ["big.bin"])


class DoctorV07Test(unittest.TestCase):
    """Checks added in 0.7.0."""

    def run_doctor(self, files, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), files)
            return doctor.diagnose(root, **kwargs)

    def codes(self, findings):
        return [f.code for f in findings]

    def test_merge_conflict_marker(self):
        files = {**BASE, "main.gd": (
            "extends Node\n<<<<<<< HEAD\nfunc a():\n\tpass\n"
            "=======\nfunc b():\n\tpass\n>>>>>>> branch\n")}
        findings, _ = self.run_doctor(files)
        markers = [f for f in findings
                   if f.code == "merge-conflict-marker"]
        self.assertEqual(len(markers), 1)
        self.assertEqual(markers[0].severity, "error")

    def test_duplicate_node_name(self):
        files = {**BASE, "main.tscn": (
            '[gd_scene format=3 uid="uid://main0001"]\n'
            '[node name="Main" type="Node"]\n'
            '[node name="Child" type="Node" parent="."]\n'
            '[node name="Child" type="Node" parent="."]\n'
            '[node name="Child" type="Node" parent="Child"]\n')}
        findings, _ = self.run_doctor(files)
        self.assertEqual(
            [f.reference for f in findings
             if f.code == "duplicate-node-name"], ["Child"])

    def test_undefined_connect_method(self):
        files = {**BASE,
                 "base.gd": "class_name Base\nextends Node\n"
                            "func _on_base_event():\n\tpass\n",
                 "main.gd": (
                     "extends Base\n"
                     "func _ready():\n"
                     "\tbutton.pressed.connect(_on_button_pressed)\n"
                     "\ttimer.timeout.connect(_on_base_event)\n"
                     "\tarea.body_entered.connect(_on_missing.bind(1))\n"
                     '\tvar c = Callable(self, "_on_button_pressed")\n'
                     "func _on_button_pressed():\n\tpass\n")}
        findings, _ = self.run_doctor(files)
        self.assertEqual(
            [f.reference for f in findings
             if f.code == "undefined-connect-method"], ["_on_missing"])

    def test_duplicates_opt_in(self):
        files = {**BASE, "art/a.png": "same-bytes",
                 "art/b.png": "same-bytes", "art/c.png": "other"}
        findings, _ = self.run_doctor(files)
        self.assertNotIn("duplicate-content", self.codes(findings))
        findings, _ = self.run_doctor(files, duplicates=True)
        self.assertEqual(
            [(f.file, f.reference) for f in findings
             if f.code == "duplicate-content"],
            [("art/b.png", "art/a.png")])


class DoctorV08Test(unittest.TestCase):
    """Checks added in 0.8.0."""

    def run_doctor(self, files, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), files)
            return doctor.diagnose(root, **kwargs)

    FILES = {**BASE,
             "main.tscn": (
                 '[gd_scene format=3 uid="uid://main0001"]\n'
                 '[ext_resource type="Script" path="res://main.gd" id="1"]\n'
                 '[node name="Main" type="Node"]\n'
                 'script = ExtResource("1")\n'
                 '[node name="UI" type="Control" parent="."]\n'
                 '[node name="HealthBar" type="ProgressBar" parent="UI"]\n'
                 'unique_name_in_owner = true\n'),
             "main.gd": (
                 "extends Node\n"
                 "func _ready():\n"
                 "\tvar a = $UI/HealthBar\n"
                 "\tvar b = $%HealthBar\n"
                 '\tvar c = get_node("UI")\n'
                 "\tvar d = $UI/Missing\n"
                 '\tvar e = get_node("Also/Missing")\n'
                 '\tvar f = other.get_node_or_null("Fine")\n')}

    def test_node_paths_opt_in(self):
        findings, _ = self.run_doctor(self.FILES)
        self.assertEqual(
            [f for f in findings if f.code == "undefined-node-path"], [])
        findings, _ = self.run_doctor(self.FILES, node_paths=True)
        self.assertEqual(
            sorted(f.reference for f in findings
                   if f.code == "undefined-node-path"),
            ["Also/Missing", "UI/Missing"])

    def test_node_paths_unattached_script_not_judged(self):
        files = {**BASE, "lonely.gd":
                 "extends Node\nfunc f():\n\tvar x = $Nowhere\n"}
        findings, _ = self.run_doctor(files, node_paths=True)
        self.assertEqual(findings, [])


class DoctorV09Test(unittest.TestCase):
    """Config file and convenience flags added in 0.9.0."""

    BROKEN = {**BASE,
              "main.gd": 'const A = preload("res://gone.tscn")\n'
                         'func f():\n\tInput.is_action_pressed("jump")\n',
              "dead.gd": "extends Node\n"}

    def run_cli(self, files, argv):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), files)
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = doctor.main([str(root)] + argv)
            return code, out.getvalue(), err.getvalue()

    def test_config_file_discovered_and_cli_wins(self):
        files = {**self.BROKEN,
                 "doctor.json": json.dumps(
                     {"ignore": ["missing-script-load",
                                 "undefined-input-action"],
                      "strict": True})}
        code, out, _ = self.run_cli(files, [])
        self.assertEqual(code, 0)
        # CLI --format json still works with config present.
        code, out, _ = self.run_cli(files, ["--format", "json"])
        self.assertEqual(json.loads(out)["suppressed"], 2)

    def test_config_unknown_key_is_usage_error(self):
        files = {**BASE, "doctor.json": '{"bogus": true}'}
        code, _, err = self.run_cli(files, [])
        self.assertEqual(code, 2)
        self.assertIn("bogus", err)

    def test_all_enables_opt_ins(self):
        code, out, _ = self.run_cli(self.BROKEN, ["--all"])
        self.assertIn("orphan-file", out)
        code, out, _ = self.run_cli(self.BROKEN, [])
        self.assertNotIn("orphan-file", out)

    def test_quiet_prints_summary_only(self):
        code, out, _ = self.run_cli(self.BROKEN, ["--quiet"])
        self.assertEqual(code, 1)
        self.assertNotIn("missing-script-load", out)
        self.assertIn("1 errors, 1 warnings", out)


class DoctorV13Test(unittest.TestCase):
    """HTML report added in 1.3.0."""

    def test_html_report_escapes_and_counts(self):
        findings = [doctor.Finding(
            "error", "missing-script-load", "main.gd",
            "res://<gone>.tscn", "file <missing> & gone")]
        stats = {"scenes": 1, "resources": 0, "scripts": 1,
                 "csharp_scripts": 0, "shaders": 0, "imports": 0,
                 "uids": 1, "suppressed": 2}
        report = doctor.html_report(findings, stats, "/tmp/<proj>")
        self.assertIn("<!DOCTYPE html>", report)
        self.assertIn("1 errors, 0 warnings, 2 suppressed", report)
        self.assertIn("res://&lt;gone&gt;.tscn", report)
        self.assertNotIn("<gone>", report)
        self.assertIn("/tmp/&lt;proj&gt;", report)

    def test_html_format_via_cli(self):
        import io
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), BASE)
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = doctor.main([str(root), "--format", "html"])
            self.assertEqual(code, 0)
            self.assertIn("No findings.", buf.getvalue())


class DoctorV14Test(unittest.TestCase):
    def test_res_write_error_and_tool_exempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), {**BASE, "main.gd":
                "extends Node\n"
                "func save_it() -> void:\n"
                "\tvar f = FileAccess.open(\"res://save.dat\", "
                "FileAccess.WRITE)\n"
                "\tResourceSaver.save(Resource.new(), \"res://x.tres\")\n"
                "\tvar g = FileAccess.open(\"user://save.dat\", "
                "FileAccess.WRITE)\n"})
            findings, _ = doctor.diagnose(root)
            self.assertEqual(
                [f.reference for f in findings if f.code == "res-write"],
                ["res://save.dat", "res://x.tres"])
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), {**BASE, "main.gd":
                "@tool\nextends Node\n"
                "func gen() -> void:\n"
                "\tResourceSaver.save(Resource.new(), \"res://x.tres\")\n"})
            findings, _ = doctor.diagnose(root)
            self.assertNotIn("res-write", [f.code for f in findings])

    def test_secret_in_config_masked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), {**BASE,
                "export_presets.cfg":
                "[preset.0]\nname=\"Android\"\nplatform=\"Android\"\n"
                "[preset.0.options]\n"
                "keystore/release_password=\"hunter2\"\n"
                "keystore/debug_password=\"\"\n"})
            findings, _ = doctor.diagnose(root)
            secrets = [f for f in findings if f.code == "secret-in-config"]
            self.assertEqual(len(secrets), 1)
            self.assertNotIn("hunter2", secrets[0].message)
            self.assertNotIn("hunter2", secrets[0].reference)

    def test_undefined_feature_tag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), {**BASE, "main.gd":
                "extends Node\n"
                "func f() -> void:\n"
                "\tif OS.has_feature(\"windows\"): pass\n"
                "\tif OS.has_feature(\"windwos\"): pass\n"
                "\tif OS.has_feature(\"steam\"): pass\n",
                "export_presets.cfg":
                "[preset.0]\nname=\"Win\"\nplatform=\"Windows Desktop\"\n"
                "[preset.0.options]\ncustom_features=\"steam\"\n"})
            findings, _ = doctor.diagnose(root)
            self.assertEqual(
                [f.reference for f in findings
                 if f.code == "undefined-feature-tag"], ["windwos"])


class DoctorV15Test(unittest.TestCase):
    def test_duplicate_unique_name(self):
        scene = ("[gd_scene format=3]\n\n"
                 "[node name=\"Main\" type=\"Node\"]\n\n"
                 "[node name=\"Hud\" type=\"Control\" parent=\".\"]\n"
                 "unique_name_in_owner = true\n\n"
                 "[node name=\"Hud\" type=\"Control\" parent=\"Sub\"]\n"
                 "unique_name_in_owner = true\n")
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), {**BASE, "main.tscn": scene})
            findings, _ = doctor.diagnose(root)
            self.assertIn("duplicate-unique-name",
                          [f.code for f in findings])

    def test_missing_gdextension_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), {**BASE,
                "addons/ext/ext.gdextension":
                "[configuration]\nentry_symbol = \"init\"\n"
                "[libraries]\n"
                "windows.debug.x86_64 = \"res://addons/ext/bin/lib.dll\"\n"})
            findings, _ = doctor.diagnose(root, include_addons=True)
            self.assertIn("missing-gdextension-library",
                          [f.code for f in findings])


class DoctorStackTest(unittest.TestCase):
    def test_duplicate_input_binding(self):
        project = (
            "config_version=5\n\n[application]\n\n"
            'config/name="Demo"\nrun/main_scene="res://main.tscn"\n\n'
            "[input]\n\n"
            'jump={\n"deadzone": 0.5,\n"events": '
            '[Object(InputEventKey,"physical_keycode":32)]\n}\n'
            'fire={\n"deadzone": 0.5,\n"events": '
            '[Object(InputEventKey,"physical_keycode":32)]\n}\n')
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), {**BASE,
                                            "project.godot": project})
            findings, _ = doctor.diagnose(root)
            self.assertIn("duplicate-input-binding",
                          [f.code for f in findings])


    def test_placeholder_project_name(self):
        project = BASE["project.godot"].replace(
            'config/name="Demo"', 'config/name="New Game Project"')
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), {**BASE,
                                            "project.godot": project})
            findings, _ = doctor.diagnose(root)
            self.assertIn("placeholder-project-name",
                          [f.code for f in findings])


    def test_overlong_reference_path_does_not_crash(self):
        scene = ("[gd_scene format=3]\n\n"
                 '[ext_resource type="Script" path="res://'
                 + "a" * 300 + '.gd" id="1"]\n\n'
                 '[node name="Main" type="Node"]\n')
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), {**BASE, "main.tscn": scene})
            findings, _ = doctor.diagnose(root)
            self.assertIn("missing-ext-resource",
                          [f.code for f in findings])


    def test_unused_autoload(self):
        project = BASE["project.godot"] + (
            '\n[autoload]\n\nSave="*res://save.gd"\n'
            'Ghost="*res://ghost.gd"\n')
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), {**BASE,
                "project.godot": project,
                "save.gd": "extends Node\n",
                "ghost.gd": "extends Node\n",
                "main.gd": "extends Node\nfunc f(): Save.save()\n"})
            findings, _ = doctor.diagnose(root)
            self.assertEqual(
                [f.reference for f in findings
                 if f.code == "unused-autoload"], ["Ghost"])


    def test_markdown_and_gitlab_formats(self):
        findings = [doctor.Finding("error", "missing-x", "a.tscn",
                                   "res://x.gd", "gone | pipe", 3)]
        md = doctor.markdown_report(findings, {"suppressed": 0}, "proj")
        self.assertIn("1 errors, 0 warnings", md)
        self.assertIn("gone \\| pipe", md)
        gl = doctor.gitlab_report(findings)
        self.assertEqual(gl[0]["severity"], "major")
        self.assertEqual(gl[0]["location"]["lines"]["begin"], 3)
        self.assertEqual(len(gl[0]["fingerprint"]), 40)


class DoctorRobustnessTest(unittest.TestCase):
    def test_unreadable_file_warns_instead_of_crashing(self):
        import os
        import stat
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), {**BASE,
                                            "main.gd": "extends Node\n"})
            target = root / "main.gd"
            target.chmod(0)
            try:
                if os.access(target, os.R_OK):
                    self.skipTest("running as root; chmod has no effect")
                findings, _ = doctor.diagnose(root)
            finally:
                target.chmod(stat.S_IRUSR | stat.S_IWUSR)
            self.assertIn("unreadable-file",
                          [f.code for f in findings])


class DoctorLineNumbersTest(unittest.TestCase):
    """Finding.line threading: scan sites record 1-based lines and
    every output format carries them; baseline keys stay line-free."""

    FILES = {**BASE, "main.gd": (
        "extends Node\n"                                    # 1
        "\n"                                                # 2
        'const A = preload("res://gone.tscn")\n'            # 3
        "\n"                                                # 4
        "func f():\n"                                       # 5
        '\tInput.is_action_pressed("jump")\n'                # 6
        '\tget_tree().get_nodes_in_group("enemies")\n'       # 7
        '\temit_signal("nope")\n'                            # 8
        '\tOS.has_feature("bogus_tag")\n'                    # 9
    )}

    def diagnose_files(self, files, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), files)
            return doctor.diagnose(root, **kwargs)

    def test_script_and_cross_file_lines(self):
        findings, _ = self.diagnose_files(self.FILES)
        lines = {f.code: f.line for f in findings}
        self.assertEqual(lines["missing-script-load"], 3)
        self.assertEqual(lines["undefined-input-action"], 6)
        self.assertEqual(lines["undefined-group"], 7)
        self.assertEqual(lines["undefined-signal"], 8)
        self.assertEqual(lines["undefined-feature-tag"], 9)

    def test_scene_and_project_lines(self):
        files = {**BASE,
                 "project.godot": BASE["project.godot"].replace(
                     "res://main.tscn", "res://gone.tscn"),
                 "main.tscn": (
                     '[gd_scene load_steps=2 format=3 uid="uid://main0001"]\n'  # 1
                     "\n"                                                        # 2
                     '[ext_resource type="Script" path="res://gone.gd" id="1"]\n'  # 3
                     "\n"                                                        # 4
                     '[node name="Main" type="Node"]\n'                          # 5
                     "\n"                                                        # 6
                     '[node name="Kid" type="Node" parent="."]\n'                # 7
                     "\n"                                                        # 8
                     '[node name="Kid" type="Node" parent="."]\n'                # 9
                     "\n"                                                        # 10
                     '[connection signal="ready" from="Nope" to="." '
                     'method="_on_ready"]\n'                                     # 11
                 )}
        findings, _ = self.diagnose_files(files)
        lines = {f.code: f.line for f in findings}
        self.assertEqual(lines["missing-main-scene-file"], 6)
        self.assertEqual(lines["missing-ext-resource"], 3)
        self.assertEqual(lines["duplicate-node-name"], 9)
        self.assertEqual(lines["undefined-connection-node"], 11)

    def test_shader_and_csharp_lines(self):
        files = {**BASE,
                 "s.gdshader": 'shader_type canvas_item;\n\n'
                               '#include "res://gone.gdshaderinc"\n',
                 "C.cs": "using Godot;\n\npublic class C {\n"
                         '  void F() { GD.Load("res://gone.tscn"); }\n}\n'}
        findings, _ = self.diagnose_files(files)
        lines = {(f.code, f.file): f.line for f in findings}
        self.assertEqual(lines[("missing-shader-include", "s.gdshader")], 3)
        self.assertEqual(lines[("missing-script-load", "C.cs")], 4)

    def test_all_output_formats_carry_line(self):
        import io
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), self.FILES)
            findings, stats = doctor.diagnose(root)
            by_code = {f.code: f for f in findings}
            load = by_code["missing-script-load"]
            self.assertIn("file=main.gd,line=3,",
                          doctor.github_annotation(load))
            report = doctor.sarif_report(findings)
            starts = {r["ruleId"]: r["locations"][0]["physicalLocation"]
                      ["region"]["startLine"]
                      for r in report["runs"][0]["results"]}
            self.assertEqual(starts["missing-script-load"], 3)
            self.assertEqual(starts["undefined-input-action"], 6)
            self.assertIn("main.gd:3",
                          doctor.html_report(findings, stats, str(root)))
            for fmt, needle in (("text", "main.gd:3:"),
                                ("json", '"line": 3')):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    doctor.main([str(root), "--format", fmt])
                self.assertIn(needle, buf.getvalue())

    def test_file_level_finding_has_no_line(self):
        findings, _ = self.diagnose_files(
            {**BASE, "dead.gd": "extends Node\n"}, orphans=True)
        orphan = [f for f in findings if f.code == "orphan-file"]
        self.assertEqual(len(orphan), 1)
        self.assertIsNone(orphan[0].line)
        self.assertNotIn("line=", doctor.github_annotation(orphan[0]))
        report = doctor.sarif_report(orphan)
        physical = (report["runs"][0]["results"][0]["locations"][0]
                    ["physicalLocation"])
        # region/startLine are optional in SARIF 2.1.0: a file-level
        # finding omits region instead of inventing line 1.
        self.assertNotIn("region", physical)
        self.assertEqual(physical["artifactLocation"]["uri"], "dead.gd")

    def test_config_lines_skip_comments_and_earlier_keys(self):
        # The same value in a comment, an earlier key, a second
        # autoload and a commented-out editor_plugins line must not
        # steal the line number of the real definition.
        files = {**BASE, "project.godot": (
            "config_version=5\n"                                   # 1
            "\n"                                                   # 2
            '; config/name="New Game Project" '
            'run/main_scene="res://gone.tscn"\n'                   # 3
            "[application]\n"                                      # 4
            'config/name="New Game Project"\n'                     # 5
            'config/icon="res://gone.tscn"\n'                      # 6
            'run/main_scene="res://gone.tscn"\n'                   # 7
            "[autoload]\n"                                         # 8
            'Save="*res://gone.gd"\n'                              # 9
            'Load="*res://gone.gd"\n'                              # 10
            "[editor_plugins]\n"                                   # 11
            '; enabled=PackedStringArray('
            '"res://addons/x/plugin.cfg")\n'                       # 12
            'enabled=PackedStringArray('
            '"res://addons/x/plugin.cfg")\n'                       # 13
        )}
        findings, _ = self.diagnose_files(files)
        lines = {}
        for f in findings:
            lines.setdefault(f.code, []).append(f.line)
        self.assertEqual(lines["placeholder-project-name"], [5])
        self.assertEqual(lines["missing-icon"], [6])
        self.assertEqual(lines["missing-main-scene-file"], [7])
        self.assertEqual(lines["missing-autoload"], [9, 10])
        self.assertEqual(lines["missing-editor-plugin"], [13])

    def test_multi_preset_lines_are_section_scoped(self):
        # Identical include_filter/password lines in two presets, and
        # a comment quoting the second preset's header, must resolve
        # to each preset's own section.
        files = {**BASE, "export_presets.cfg": (
            '; [preset.1] include_filter="*.bin" password="x"\n'   # 1
            "[preset.0]\n"                                         # 2
            'name="Windows"\n'                                     # 3
            'include_filter="*.bin"\n'                             # 4
            "[preset.0.options]\n"                                 # 5
            'password="aaa"\n'                                     # 6
            "[preset.1]\n"                                         # 7
            'name="Windows"\n'                                     # 8
            'include_filter="*.bin"\n'                             # 9
            "[preset.1.options]\n"                                 # 10
            'password="bbb"\n'                                     # 11
        )}
        findings, _ = self.diagnose_files(files)
        lines = {}
        for f in findings:
            lines.setdefault(f.code, []).append(f.line)
        self.assertEqual(lines["export-include-no-match"], [4, 9])
        self.assertEqual(lines["secret-in-config"], [6, 11])
        # Duplicate findings point at the second occurrence.
        self.assertEqual(lines["duplicate-export-preset"], [7])

    def test_duplicate_preset_line_uses_file_order_not_lexicographic(self):
        # "preset.10" < "preset.2" as text, so lexicographic section
        # order attributed the duplicate to the earlier preset and
        # listed the sections backwards. File (header-line) order
        # decides which occurrence is the redundant second one.
        def duplicate(presets):
            files = {**BASE, "export_presets.cfg": presets}
            findings, _ = self.diagnose_files(files)
            found = [f for f in findings
                     if f.code == "duplicate-export-preset"]
            self.assertEqual(len(found), 1)
            return found[0]

        found = duplicate(
            "[preset.2]\n"            # 1
            'name="Windows"\n'        # 2
            "[preset.2.options]\n"    # 3
            "[preset.10]\n"           # 4
            'name="Windows"\n'        # 5
            "[preset.10.options]\n")  # 6
        self.assertEqual(found.line, 4)
        self.assertTrue(found.message.endswith("preset.2, preset.10"))

        # Sections physically out of numeric order: the second header
        # in the file is still the redundant occurrence.
        found = duplicate(
            "[preset.10]\n"           # 1
            'name="Windows"\n'        # 2
            "[preset.10.options]\n"   # 3
            "[preset.2]\n"            # 4
            'name="Windows"\n'        # 5
            "[preset.2.options]\n")   # 6
        self.assertEqual(found.line, 4)
        self.assertTrue(found.message.endswith("preset.10, preset.2"))

    def test_gdextension_and_plugin_lines_skip_comments(self):
        files = {**BASE,
                 "lib.gdextension": (
                     '; linux.x86_64="res://bin/gone.so"\n'        # 1
                     "[libraries]\n"                               # 2
                     'linux.x86_64="res://bin/gone.so"\n'          # 3
                     "[dependencies]\n"                            # 4
                     'linux.x86_64="res://bin/other.so"\n'),       # 5
                 "addons/x/plugin.cfg": (
                     "[plugin]\n"                                  # 1
                     'description="run main.gd to start"\n'         # 2
                     'script="main.gd"\n')}                        # 3
        findings, _ = self.diagnose_files(files)
        lines = {(f.code, f.reference): f.line for f in findings}
        self.assertEqual(
            lines[("missing-gdextension-library", "res://bin/gone.so")], 3)
        self.assertEqual(
            lines[("missing-gdextension-library", "res://bin/other.so")], 5)
        self.assertEqual(lines[("missing-plugin-script", "main.gd")], 3)

    def test_duplicate_uid_and_class_point_at_second_owner(self):
        files = {**BASE,
                 "other.tscn": "\n[gd_scene format=3 "
                               'uid="uid://main0001"]\n',
                 "zzz.tscn": '[gd_scene format=3 uid="uid://main0001"]\n',
                 "a.gd": "class_name Hero\nextends Node\n",
                 "b.gd": "@tool\nclass_name Hero\nextends Node2D\n"}
        findings, _ = self.diagnose_files(files)
        dup_uid = [f for f in findings if f.code == "duplicate-uid"]
        self.assertEqual([(f.file, f.line) for f in dup_uid],
                         [("other.tscn", 2)])
        dup_class = [f for f in findings
                     if f.code == "duplicate-class-name"]
        self.assertEqual([(f.file, f.line) for f in dup_class],
                         [("b.gd", 2)])

    def test_duplicate_input_binding_ignores_comments(self):
        files = {**BASE, "project.godot": (
            "config_version=5\n"                                   # 1
            "\n"                                                   # 2
            "[application]\n"                                      # 3
            'config/name="Demo"\n'                                 # 4
            'run/main_scene="res://main.tscn"\n'                   # 5
            "\n"                                                   # 6
            "[input]\n"                                            # 7
            '; old bindings: "physical_keycode":32 '
            '"physical_keycode":99\n'                              # 8
            "jump={\n"                                             # 9
            '"deadzone": 0.5,\n'                                   # 10
            '"events": [Object(InputEventKey,'
            '"physical_keycode":32)]\n'                            # 11
            "}\n"                                                  # 12
            "fire={\n"                                             # 13
            '"deadzone": 0.5,\n'                                   # 14
            '"events": [Object(InputEventKey,'
            '"physical_keycode":32)]\n'                            # 15
            "}\n"                                                  # 16
            "dash={\n"                                             # 17
            '"deadzone": 0.5,\n'                                   # 18
            '"events": [Object(InputEventKey,'
            '"physical_keycode":99)]\n'                            # 19
            "}\n"                                                  # 20
        )}
        findings, _ = self.diagnose_files(files)
        dup = [f for f in findings if f.code == "duplicate-input-binding"]
        # Only the real 32/32 pair; the commented 99 creates nothing,
        # and the line is the second real occurrence, not the comment.
        self.assertEqual([f.line for f in dup], [15])

    def test_sarif_fingerprints_distinguish_same_key_findings(self):
        import hashlib
        def finding(line):
            return doctor.Finding(
                "error", "missing-script-load", "main.gd",
                "res://gone.tscn", "referenced file does not exist",
                line=line)
        findings = [finding(9), finding(3), finding(3)]
        report = doctor.sarif_report(findings)
        fps = [r["partialFingerprints"]["godotProjectDoctor/v1"]
               for r in report["runs"][0]["results"]]
        self.assertEqual(len(set(fps)), 3)
        legacy = hashlib.sha256(
            b"missing-script-load|main.gd|res://gone.tscn").hexdigest()
        # First occurrence in line order keeps the legacy hash;
        # later ones are suffixed, regardless of input order.
        self.assertEqual(sorted(fps),
                         sorted([legacy, legacy + ":2", legacy + ":3"]))
        reversed_report = doctor.sarif_report(findings[::-1])
        reversed_fps = [
            r["partialFingerprints"]["godotProjectDoctor/v1"]
            for r in reversed_report["runs"][0]["results"]]
        self.assertEqual(sorted(reversed_fps), sorted(fps))

    def test_baseline_key_ignores_line(self):
        # A baseline written before line numbers existed (no line key)
        # still suppresses, and new baselines do not record lines, so
        # moving code within a file does not resurrect findings.
        with tempfile.TemporaryDirectory() as tmp:
            root = make_project(Path(tmp), self.FILES)
            baseline_path = Path(tmp) / "baseline.json"
            baseline_path.write_text(json.dumps({"version": 1, "findings": [
                {"code": "missing-script-load", "file": "main.gd",
                 "reference": "res://gone.tscn", "count": 1}]}),
                encoding="utf-8")
            findings, _ = doctor.diagnose(
                root, baseline=doctor.load_baseline(baseline_path))
            self.assertNotIn("missing-script-load",
                             [f.code for f in findings])
            self.assertEqual(
                doctor.finding_key(doctor.Finding(
                    "error", "c", "f.gd", "r", "m", line=42)),
                ("c", "f.gd", "r"))
            out = Path(tmp) / "written.json"
            doctor.write_baseline(out, findings)
            for entry in json.loads(out.read_text())["findings"]:
                self.assertNotIn("line", entry)


class UpgradeFixesTest(unittest.TestCase):
    REPO = Path(__file__).resolve().parent.parent

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = make_project(self.tmp / "game", BASE)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = doctor.main([str(self.root), *argv])
        return code, out.getvalue(), err.getvalue()

    # --write-baseline must not destroy other files

    def test_write_baseline_refuses_foreign_file(self):
        victims = {
            "notes.txt": "my notes",
            "package.json": '{"name": "game"}',
            "other.json": '{"tool": "other-tool 1.0", "findings": []}',
            "list.json": "[]",
            "deep.json": "[" * 100000,
        }
        for name, content in victims.items():
            with self.subTest(name=name):
                victim = self.tmp / name
                victim.write_text(content, encoding="utf-8")
                code, _, err = self.run_main("--write-baseline", str(victim))
                self.assertEqual(code, 2)
                self.assertIn("--force", err)
                self.assertEqual(victim.read_text(encoding="utf-8"), content)

    def test_write_baseline_force_replaces_foreign_file(self):
        victim = self.tmp / "notes.txt"
        victim.write_text("my notes", encoding="utf-8")
        code, _, _ = self.run_main("--write-baseline", str(victim), "--force")
        self.assertEqual(code, 0)
        self.assertEqual(doctor.load_baseline(victim), {})

    def test_write_baseline_regenerates_own_and_empty_files(self):
        target = self.tmp / "baseline.json"
        target.write_text("", encoding="utf-8")
        for _ in range(2):
            self.assertEqual(
                self.run_main("--write-baseline", str(target))[0], 0)
        data = json.loads(target.read_text(encoding="utf-8"))
        data["tool"] = "godot-project-doctor 1.0.0"
        target.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(
            self.run_main("--write-baseline", str(target))[0], 0)

    def test_write_baseline_unwritable_target_is_reported(self):
        code, _, err = self.run_main(
            "--write-baseline", str(self.tmp / "missing" / "b.json"))
        self.assertEqual(code, 2)
        self.assertIn("cannot write baseline", err)

    # config file accepts every output format

    def test_config_accepts_every_format(self):
        for fmt in doctor.OUTPUT_FORMATS:
            with self.subTest(format=fmt):
                (self.root / "doctor.json").write_text(
                    json.dumps({"format": fmt}), encoding="utf-8")
                self.assertEqual(self.run_main()[0], 0)
        (self.root / "doctor.json").write_text(
            '{"format": "yaml"}', encoding="utf-8")
        self.assertEqual(self.run_main()[0], 2)

    def test_readmes_list_every_format(self):
        for readme in self.REPO.glob("README*.md"):
            text = readme.read_text(encoding="utf-8")
            for fmt in ("markdown", "gitlab"):
                self.assertIn(fmt, text, readme.name)

    def test_redirected_output_survives_legacy_code_page(self):
        (self.root / "main.gd").write_text(
            'var a = load("res://\uadf8\ub9bc.png")\n', encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-B", str(self.REPO / "godot_project_doctor.py"),
             str(self.root)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"})
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("\uadf8\ub9bc.png", proc.stdout.decode("utf-8"))

    # malformed input must not hang: each of these took minutes or more

    def assert_scans_quickly(self, files):
        make_project(self.root, files)
        start = time.monotonic()
        doctor.diagnose(self.root, node_paths=True, orphans=True)
        self.assertLess(time.monotonic() - start, 20)

    def test_malformed_scenes_scan_in_linear_time(self):
        size = 1_000_000
        units = ("[ext_resource ", "[sub_resource ", "groups=[",
                 "_data={", "a", "[connection x\n", "[node a\n")
        self.assert_scans_quickly({
            f"bad{i}.tscn": "[gd_scene]\n" + unit * (size // len(unit))
            for i, unit in enumerate(units)})
        self.assert_scans_quickly({
            "ws.tscn": "[node " + " " * size,
            "conn.tscn": "[connection " + " " * size})

    def test_malformed_code_scans_in_linear_time(self):
        size = 1_000_000
        self.assert_scans_quickly({
            "bus.gd": "set_bus_name(" * (size // 13),
            "tr.gd": 'tr("a") ' * (size // 8),
            "blank.gdshader": "\n" * size,
            "generic.cs": "GD.Load<" * (size // 8),
            "project.godot": BASE["project.godot"] + "[input]\n"
                             + "a={\n" * (size // 4)})

    def test_last_closed_tag_before_truncation_is_still_checked(self):
        make_project(self.root, {"cut.tscn": (
            "[gd_scene format=3]\n"
            '[ext_resource path="res://gone.png" id="1"]\n'
            '[ext_resource path="res://cut')})
        findings, _ = doctor.diagnose(self.root)
        self.assertEqual(
            [(f.reference, f.line) for f in findings
             if f.code == "missing-ext-resource"], [("res://gone.png", 2)])

    # action.yml

    def action_script(self):
        text = (self.REPO / "action.yml").read_text(encoding="utf-8")
        return textwrap.dedent(text.split("run: |\n", 1)[1])

    def test_action_does_not_interpolate_into_script(self):
        self.assertNotIn("${{", self.action_script())

    @unittest.skipIf(os.name == "nt", "bash on PATH may be WSL")
    @unittest.skipUnless(shutil.which("bash"), "needs bash")
    def test_action_passes_inputs_as_plain_arguments(self):
        # A stand-in script records the arguments it was given.
        recorder = self.tmp / "record.py"
        recorder.write_text(
            "import json, sys\nprint(json.dumps(sys.argv[1:]))\n"
            "sys.exit(1)\n", encoding="utf-8")
        bindir = self.tmp / "bin"
        bindir.mkdir()
        (bindir / "python").symlink_to(sys.executable)
        marker = self.tmp / "pwned"
        project = f'my "game"; touch {marker} #'
        args = (f"--strict --exclude 'my addons/*' $(touch {marker}) "
                f"; touch {marker}")
        proc = subprocess.run(
            ["bash", "-e", "-c", self.action_script()], cwd=self.tmp,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env={**os.environ, "GPD_SCRIPT": str(recorder),
                 "GPD_PROJECT": project, "GPD_ARGS": args,
                 "PATH": str(bindir) + os.pathsep + os.environ["PATH"]})
        self.assertEqual(proc.returncode, 1, proc.stderr)
        argv = json.loads(proc.stdout)
        self.assertEqual(argv[:4],
                         [project, "--strict", "--exclude", "my addons/*"])
        self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
