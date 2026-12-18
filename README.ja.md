# godot-project-doctor

[English](README.md) | [한국어](README.ko.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [Español](README.es.md)

Godot 4 プロジェクトの壊れた `res://` 参照を、エンジンを実行せずに
**エクスポート前**に検出します。Python 3 標準ライブラリのみで動作し、
依存関係はゼロ、CI で使いやすい終了コードを返します。

メインシーン、オートロード、シーンの `ext_resource`、GDScript の
`preload` が、名前変更や削除で消えたファイルを指していても、Godot は
プロジェクトをそのまま開いてしまいます。問題が表面化するのは、
エクスポート時、チームメイトのマシン、あるいはプレイヤーの手元です。
このツールはプロジェクトのプレーンテキストファイルをスキャンし、
切れた参照をすべて数秒で報告します。

## チェック内容

| チェック | 重要度 |
| --- | --- |
| `project.godot` の `run/main_scene`、オートロード、エディタープラグインのパスが存在しない | エラー |
| `config/icon` が存在しない、`config/name` / `run/main_scene` が未設定 | 警告 |
| `.tscn` / `.tres` の `ext_resource` パスが存在しない | エラー |
| `.gd` の `preload("res://…")` / `load("res://…")` リテラルが存在しない | エラー |
| リソース UID の重複（シーン／リソースのヘッダー + `.uid` ファイル） | エラー |
| 大文字・小文字だけが異なるパス（`Hero.png` と `hero.png` — Linux / Steam Deck で壊れます） | 警告 |
| ソースファイルが消えた `.import` ファイル | 警告 |

`res://addons` はデフォルトでスキップされます（サードパーティ製コードのため）。
`--include-addons` を渡すとスキャン対象に含められます。
`project.godot` から addons を指す参照（オートロード、プラグイン）は
常にチェックされます。

## 使い方

```bash
# インストール不要:
python3 godot_project_doctor.py path/to/your-godot-project

# またはコンソールスクリプトをインストール:
pip install .
godot-project-doctor path/to/your-godot-project --strict
```

オプション: `--json`（機械可読な検出結果）、`--strict`（警告でも失敗）、
`--include-addons`、`--version`。

終了コード: `0` 問題なし · `1` 検出あり · `2` `project.godot` が見つからない。

壊れたプロジェクトでの出力例:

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

## 制限事項

- 静的解析のみです。動的に組み立てたパス（`load("res://" + name)`）や
  C# スクリプトはチェックしません。
- バイナリのシーン／リソース（`.scn`、`.res`）は解析しません。Godot の
  テキスト形式（`.tscn`、`.tres`）がデフォルトであり、完全にカバーします。

## 開発

```bash
python3 -m unittest discover -s tests   # テスト16件、標準ライブラリのみ
python3 godot_project_doctor.py example-project
```

## ライセンス

MIT — [LICENSE](LICENSE) を参照してください。
