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
| Cualquier otra ruta `res://` en los ajustes del proyecto que no existe (traducciones, layout de buses de audio, pantalla de arranque, tema…; Godot ignora algunas en silencio) | advertencia |
| Rutas `ext_resource` en `.tscn` / `.tres` que no existen, incluidas las relativas (`./foo.png`) | error |
| Literales `preload("res://…")` / `load("res://…")` y preloads relativos en `.gd` que no existen | error |
| UID duplicados (cabeceras + `.uid` + `.import`), UID de `ext_resource` que resuelve a un archivo *distinto* de su ruta, referencias `uid://` que no resuelven a nada | error |
| UID de `ext_resource` obsoleto que no coincide con el declarado por el destino (Godot recurre a la ruta) | advertencia |
| UID que ningún archivo declara (solo existe en la caché local `.godot`: se rompe en un clon nuevo), archivo `.uid` huérfano | advertencia |
| Nombres globales `class_name` duplicados | error |
| `class_name` con el mismo nombre que un autoload | advertencia |
| Literales de acciones de entrada definidos ni en `[input]` ni con `InputMap.add_action()` | advertencia |
| Ciclos de `preload` entre scripts (dependencias cíclicas no soportadas) | advertencia |
| Ruta que solo difiere en mayúsculas/minúsculas (`Hero.png` frente a `hero.png`: se rompe en Linux/Steam Deck) | advertencia |
| Nombres en una carpeta que solo difieren en mayúsculas/minúsculas; nombres no seguros en Windows (nombres reservados, punto/espacio final, caracteres ilegales) | error |
| Archivo `.import` cuyo origen ya no existe; recurso referenciado sin `.import` (los ajustes y el UID se regeneran en un clon nuevo) | advertencia |
| `.gitignore` que no cubre `.godot/`, u oculta archivos `.uid`/`.import` que deben estar en control de versiones | advertencia |
| Referencias `ExtResource("id")` / `SubResource("id")` sin definición, ids de `ext_resource` duplicados | error |
| `plugin.cfg` de editor cuyo archivo de script no existe | error |
| `#include` de shader inexistente, incluir un `.gdshader` (solo se permite `.gdshaderinc`), ciclos de inclusión | error |
| Literales `res://` de `GD.Load` / `ResourceLoader.Load` en C# que no existen | error |
| Grupo consultado pero nunca definido | advertencia |
| Clave de `tr()` / `tr_n()` ausente de los CSV de traducción, claves CSV duplicadas | advertencia |
| Nombre de preset de exportación duplicado, sección de opciones ausente, patrón `include_filter` que no coincide con ningún archivo | advertencia |
| Bus de audio referenciado que no está en ningún layout ni se crea con `set_bus_name()` (se omite si los buses se crean con nombres calculados) | advertencia |
| `emit_signal()` de una señal que el script y sus scripts base nunca declararon | advertencia |
| Con `--orphans`: archivos inalcanzables desde la escena principal, autoloads, ajustes, plugins y filtros de exportación (se excluye `tests/`) | advertencia |
| `[connection]` de escena cuyo método o señal no existe en el script del nodo destino/origen | advertencia |
| Animación de `play("...")`/`queue("...")` no definida en ninguna biblioteca de animaciones ni sprite frames | advertencia |
| `config_version` distinto de 5 (no es un proyecto Godot 4) | advertencia |
| Con `--max-file-size MB`: archivos que superan el límite | advertencia |
| Marcadores de conflicto de merge de git olvidados en scripts, escenas o `project.godot` | error |
| Nombres de nodos hermanos duplicados dentro de una escena | error |
| Destino de `.connect(_on_...)` / `Callable(self, "...")` no definido en ningún script de la cadena | advertencia |
| Con `--duplicates`: archivos con contenido idéntico | advertencia |
| Con `--node-paths`: rutas `$Node` / `get_node("...")` ausentes en toda escena que adjunta el script | advertencia |
| Escribir en `res://` (`FileAccess.open(..., WRITE)`, `ResourceSaver.save(..., "res://…")`) — solo lectura al exportar; scripts `@tool` exentos | error |
| Contraseña/clave no vacía guardada en `export_presets.cfg` / `project.godot` (el valor nunca se imprime) | error |
| Etiqueta `OS.has_feature("...")` que no es integrada ni está en `custom_features` de ningún preset | advertencia |
| Dos nodos en una escena con el mismo nombre único (ambigüedad `%Name`) | error |
| Ruta de biblioteca/dependencia `.gdextension` ausente | error |
| La misma tecla física está asignada a varias acciones de entrada | advertencia |
| El nombre del proyecto sigue siendo el predeterminado de Godot (New Game Project) | advertencia |

