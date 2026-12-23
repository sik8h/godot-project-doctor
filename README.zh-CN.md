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
| 项目设置中其他 `res://` 路径不存在（翻译、音频总线布局、启动画面、主题等——有些会被 Godot 静默忽略） | 警告 |
| `.tscn` / `.tres` 中的 `ext_resource` 路径不存在，包括相对路径（`./foo.png`） | 错误 |
| `.gd` 中的 `preload("res://…")` / `load("res://…")` 字面量和相对 preload 不存在 | 错误 |
| UID 重复（文件头 + `.uid` + `.import`）、指向与路径不同文件的 `ext_resource` UID、无法解析的 `uid://` 引用 | 错误 |
| 与目标文件声明 UID 不一致的过期 `ext_resource` UID（Godot 会回退到路径） | 警告 |
| 没有任何文件声明的 UID（只存在于本地 `.godot` 缓存，新克隆时会损坏）、孤立的 `.uid` 文件 | 警告 |
| `class_name` 全局名重复 | 错误 |
| 与自动加载同名的 `class_name` | 警告 |
| 既未在 `[input]` 中定义、也未通过 `InputMap.add_action()` 添加的输入动作字符串 | 警告 |
| 脚本之间的 `preload` 循环（不受支持的循环依赖） | 警告 |
| 仅大小写不同的路径（`Hero.png` 与 `hero.png`——在 Linux/Steam Deck 上会损坏） | 警告 |
| 同一文件夹中仅大小写不同的文件名；Windows 不安全的文件名（保留名、末尾的点/空格、非法字符） | 错误 |
| 源文件已消失的 `.import`；被引用却没有 `.import` 的资源（新克隆时会重新生成设置和 UID） | 警告 |
| `.gitignore` 未覆盖 `.godot/`，或隐藏了应纳入版本控制的 `.uid` / `.import` 文件 | 警告 |
| 没有对应定义的 `ExtResource("id")` / `SubResource("id")` 引用、`ext_resource` id 重复 | 错误 |
| 编辑器插件 `plugin.cfg` 指向的脚本文件不存在 | 错误 |
| 着色器 `#include` 缺失、包含 `.gdshader`（只允许 `.gdshaderinc`）、包含循环 | 错误 |
| C# `GD.Load` / `ResourceLoader.Load` 的 `res://` 字面量不存在 | 错误 |
| 被查询却从未定义的组名 | 警告 |
| 翻译 CSV 中不存在的 `tr()` / `tr_n()` 键、CSV 键重复 | 警告 |
| 导出预设名称重复、缺少选项节、`include_filter` 模式匹配不到任何文件 | 警告 |
| 引用了任何总线布局中都没有、也从未用 `set_bus_name()` 创建的音频总线（用计算出的名称创建总线时跳过此检查） | 警告 |
| 对脚本及其基类脚本都未声明的信号调用 `emit_signal()` | 警告 |
| 使用 `--orphans` 时：从主场景、自动加载、设置、插件和导出过滤器都到达不了的文件（排除 `tests/`） | 警告 |
| 场景 `[connection]` 指向目标/源节点脚本上不存在的方法或信号 | 警告 |
| `play("...")`/`queue("...")` 的动画在任何动画库或精灵帧中都没有定义 | 警告 |
| `config_version` 不是 5（不是 Godot 4 项目） | 警告 |
| 使用 `--max-file-size MB` 时：超过上限的文件 | 警告 |
| 脚本、场景或 `project.godot` 中残留的 git 合并冲突标记 | 错误 |
| 场景内同级节点名称重复 | 错误 |
| `.connect(_on_...)` / `Callable(self, "...")` 的目标在继承链的任何脚本中都没有定义 | 警告 |
| 使用 `--duplicates` 时：内容完全相同的文件 | 警告 |
| 使用 `--node-paths` 时：在附加该脚本的任何场景中都不存在的 `$Node` / `get_node("...")` 路径 | 警告 |
| 写入 `res://`（`FileAccess.open(..., WRITE)`、`ResourceSaver.save(..., "res://…")`）— 导出后只读，`@tool` 脚本除外 | 错误 |
| `export_presets.cfg` / `project.godot` 中保存的非空密码/密钥（不打印值） | 错误 |
| 既非内置、也不在任何预设 `custom_features` 中的 `OS.has_feature("...")` 标签 | 警告 |
| 同一场景中两个节点使用相同唯一名（`%Name` 歧义） | 错误 |
| `.gdextension` 库/依赖路径缺失 | 错误 |
| 同一物理按键绑定到多个输入操作 | 警告 |
| 项目名称仍为 Godot 默认值（New Game Project） | 警告 |

