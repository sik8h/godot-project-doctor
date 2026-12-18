# godot-project-doctor

[English](README.md) | [한국어](README.ko.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [Español](README.es.md)

Detecta referencias `res://` rotas en un proyecto de Godot 4 **antes** de
exportar, sin ejecutar el motor. Solo usa la biblioteca estándar de
Python 3, cero dependencias y códigos de salida aptos para CI.

Godot abre un proyecto sin problema aunque la escena principal, un autoload,
el `ext_resource` de una escena o un `preload` de GDScript apunte a un
archivo renombrado o eliminado. El problema suele aparecer al exportar, en
la máquina de un compañero o en manos de un jugador. Esta herramienta
escanea los archivos de texto plano del proyecto e informa de cada
referencia colgante en segundos.

## Qué comprueba

| Comprobación | Gravedad |
| --- | --- |
| Rutas de `run/main_scene`, autoloads y plugins del editor en `project.godot` que no existen | error |
| `config/icon` inexistente, `config/name` / `run/main_scene` sin definir | advertencia |
| Rutas `ext_resource` en `.tscn` / `.tres` que no existen | error |
| Literales `preload("res://…")` / `load("res://…")` en `.gd` que no existen | error |
| UID de recurso duplicados (cabeceras de escena/recurso + archivos `.uid`) | error |
| Ruta que solo difiere en mayúsculas/minúsculas (`Hero.png` frente a `hero.png`: se rompe en Linux/Steam Deck) | advertencia |
| Archivo `.import` cuyo archivo de origen ya no existe | advertencia |

`res://addons` se omite por defecto (código de terceros); pasa
`--include-addons` para escanearlo también. Las referencias desde
`project.godot` hacia addons (autoloads, plugins) se comprueban siempre.

## Uso

```bash
# Sin instalación:
python3 godot_project_doctor.py path/to/your-godot-project

# O instala el script de consola:
pip install .
godot-project-doctor path/to/your-godot-project --strict
```

Opciones: `--json` (resultados legibles por máquina), `--strict` (las
advertencias hacen fallar), `--include-addons`, `--version`.

Códigos de salida: `0` sin problemas · `1` hallazgos · `2` no se encontró
`project.godot`.

Salida de ejemplo en un proyecto roto:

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

## Limitaciones

- Solo análisis estático: las rutas construidas dinámicamente
  (`load("res://" + name)`) y los scripts en C# no se comprueban.
- Las escenas/recursos binarios (`.scn`, `.res`) no se analizan. Los
  formatos de texto de Godot (`.tscn`, `.tres`) son los predeterminados y
  están totalmente cubiertos.

## Desarrollo

```bash
python3 -m unittest discover -s tests   # 16 pruebas, solo biblioteca estándar
python3 godot_project_doctor.py example-project
```

## Licencia

MIT: consulta [LICENSE](LICENSE).