`res://addons` se omite por defecto (código de terceros); pasa
`--include-addons` para escanearlo también. Las referencias desde
`project.godot` hacia addons (autoloads, plugins) se comprueban siempre.
Las carpetas con un archivo `.gdignore` no se escanean, igual que en Godot.

## Uso

```bash
# Sin instalación:
python3 godot_project_doctor.py path/to/your-godot-project

# O instala el script de consola:
pip install .
godot-project-doctor path/to/your-godot-project --strict
```

Opciones: `--format text|json|github|sarif|html|markdown|gitlab` (`--json` es un atajo;
`github` emite anotaciones de GitHub Actions, `sarif` emite SARIF 2.1.0
para subir a code scanning, `markdown` una tabla para resúmenes de
trabajos y `gitlab` un informe de GitLab Code Quality), `--strict` (las advertencias hacen fallar),
`--include-addons`, `--ignore CODE` (repetible), `--exclude GLOB`
(repetible), `--baseline FILE` / `--write-baseline FILE` (registra los
hallazgos conocidos para que solo fallen los nuevos; las entradas de
baseline obsoletas se informan; un archivo existente que no sea un
baseline solo se reemplaza con `--force`), `--orphans` (informe opcional de
archivos inalcanzables), `--max-file-size MB`, `--duplicates`,
`--node-paths`, `--all` (las tres opcionales), `--config FILE`
(JSON; `doctor.json` en la raíz del proyecto se lee solo y la línea
de comandos manda), `--quiet`, `--version`.

Los hallazgos incluyen un número de línea (desde 1) cuando la comprobación lo conoce (texto `file:line`, anotación de GitHub `line=`, SARIF `startLine`, JSON `line`, HTML `File:line`); los hallazgos a nivel de archivo (huérfanos, nombres peligrosos, ciclos...) no tienen ninguno. Las claves de baseline siguen siendo (code, file, reference), así que los baselines anteriores siguen coincidiendo y mover código dentro de un archivo no revive hallazgos registrados. Los hallazgos de duplicados apuntan a la segunda aparición o posteriores, la redundante (todos los propietarios se nombran en el mensaje). En la salida SARIF, un hallazgo sin línea omite `region` en lugar de inventar la línea 1, y los hallazgos que comparten la clave (code, file, reference) reciben `partialFingerprints` distintos mediante un sufijo de aparición `:N`.

Códigos de salida: `0` sin problemas · `1` hallazgos · `2` no se encontró
`project.godot`.

Salida de ejemplo en un proyecto roto:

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

O ejecuta el script directamente:

```yaml
- uses: actions/checkout@v4
- uses: actions/setup-python@v5
- run: python3 godot_project_doctor.py . --strict --format github
```

Como hook de [pre-commit](https://pre-commit.com):

```yaml
- repo: https://github.com/sik8h/godot-project-doctor
  rev: v1.5.0
  hooks:
    - id: godot-project-doctor
      args: [--strict]
```

¿Lo adoptas en un proyecto con hallazgos previos? Regístralos una vez con
`--write-baseline baseline.json`, confirma ese archivo y ejecuta la CI con
`--baseline baseline.json --strict` para que solo fallen los nuevos.

## Limitaciones

- Solo análisis estático: las rutas construidas dinámicamente
  (`load("res://" + name)`) no se comprueban. En C# solo se comprueban
  los literales de carga `res://` / `uid://`.
- Las escenas/recursos binarios (`.scn`, `.res`) no se analizan. Los
  formatos de texto de Godot (`.tscn`, `.tres`) son los predeterminados y
  están totalmente cubiertos.
- Las 63 acciones integradas `ui_*` de Godot están exentas; un nombre
  `ui_*` desconocido se avisa como probable errata. Las acciones añadidas
  por addons o código C# no se ven (escanea los addons con
  `--include-addons`).
- No se analizan los ciclos de referencias `class_name` ni las llamadas
  dentro de cadenas con triple comilla.

## Desarrollo

```bash
python3 -m unittest discover -s tests   # 128 pruebas, solo biblioteca estándar
python3 godot_project_doctor.py example-project
```

## Licencia

MIT: consulta [LICENSE](LICENSE).