默认跳过 `res://addons`（第三方代码）；传入 `--include-addons` 可一并扫描。
`project.godot` 中指向 addons 的引用（自动加载、插件）始终会被检查。
包含 `.gdignore` 文件的文件夹不会被扫描，与 Godot 的行为一致。

## 用法

```bash
# 无需安装：
python3 godot_project_doctor.py path/to/your-godot-project

# 或安装控制台脚本：
pip install .
godot-project-doctor path/to/your-godot-project --strict
```

选项：`--format text|json|github|sarif|html|markdown|gitlab`（`--json` 为简写；`github`
输出 GitHub Actions 注释，`sarif` 输出用于代码扫描上传的 SARIF 2.1.0，
`markdown` 输出适合作业摘要的表格，`gitlab` 输出 GitLab Code Quality 报告）、
`--strict`（警告也视为失败）、`--include-addons`、`--ignore CODE`
（可重复）、`--exclude GLOB`（可重复）、`--baseline FILE` /
`--write-baseline FILE`（记录已知问题，只让新问题失败；过期的基线
条目会被报告；已有文件若不是基线，只有加 `--force` 才会覆盖）、`--orphans`（可选的不可达文件报告）、
`--max-file-size MB`、`--duplicates`、`--node-paths`、`--all`
（全部可选检查）、`--config FILE`（JSON；项目根目录的 `doctor.json`
会自动读取，命令行优先）、`--quiet`、`--version`。

当检查知道位置时，结果会带有从 1 开始的行号（文本 `file:line`、GitHub 注释 `line=`、SARIF `startLine`、JSON `line`、HTML `File:line`）；文件级结果（孤立文件、文件名风险、循环等）没有行号。baseline 键仍为 (code, file, reference)，因此旧 baseline 继续匹配，在文件内移动代码也不会使已记录的结果重新出现。 重复类结果指向第二个及以后的冗余出现位置（所有所有者都会在消息中列出）。在 SARIF 输出中，没有行号的结果会省略 `region`，而不是虚构第 1 行；共享 (code, file, reference) 键的结果会通过 `:N` 出现序号后缀获得不同的 `partialFingerprints`。

退出码：`0` 无问题 · `1` 发现问题 · `2` 未找到 `project.godot`。

损坏项目上的输出示例：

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

或者直接运行脚本：

```yaml
- uses: actions/checkout@v4
- uses: actions/setup-python@v5
- run: python3 godot_project_doctor.py . --strict --format github
```

作为 [pre-commit](https://pre-commit.com) 钩子：

```yaml
- repo: https://github.com/sik8h/godot-project-doctor
  rev: v1.5.0
  hooks:
    - id: godot-project-doctor
      args: [--strict]
```

要在已有问题的项目上采用？先用 `--write-baseline baseline.json` 记录一次并提交该文件，
再在 CI 中使用 `--baseline baseline.json --strict`，这样只有新问题才会失败。

## 限制

- 仅做静态分析：动态拼接的路径（`load("res://" + name)`）不在检查范围内。
  C# 仅检查 `res://` / `uid://` 加载字面量。
- 不解析二进制场景/资源（`.scn`、`.res`）。Godot 的文本格式
  （`.tscn`、`.tres`）是默认格式，可完整覆盖。
- Godot 的 63 个内置 `ui_*` 动作会被豁免；不在列表中的 `ui_*` 名称会作为
  疑似拼写错误发出警告。插件或 C# 代码添加的动作无法看到
  （可用 `--include-addons` 扫描插件）。
- 不分析 `class_name` 引用循环和三引号字符串中的调用。

## 开发

```bash
python3 -m unittest discover -s tests   # 128 个测试，仅用标准库
python3 godot_project_doctor.py example-project
```

## 许可证

MIT——见 [LICENSE](LICENSE)。
