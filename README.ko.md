# godot-project-doctor

[English](README.md) | [한국어](README.ko.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md) | [Español](README.es.md)

Godot 4 프로젝트의 깨진 `res://` 참조를 **내보내기(export) 전에** 잡아내는
도구입니다. 엔진을 실행하지 않고, 파이썬 3 표준 라이브러리만으로 동작하며,
CI에 바로 넣을 수 있는 종료 코드를 반환합니다.

파일 이름을 바꾸거나 지워도 Godot은 프로젝트를 그냥 열어줍니다. 그래서
메인 씬·오토로드·씬의 `ext_resource`·GDScript `preload`가 사라진 파일을
가리켜도 내보내기 때나 다른 사람 컴퓨터에서야 드러나는 경우가 많습니다.
이 도구는 프로젝트의 텍스트 파일들을 훑어 끊어진 참조를 전부 보고합니다.

## 검사 항목

- `project.godot`의 메인 씬·오토로드·에디터 플러그인 경로 누락 (오류)
- 아이콘 누락, 프로젝트 이름·메인 씬 미설정 (경고)
- 그 밖의 프로젝트 설정 `res://` 경로 누락 — 번역 파일, 오디오 버스 레이아웃, 부트 스플래시, 테마 등. 일부는 Godot이 조용히 무시합니다 (경고)
- `.tscn` / `.tres`의 `ext_resource` 경로 누락, 상대 경로(`./foo.png`) 포함 (오류)
- `.gd`의 `preload("res://…")` / `load("res://…")`와 상대 경로 preload 누락 (오류)
- UID 중복(헤더 + `.uid` + `.import`), 경로와 다른 파일을 가리키는 `ext_resource` UID, 어디에도 없는 `uid://` 참조 (오류)
- 대상 파일이 선언한 UID와 어긋난 낡은 `ext_resource` UID — Godot이 경로로 폴백합니다 (경고)
- 어느 파일도 선언하지 않은 UID(내 컴퓨터 `.godot` 캐시에만 있어 새 클론에서 깨짐), 주인 없는 `.uid` 파일 (경고)
- `class_name` 전역 이름 중복 (오류), 오토로드와 같은 이름의 `class_name` (경고)
- `[input]`에도 없고 `InputMap.add_action()`으로도 만들지 않은 입력 액션 문자열 (경고)
- 스크립트끼리 서로 preload하는 순환 — 지원되지 않는 순환 의존 (경고)
- 대소문자만 다른 경로 — Windows에서는 되지만 Linux/Steam Deck에서 깨짐 (경고)
- 같은 폴더에서 대소문자만 다른 파일명, Windows에서 못 쓰는 파일명(예약 이름, 끝의 점·공백, 금지 문자) (오류)
- 원본이 사라진 `.import`, 참조되는데 `.import`가 없는 에셋(새 클론에서 설정·UID가 다시 생성됨) (경고)
- `.gitignore`가 `.godot/`를 덮지 않거나, 버전 관리에 넣어야 할 `.uid`·`.import` 파일을 숨김 (경고)
- 정의 없는 `ExtResource("id")` / `SubResource("id")` 참조, `ext_resource` id 중복 (오류)
- 에디터 `plugin.cfg`가 가리키는 스크립트 파일 누락 (오류)
- 셰이더 `#include` 누락, `.gdshader` 포함 시도(`.gdshaderinc`만 허용), include 순환 (오류)
- C# `GD.Load` / `ResourceLoader.Load`의 `res://` 리터럴 누락 (오류)
- 조회하는데 정의된 적 없는 그룹 이름 (경고)
- 번역 CSV에 없는 `tr()` / `tr_n()` 키, CSV 키 중복 (경고)
- 내보내기 프리셋 이름 중복, 옵션 절 누락, 아무 파일과도 안 맞는 `include_filter` 패턴 (경고)
- 버스 레이아웃에도 없고 `set_bus_name()`으로 만들지도 않는 오디오 버스 참조 (경고, 계산된 이름으로 버스를 만들면 검사 생략)
- 스크립트와 부모 스크립트 어디에도 선언 없는 시그널의 `emit_signal()` (경고)
- `--orphans` 사용 시: 메인 씬·오토로드·설정·플러그인·내보내기 필터에서 닿지 않는 파일 (경고, `tests/` 제외)
- 대상·출발 노드 스크립트에 없는 메서드·시그널을 가리키는 씬 `[connection]` (경고)
- 어떤 애니메이션 라이브러리·스프라이트 프레임에도 없는 `play("...")`·`queue("...")` 애니메이션 (경고)
- `config_version`이 5가 아님, 즉 Godot 4 프로젝트가 아님 (경고)
- `--max-file-size MB` 사용 시: 상한을 넘는 파일 (경고)
- 스크립트·씬·`project.godot`에 남은 git 병합 충돌 표시 (오류)
- 씬 안 형제 노드 이름 중복 (오류)
- 상속 사슬 어디에도 정의 없는 `.connect(_on_...)`·`Callable(self, "...")` 대상 (경고)
- `--duplicates` 사용 시: 내용이 똑같은 파일 (경고)
- `--node-paths` 사용 시: 스크립트가 붙은 어떤 씬에도 없는 `$Node`·`get_node("...")` 경로 (경고)
- `res://`에 쓰기(`FileAccess.open(..., WRITE)`, `ResourceSaver.save(..., "res://…")`) — 내보낸 게임에서는 읽기 전용, `@tool` 스크립트 제외 (오류)
- `export_presets.cfg`·`project.godot`에 저장된 비어 있지 않은 비밀번호·키(값은 출력하지 않음) (오류)
- 내장 태그도 아니고 어떤 프리셋의 `custom_features`에도 없는 `OS.has_feature("...")` 태그 (경고)
- 한 씬에서 같은 유니크 이름을 쓰는 노드 2개(`%Name` 모호) (오류)
- `.gdextension` 라이브러리·의존성 경로 누락 (오류)
- 같은 물리 키가 여러 입력 액션에 묶임 (경고)
- 프로젝트 이름이 Godot 기본값(`New Game Project`) 그대로 (경고)

