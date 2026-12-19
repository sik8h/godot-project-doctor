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
| その他のプロジェクト設定の `res://` パスが存在しない（翻訳、オーディオバスレイアウト、ブートスプラッシュ、テーマなど。一部は Godot が黙って無視します） | 警告 |
| `.tscn` / `.tres` の `ext_resource` パスが存在しない（`./foo.png` のような相対パスを含む） | エラー |
| `.gd` の `preload("res://…")` / `load("res://…")` リテラルと相対 preload が存在しない | エラー |
| UID の重複（ヘッダー + `.uid` + `.import`）、パスとは別のファイルを指す `ext_resource` UID、どこにも解決できない `uid://` 参照 | エラー |
| 対象ファイルの宣言 UID と食い違う古い `ext_resource` UID（Godot はパスにフォールバックします） | 警告 |
| どのファイルも宣言していない UID（ローカルの `.godot` キャッシュにしかなく、新規クローンで壊れます）、孤立した `.uid` ファイル | 警告 |
| `class_name` グローバルの重複 | エラー |
| オートロードと同じ名前の `class_name` | 警告 |
| `[input]` にも `InputMap.add_action()` にも定義がない入力アクション文字列 | 警告 |
| スクリプト間の `preload` 循環（サポートされない循環依存） | 警告 |
| 大文字・小文字だけが異なるパス（`Hero.png` と `hero.png` — Linux / Steam Deck で壊れます） | 警告 |
| 同じフォルダーで大文字・小文字だけが異なるファイル名、Windows で使えないファイル名（予約名、末尾のドット／空白、禁止文字） | エラー |
| ソースが消えた `.import`、参照されているのに `.import` がないアセット（新規クローンで設定と UID が再生成されます） | 警告 |
| `.gitignore` が `.godot/` をカバーしていない、またはバージョン管理に入れるべき `.uid` / `.import` を隠している | 警告 |
| 定義のない `ExtResource("id")` / `SubResource("id")` 参照、`ext_resource` id の重複 | エラー |
| エディタープラグイン `plugin.cfg` のスクリプトファイルが存在しない | エラー |
| シェーダー `#include` の欠落、`.gdshader` のインクルード（`.gdshaderinc` のみ可）、インクルード循環 | エラー |
| C# の `GD.Load` / `ResourceLoader.Load` の `res://` リテラルが存在しない | エラー |
| 問い合わせるのに定義されていないグループ名 | 警告 |
| 翻訳 CSV にない `tr()` / `tr_n()` キー、CSV キーの重複 | 警告 |
| エクスポートプリセット名の重複、オプションセクションの欠落、どのファイルにも一致しない `include_filter` パターン | 警告 |
| バスレイアウトに無く `set_bus_name()` でも作られないオーディオバスへの参照（計算された名前でバスを作る場合は検査を省略） | 警告 |
| スクリプトと基底スクリプトのどこにも宣言されていないシグナルの `emit_signal()` | 警告 |
| `--orphans` 使用時：メインシーン・オートロード・設定・プラグイン・エクスポートフィルターから到達できないファイル（`tests/` は除外） | 警告 |
| 対象／送信元ノードのスクリプトに存在しないメソッド・シグナルへのシーン `[connection]` | 警告 |
| どのアニメーションライブラリ・スプライトフレームにも無い `play("...")`／`queue("...")` のアニメーション | 警告 |
| `config_version` が 5 以外（Godot 4 プロジェクトではない） | 警告 |
| `--max-file-size MB` 使用時：上限を超えるファイル | 警告 |
| スクリプト・シーン・`project.godot` に残った git マージ競合マーカー | エラー |
| シーン内の兄弟ノード名の重複 | エラー |
| 継承チェーンのどのスクリプトにも定義されていない `.connect(_on_...)`／`Callable(self, "...")` の対象 | 警告 |
| `--duplicates` 使用時：内容が同一のファイル | 警告 |
| `--node-paths` 使用時：スクリプトが付いたどのシーンにも無い `$Node`／`get_node("...")` パス | 警告 |
| `res://` への書き込み（`FileAccess.open(..., WRITE)`、`ResourceSaver.save(..., "res://…")`）— エクスポート後は読み取り専用、`@tool` は除外 | エラー |
| `export_presets.cfg`／`project.godot` に保存された空でないパスワード・キー（値は表示しない） | エラー |
| 組み込みでもどのプリセットの `custom_features` にも無い `OS.has_feature("...")` タグ | 警告 |

`res://addons` はデフォルトでスキップされます（サードパーティ製コードのため）。
`--include-addons` を渡すとスキャン対象に含められます。
`project.godot` から addons を指す参照（オートロード、プラグイン）は
常にチェックされます。`.gdignore` ファイルのあるフォルダーは Godot と
同様にスキャンしません。

## 使い方

```bash
# インストール不要:
python3 godot_project_doctor.py path/to/your-godot-project

# またはコンソールスクリプトをインストール:
pip install .
godot-project-doctor path/to/your-godot-project --strict
```

オプション: `--format text|json|github|sarif|html`（`--json` は短縮形。
`github` は GitHub Actions の注釈、`sarif` はコードスキャニング用の
SARIF 2.1.0）、`--strict`（警告でも失敗）、`--include-addons`、
`--ignore CODE`（繰り返し可）、`--exclude GLOB`（繰り返し可）、
`--baseline FILE` / `--write-baseline FILE`（既知の検出を記録し、新規
のみ失敗させる。古いベースライン項目は報告されます）、`--orphans`
（到達できないファイルの報告、任意）、`--max-file-size MB`、
`--duplicates`、`--node-paths`、`--all`（任意検査すべて）、
`--config FILE`（JSON。プロジェクトルートの `doctor.json` は自動で
読まれ、コマンドラインが優先）、`--quiet`、`--version`。

終了コード: `0` 問題なし · `1` 検出あり · `2` `project.godot` が見つからない。

壊れたプロジェクトでの出力例:

```
ERROR   [missing-ext-resource] main.tscn: res://art/gone.png — referenced file does not exist
ERROR   [missing-autoload] project.godot: res://autoload/save.gd — referenced file does not exist
WARNING [case-mismatch] main.gd: res://art/hero.png — path casing differs from disk (res://art/Hero.png); breaks on case-sensitive filesystems
scanned 12 scenes, 3 resources, 20 scripts, 2 C# scripts, 3 shaders, 40 imports, 55 uids
2 errors, 1 warnings
```

## CI

```yaml
- uses: actions/checkout@v4
- uses: actions/setup-python@v5
- run: python3 godot_project_doctor.py . --strict
```

## 制限事項

- 静的解析のみです。動的に組み立てたパス（`load("res://" + name)`）は
  チェックしません。C# は `res://` / `uid://` のロードリテラルのみ検査します。
- バイナリのシーン／リソース（`.scn`、`.res`）は解析しません。Godot の
  テキスト形式（`.tscn`、`.tres`）がデフォルトであり、完全にカバーします。
- Godot の組み込み `ui_*` アクション63件は除外し、一覧にない `ui_*` 名は
  タイプミスとして警告します。アドオンや C# コードが追加するアクションは
  見えません（`--include-addons` で検査可能）。
- `class_name` の参照循環と三重引用符文字列内の呼び出しは解析しません。

## 開発

```bash
python3 -m unittest discover -s tests   # テスト96件、標準ライブラリのみ
python3 godot_project_doctor.py example-project
```

## ライセンス

MIT — [LICENSE](LICENSE) を参照してください。
