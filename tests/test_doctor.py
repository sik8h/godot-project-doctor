"""Tests for godot-project-doctor. Run: python3 -m unittest discover -s tests"""

import json
import sys
import tempfile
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
                 "main.tscn": (
                     '[gd_scene load_steps=2 format=3 uid="uid://main0001"]\n'
                     '[ext_resource type="Texture2D" path="res://art/hero.png" id="1"]\n')}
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


if __name__ == "__main__":
    unittest.main()
