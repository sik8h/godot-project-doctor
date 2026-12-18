# godot-project-doctor

[English](README.md) | [한국어](README.ko.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [Español](README.es.md)

在**导出之前**找出 Godot 4 项目中损坏的 `res://` 引用——无需运行引擎。
仅使用 Python 3 标准库，零依赖，退出码适合在 CI 中使用。

即使主场景、自动加载（autoload）、场景的 `ext_resource` 或 GDScript 的
`preload` 指向已被重命名或删除的文件，Godot 也会照常打开项目。问题往往
要到导出时、在队友的电脑上、甚至到了玩家手里才暴露出来。本工具会扫描
项目中的纯文本文件，在数秒内报告所有失效的引用。

## 检查内容

| 检查 | 严重程度 |
| --- | --- |
| `project.godot` 中的 `run/main_scene`、自动加载、编辑器插件路径不存在 | 错误 |
| `config/icon` 不存在，`config/name` / `run/main_scene` 未设置 | 警告 |
| `.tscn` / `.tres` 中的 `ext_resource` 路径不存在 | 错误 |
| `.gd` 中的 `preload("res://…")` / `load("res://…")` 字面量不存在 | 错误 |
| 资源 UID 重复（场景/资源头 + `.uid` 文件） | 错误 |
| 仅大小写不同的路径（`Hero.png` 与 `hero.png`——在 Linux/Steam Deck 上会损坏） | 警告 |
| 源文件已消失的 `.import` 文件 | 警告 |

默认跳过 `res://addons`（第三方代码）；传入 `--include-addons` 可一并扫描。
`project.godot` 中指向 addons 的引用（自动加载、插件）始终会被检查。

## 用法

```bash
# 无需安装：
python3 godot_project_doctor.py path/to/your-godot-project

# 或安装控制台脚本：
pip install .
godot-project-doctor path/to/your-godot-project --strict
```

选项：`--json`（机器可读的检查结果）、`--strict`（警告也视为失败）、
`--include-addons`、`--version`。

退出码：`0` 无问题 · `1` 发现问题 · `2` 未找到 `project.godot`。

损坏项目上的输出示例：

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

## 限制

- 仅做静态分析：动态拼接的路径（`load("res://" + name)`）和 C# 脚本不在检查范围内。
- 不解析二进制场景/资源（`.scn`、`.res`）。Godot 的文本格式
  （`.tscn`、`.tres`）是默认格式，可完整覆盖。

## 开发

```bash
python3 -m unittest discover -s tests   # 16 个测试，仅用标准库
python3 godot_project_doctor.py example-project
```

## 许可证

MIT——见 [LICENSE](LICENSE)。
