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
- `.tscn` / `.tres`의 `ext_resource` 경로 누락 (오류)
- `.gd`의 `preload("res://…")` / `load("res://…")` 누락 (오류)
- 리소스 UID 중복 (씬·리소스 헤더 + `.uid` 파일) (오류)
- 대소문자만 다른 경로 — Windows에서는 되지만 Linux/Steam Deck에서 깨짐 (경고)
- 원본 파일이 사라진 `.import` 파일 (경고)

`res://addons`는 기본으로 건너뜁니다(`--include-addons`로 포함 가능).
단, `project.godot`에서 addons를 가리키는 참조는 항상 검사합니다.

## 사용법

```bash
python3 godot_project_doctor.py 내-고도-프로젝트-경로
python3 godot_project_doctor.py . --strict   # 경고도 실패로 처리
python3 godot_project_doctor.py . --json     # JSON 출력
```

종료 코드: `0` 정상 · `1` 문제 발견 · `2` `project.godot` 없음

## 한계

- 정적 분석만 합니다. 동적으로 조립한 경로와 C# 스크립트는 검사하지 않습니다.
- 바이너리 씬/리소스(`.scn`, `.res`)는 읽지 않습니다. 기본 텍스트 형식
  (`.tscn`, `.tres`)은 전부 검사합니다.

## 라이선스

MIT — [LICENSE](LICENSE) 참고. English: [README.md](README.md)