`res://addons`는 기본으로 건너뜁니다(`--include-addons`로 포함 가능).
단, `project.godot`에서 addons를 가리키는 참조와 addons가 선언한 UID는
항상 검사하고, 파일명 위험은 누구 코드든 체크아웃을 깨뜨리므로 전부 검사합니다.
`.gdignore` 파일이 있는 폴더는 Godot과 마찬가지로 검사하지 않습니다.

이 검사들은 일부러 에디터가 알려주지 않는 것들만 골랐습니다. Godot은 깨진
씬을 열 때야 경고하지만, 엔진 없는 CI, 조용히 무시되는 설정 경로, 낡은 UID,
정의 없는 입력 액션, 다른 운영체제에서만 깨지는 파일명은 알려주지 않습니다.

## 사용법

```bash
python3 godot_project_doctor.py 내-고도-프로젝트-경로
python3 godot_project_doctor.py . --strict   # 경고도 실패로 처리
python3 godot_project_doctor.py . --json     # JSON 출력
python3 godot_project_doctor.py . --format github  # GitHub Actions 주석
python3 godot_project_doctor.py . --format sarif   # 코드 스캐닝용 SARIF
python3 godot_project_doctor.py . --format html    # HTML 보고서
python3 godot_project_doctor.py . --format markdown  # 작업 요약용 Markdown 표
python3 godot_project_doctor.py . --format gitlab    # GitLab Code Quality 보고서
python3 godot_project_doctor.py . --ignore undefined-group --exclude "tests/*"
python3 godot_project_doctor.py . --write-baseline baseline.json  # 기존 문제 기록 (baseline이 아닌 기존 파일은 --force로만 덮어씀)
python3 godot_project_doctor.py . --baseline baseline.json --strict  # 새 문제만 실패
python3 godot_project_doctor.py . --orphans  # 닿지 않는 파일 보고 (선택)
python3 godot_project_doctor.py . --max-file-size 50  # 50MB 넘는 파일 경고
python3 godot_project_doctor.py . --duplicates  # 내용 중복 파일 보고 (선택)
python3 godot_project_doctor.py . --node-paths  # 노드 경로 검사 (선택)
python3 godot_project_doctor.py . --all        # 선택 검사 전부 켜기
python3 godot_project_doctor.py . --config doctor.json  # 설정 파일 지정
python3 godot_project_doctor.py . --quiet        # 요약만 출력
# 프로젝트 루트에 doctor.json을 두면 자동으로 읽습니다 (명령행이 우선)
```

검사 결과가 줄 번호를 아는 경우 1부터 시작하는 줄 번호를 함께 냅니다(텍스트 `file:line`, GitHub 주석 `line=`, SARIF `startLine`, JSON `line`, HTML `File:line`). 파일 단위 결과(고아 파일, 파일명 위험, 순환 등)는 줄 번호가 없습니다. baseline 키는 (code, file, reference) 그대로라 기존 baseline이 계속 맞고, 파일 안에서 코드를 옮겨도 baseline에 기록된 결과가 되살아나지 않습니다. 중복 결과는 두 번째 이후의 중복된 위치를 가리킵니다(모든 소유자는 메시지에 적힙니다). SARIF 출력에서 줄 번호가 없는 결과는 1행을 지어내지 않고 `region`을 생략하며, (code, file, reference) 키가 같은 결과들은 `:N` 발생 순번 접미사로 서로 다른 `partialFingerprints`를 받습니다.

종료 코드: `0` 정상 · `1` 문제 발견 · `2` `project.godot` 없음

## CI

```yaml
- uses: actions/checkout@v4
- uses: sik8h/godot-project-doctor@v1
  with:
    project: .
    args: --strict --format github
```

pre-commit 훅으로도 쓸 수 있습니다.

```yaml
- repo: https://github.com/sik8h/godot-project-doctor
  rev: v1.5.0
  hooks:
    - id: godot-project-doctor
      args: [--strict]
```

## 한계

- 정적 분석만 합니다. 동적으로 조립한 경로는 검사하지 않고, C#은 `res://`·`uid://` 로드 리터럴만 검사합니다.
- 바이너리 씬/리소스(`.scn`, `.res`)는 읽지 않습니다. 기본 텍스트 형식
  (`.tscn`, `.tres`)은 전부 검사합니다.
- Godot 내장 `ui_*` 액션 63개는 제외하고, 목록에 없는 `ui_*` 이름은 오타로
  보고 경고합니다. 애드온이나 C# 코드가 만드는 액션은 보지 못합니다
  (`--include-addons`로 애드온 검사 가능).
- `class_name` 참조 순환과 삼중 따옴표 문자열 안의 호출은 분석하지 않습니다.

## 개발

```bash
python3 -m unittest discover -s tests   # 테스트 128개, 표준 라이브러리만
python3 godot_project_doctor.py example-project
```

## 라이선스

MIT — [LICENSE](LICENSE) 참고. English: [README.md](README.md)
