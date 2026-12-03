# WinParallel

[English](README.md) · **한국어** · [Windows CI 실행 기록](https://github.com/damian100/WinParallelTest/actions/workflows/windows-pilot.yml)

**실제 Windows 앱을 병렬로 테스트하고, 실패를 일으킨 입력을 다음 빌드에서 그대로 재현한다.**

편집기가 저장을 마쳤는데 문서 끝 공백 두 개가 사라졌다면, WinParallel은 저장한 파일을 다시 읽어 빠진 두 바이트를 보여 준다. 각 GUI 케이스는 전용 앱 복사본과 숨은 Windows 데스크톱에서 실행된다. 기능별 Git worktree에서는 빌드·CTest·GUI 검사를 한 번에 실행하고, 통합 후에도 같은 절차로 확인할 수 있다.

[Windows에서 첫 실험](#windows에서-첫-실험) · [Codex MCP 연결](#codex-mcp-연결) · [결과 읽기](#결과-읽기)

## Windows에서 첫 실험

로그인한 Windows x64 PC의 저장소 루트에서 PowerShell을 연다. WinParallel은 Python 3.12 이상을 지원하며, 아래 예시는 3.12를 사용한다.

~~~powershell
py -3.12 -m venv .venv
$python = (Resolve-Path '.\.venv\Scripts\python.exe').Path
& $python -m pip install -e .
& $python .\scripts\windows_pilot.py
~~~

일반 저장, 줄바꿈 변환, 다른 이름으로 저장 취소가 모두 `PASS`한 뒤에는 저장 대조 실험이 아래와 같이 끝나야 한다. 첫 번째 `FAIL`은 끝 공백 두 개의 손실을 정확히 잡은 결과다. 실행 시작 시 출력한 폴더의 `comparison.json`과 `save-control.json`에서 각각 확인할 수 있다.

~~~text
Save control: trim-on-save FAIL, ordinary-save PASS
~~~

파일럿은 공식 Notepad++ 8.9.9.1 포터블과 Ghost 0.24.8 Windows x64 배포 파일을 임시 폴더에 내려받고, 고정한 SHA-256을 대조한 뒤 사용한다. Ghost와 pytest로 직접 실행하는 워커 1개·3개 조건, WinParallel로 실행하는 워커 3개 조건을 같은 입력으로 비교한다. 실행마다 새 폴더를 만들며 앱 설치나 관리자 권한은 필요하지 않다. 이미 파일을 받았다면 경로를 지정할 수 있다. [Notepad++ 배포 파일](https://github.com/notepad-plus-plus/notepad-plus-plus/releases/tag/v8.9.9.1) · [Ghost 배포 파일](https://github.com/NORTHTEKDevs/ghost/releases/tag/v0.24.8)

~~~powershell
$build = "C:\qa\npp.8.9.9.1.portable.x64.zip"
$ghost = "C:\qa\ghost\ghost-mcp.exe"
& $python .\scripts\windows_pilot.py --build $build --ghost $ghost --repeat 3
~~~

각 조건의 결과와 소요 시간은 결과 폴더의 `comparison.json`에 남는다. 콘솔 로그와 개별 판정 근거는 같은 폴더 아래에 있다. 유휴 상태의 사용자 데스크톱에서 실행하면 약 50ms 간격으로 관측한 전경 창 전환 수와 커서 위치 변화 수도 비교할 수 있다. 사용자 자신의 조작도 변화 수에 포함된다. 짧은 포커스 전환과 키 전달 오류는 표본 사이에서 발생할 수 있다. 간섭 수용 실험에서는 다른 창에 정해진 문장을 계속 입력하고 마지막에 그 창의 텍스트도 확인한다.

GitHub Actions는 PR에서 `tests`, `Windows GUI (notepad++)`, `Windows GUI (classic-notepad)`를 실행한다. **Actions → Windows pilot → Run workflow**에서도 실행할 수 있다. 편집기별 비교는 세 번 반복하고, 판정·로그·테스트 입력 파일은 `windows-pilot-results`와 `windows-classic-notepad-results` 아티팩트에 남는다. 사용자가 다른 창에 입력하는 실험은 로그인한 PC에서 진행한다.

Notepad++ 저장 대조 실험은 같은 바이너리의 두 프로필에서 같은 표식을 입력하고 F9를 누른 뒤 저장한다. 첫 프로필의 F9는 ‘끝 공백 제거’를 실행하고, 두 번째 프로필에서는 아무 명령도 실행하지 않는다. 러너가 예상한 바이트 차이와 두 세션의 앱 종료까지 확인하면 `save-control.json`에 `"confirmed": true`가 기록된다.

## 내 빌드 검사와 재실행

Notepad++는 공식 포터블과 같은 구성의 ZIP을 사용한다. 세 케이스에 각각 새 작업 파일, 포터블 복사본, 설정 폴더와 숨은 데스크톱을 할당한다. 앱이 실행되는 PC에서 명령을 실행한다.

~~~powershell
& $python -m winparallel run --build $build --ghost $ghost --jobs 3
& $python -m winparallel run --build $build --ghost $ghost --case save
~~~

### 클래식 Windows 메모장

Windows에 클래식 메모장 구성 요소가 설치된 경우 다음 명령을 사용할 수 있다. 시스템 실행 파일과 언어 리소스를 Workspace에 등록하고, 각 세션이 전용 복사본을 실행한다. 저장 명령은 영어와 한국어 메뉴를 지원한다.

~~~powershell
& $python -m winparallel run --editor classic-notepad --ghost $ghost --jobs 3
& $python .\scripts\windows_pilot.py --editor classic-notepad --repeat 3
~~~

일반 저장·다른 이름으로 저장 취소에 더해 `preserve-lf`가 기존 LF 줄바꿈이 저장 후에도 유지되는지 확인한다. 저장 대조에서는 편집기에서 끝 공백 두 개를 의도적으로 지운 뒤 파일 검사에서 FAIL이 나오는지 확인한다. 시작 메뉴의 Windows 11 패키지형 메모장은 실행·창 소유권 처리가 다른 앱이다.

### Workspace와 실패 재실행

기본 Workspace는 명령을 실행한 디렉터리다. Codex나 Claude Code가 이미 준비한 worktree가 있으면 그 루트를 명시한다. 별도의 Git 준비 없이 일반 폴더를 테스트 전용 Workspace로 쓸 수도 있다.

~~~powershell
& $python -m winparallel run --workspace "C:\src\editor-feature-a" --build $build --ghost $ghost --jobs 3
~~~

각 Workspace의 `.winparallel`에는 식별자, SHA-256별 포터블 ZIP, 세션 전용 임시 실행 환경이 있다. 종료 시 임시 앱을 정리하고 등록한 ZIP은 보관한다. `runs` 아래에는 프로필·작업 파일·증거가 남는다. `--out`은 이 보고서 경로를 바꾼다. 기존 저장소에 연결할 때에는 `.winparallel/`과 실행 결과 폴더를 Git 제외 목록에 두면 된다.

첫 명령이 출력한 `report.json` 경로와 새 빌드를 재검증 명령에 전달한다. 새 실행은 이전 FAIL의 입력 표식을 복원하고 양쪽 빌드의 해시를 기록한다. 이전 실행의 결과와 프로필은 조사할 수 있도록 보존한다.

~~~powershell
$prior = "C:\qa\runs\<첫 실행 ID>\report.json"
& $python -m winparallel retest $prior --build "C:\qa\fixed.portable.zip" --ghost $ghost
~~~

재검증을 다른 Workspace에서 실행하려면 같은 명령에 `--workspace`를 추가한다. 이전 보고서의 편집기와 케이스를 이어받으며, 클래식 메모장은 `--build`를 생략하면 현재 시스템 구성 요소를 사용한다. 보고서가 이전 Workspace·Run·빌드를 가리키고 이번 세션은 새 ID를 받는다. 초기 schema 1 보고서도 재검증 입력으로 읽는다. schema 2 보고서에는 소스 checkout의 관측 HEAD와 앱 빌드의 출처가 별도 필드로 남는다.

| 케이스 | 실제로 확인하는 것 |
|---|---|
| `save` | 수정 표시가 사라진 뒤 디스크에서 해당 세션의 표식이 읽히는가 |
| `convert-lf` | CRLF 파일을 LF로 변환하고 저장했을 때 본문과 줄 끝 바이트가 정확한가 |
| `preserve-lf` | 클래식 메모장에서 LF 파일을 편집하고 저장했을 때 LF가 유지되는가 |
| `cancel-save-as` | 실제 저장 대화상자를 취소하면 디스크가 그대로이고 이후 일반 저장에서만 파일이 바뀌는가 |

Notepad++의 일반 저장과 다른 이름으로 저장 취소 케이스는 열 편집기에서 빈 문서에 표식을 삽입한다. Windows에서 Ghost가 숨은 데스크톱 이름을 반환하면 소유 창에 Notepad++의 메뉴 명령을 직접 전달한다. 메뉴 호출을 지원하지 않는 백엔드에서는 세션 전용 설정의 F6, F9, F10을 사용한다. 기본 Ctrl+S 조합의 키 이벤트는 별도의 사용 시나리오다. Ghost는 표준 입출력으로 연결하며, 숨은 데스크톱에 시작한 PID의 창만 입력과 캡처 대상으로 쓴다. 현재 대화상자 제목은 영어와 한국어를 지원한다.

## 프로젝트의 GUI 케이스 연결

검사할 프로젝트의 Python 모듈을 WinParallel과 같은 환경에 설치한다. 모듈은 팀의 앱 준비와 케이스 함수를 `SUITE`로 공개한다.

~~~python
from winparallel.project import ProjectSuite
from .gui_checks import exercise, prepare

SUITE = ProjectSuite(cases=("save", "cancel-save-as"), version=1, prepare=prepare, exercise=exercise)
~~~

- `prepare(archive, runtime)`에서 배포 ZIP을 세션의 `runtime`에 풀고 실행 파일의 경로를 반환한다. 일반 ZIP은 `winparallel.runner.unpack_executable(archive, runtime, "your-app.exe")`를 사용할 수 있다.
- `async exercise(desktop, app, case, seed, evidence)`에서 `desktop`으로 앱을 실행하고 조작한다. 파일 저장은 `evidence.expect_bytes(path, expected)`, 특정 창이 열리거나 닫히는 동작은 `await desktop.expect_window(label, predicate, absent=False)`로 판정한다. 후자는 소유 프로세스의 창 목록을 조회하며 닫힘은 `absent=True`로 확인한다. 케이스의 입력이나 판정 의미가 바뀌면 `version`을 올린다.

프로젝트 CI의 빌드 단계가 만든 ZIP을 검증 단계에 전달한다. `run`의 종료 코드로 빌드 판정을 연결하고 런 디렉터리를 결과 아티팩트로 보관한다.

~~~powershell
& $python -m winparallel run --editor python:myproject.gui_suite --workspace $PWD --build $build --ghost $ghost
~~~

프로젝트 케이스를 재실행할 때는 `retest`에도 같은 `--editor python:myproject.gui_suite`를 명시한다.

## 서브에이전트의 빌드와 검증

프로젝트의 공통 Git 커밋에 `winparallel.toml`과 검증 절차를 담은 `AGENTS.md`를 넣는다. Codex가 그 커밋에서 worktree를 나누면 각 에이전트가 자기 폴더에서 같은 절차를 실행할 수 있다. Python 환경에 WinParallel을 설치하고, GUI 검사를 쓰는 Windows 실행 환경에는 Ghost 실행 파일을 준비한다.

### Codex MCP 연결

WinParallel이 설치된 Python을 지정해서 Codex에 로컬 MCP 서버로 등록한다.

~~~powershell
$winparallelPython = (Resolve-Path '.\.venv\Scripts\python.exe').Path
codex mcp add winparallel -- $winparallelPython -m winparallel.mcp_server
~~~

GUI 검사에 Ghost 실행 파일을 지정하려면 `--` 앞에 `--env 'WP_GHOST=C:\tools\ghost\ghost-mcp.exe'`를 추가한다. 빌드와 검사가 오래 걸리는 프로젝트는 Codex 설정의 `[mcp_servers.winparallel]`에 `tool_timeout_sec = 1200`을 설정할 수 있다. Windows에서 확인한 Visual Studio CMake 설정은 같은 테이블에 `env_vars = ["ProgramFiles(x86)", "ProgramData"]`를 사용한다.

등록한 호스트의 새 Codex 세션은 도구 목록에서 `winparallel`을 찾는다. 서브에이전트마다 worktree의 절대 경로를 전달하고 `verify_workspace`를 호출한다. GUI에서 실패한 케이스는 반환값의 `stages.gui.report`를 `retest_gui`에 전달해 다시 검사한다. 기능 커밋과 통합 커밋을 최종 확인할 때는 `verify_workspace(workspace, expected_commit)`에 그 worktree의 전체 Git 커밋 해시를 넘긴다. 시작과 종료 시 HEAD와 깨끗한 작업 폴더를 확인하고 불일치는 BLOCKED로 기록한다. CLI의 같은 옵션은 `verify --expected-commit <SHA>`다. 소스 저장소에는 `.winparallel/`, `runs/` 및 프로젝트 빌드 출력을 Git 제외 목록에 둔다.

### 프로젝트별 검사 설정

~~~toml
[commands]
build = ["powershell.exe", "-NoProfile", "-File", "scripts/package-for-test.ps1"]
test = ["{python}", "-m", "pytest", "-q"]

[gui]
editor = "python:project_gui"
jobs = 1
~~~

- 명령의 첫 번째 항목은 실행 파일이다. `{python}`은 WinParallel을 실행 중인 Python이며, `scripts/package-for-test.ps1` 같은 인수는 worktree 루트에서 해석된다. 기능 테스트는 프로젝트의 실제 명령으로 설정한다.
- GUI를 검사할 때 빌드는 현재 소스의 ZIP을 `WINPARALLEL_ARTIFACT`에 쓰거나, 앱과 DLL을 실행 전용 빈 폴더 `WINPARALLEL_PACKAGE_DIR`에 넣는다. 빌드 명령의 독립 인수 `{package_dir}`에도 같은 경로를 쓸 수 있다. 폴더 방식에서는 러너가 ZIP을 만들고 SHA-256을 GUI 보고서와 대조한다. `WINPARALLEL_RUN_DIR`은 그 실행의 결과 폴더다. 빌드 중간 출력도 각 worktree 안이나 해당 실행 폴더에 둔다.
- 기능 테스트만 실행할 때는 `[gui]`를 생략할 수 있다. GUI만 검사할 때는 `commands.test`를 생략할 수 있다. `editor = "classic-notepad"`에서 `commands.build`까지 생략하면 시스템의 클래식 메모장을 사용한다. 기본 GUI 워커 수는 worktree당 1개다.
- 프로젝트 GUI 모듈을 worktree 루트에 두거나 검증에 사용하는 Python 환경에 설치한다. Ghost는 `WP_GHOST` 환경 변수 또는 `--ghost`로 지정할 수 있다.

~~~powershell
& $python -m winparallel verify --workspace .
& $python -m winparallel verify --workspace . --retest-gui '<실패한 GUI report.json 경로>'
~~~

프로젝트 `AGENTS.md`에 다음 절차를 넣으면 각 에이전트가 검증을 맡는다. 아래 명령과 같은 검사를 WinParallel MCP 도구로 호출할 수 있다.

> 할당된 worktree에서 작업하고 `python -m winparallel verify --workspace .`를 실행한다. `verification.json`에서 처음 실패한 단계의 로그를 읽고 담당 코드의 원인을 수정한다. GUI가 FAIL이면 연결된 `report.json`과 케이스 증거를 읽고 `verify --retest-gui`로 새 빌드에서 같은 입력을 재검사한다. 수정 후 전체 `verify`가 끝나면 최종 판정과 보고서 경로를 반환한다. 환경 문제로 BLOCKED이면 복구할 수 있는 문제를 해결하고, 남은 문제는 근거와 함께 보고한다.

`verification.json`은 실행별 `build.log`, `test.log`, `gui.log`와 세부 GUI 보고서를 가리킨다. 실패한 단계가 있으면 뒤 단계는 `SKIPPED`가 된다. 종료 코드는 PASS 0, 빌드·기능·GUI 실패 1, 환경 문제 또는 새 산출물 누락 2다. `--retest-gui` 성공은 선택된 실패 케이스에 대한 결과이며, 이후 전체 검증으로 해당 worktree의 결과를 확인한다.

### CTest와 공유 자원

`[ctest.<그룹>]`에 worktree 안의 `build_dir`, 필요하면 `configuration`과 `required` 테스트 이름을 지정한다. `required`가 있으면 해당 이름을 정확히 선택하며, 생략하면 그 빌드의 전체 테스트를 선택한다. CTest 3.21 이상에서 `--output-junit`을 사용한다. 실행별 XML에서 테스트 실패는 FAIL, 필수 케이스 누락·건너뜀·비활성·빈 실행·판독 불가 결과는 BLOCKED다. MCP와 JSON 보고서에 원래 종료 코드, 케이스별 상태, 누락 이름, XML 경로가 남는다. `commands.test`가 CTest를 직접 호출해도 같은 XML 판정을 적용한다. PowerShell 등의 래퍼 명령에는 기존의 프로세스 종료 코드 판정이 적용된다.

`[resources]`에서 단계 이름을 공유 자원 이름 배열에 연결한다. 예를 들어 `"ctest.desktop" = ["windows-desktop"]`이다. 같은 사용자 계정의 여러 MCP·CLI 프로세스는 같은 이름의 자원을 사용하는 단계가 끝날 때까지 기다린다. 공유 디렉터리를 지정하려면 모든 실행기에 같은 절대 경로의 `WINPARALLEL_LOCK_DIR`를 전달한다. 기본 대기 시간은 300초이며 `resources.wait_seconds`로 바꿀 수 있다. 시간 초과는 BLOCKED다. 공유 자원을 지정한 CTest 그룹과 GUI 단계의 내부 병렬도는 1이다. 일반 CTest는 호스트 데스크톱에서 실행되고 `[gui]`는 Ghost의 숨은 데스크톱을 사용한다.

### DamianDebuggerV3 첫 적용

[시작 설정](examples/damian-host/winparallel.toml), [빌드 스크립트](examples/damian-host/tools/winparallel/build-host.ps1), [GUI 케이스](examples/damian-host/winparallel_damian_gui.py)를 대상 저장소에 같은 상대 경로로 반영한다. 세 파일의 기준 디렉터리는 `examples/damian-host/`다. 기존 Windows x64 CMake 도구 체인과 프로젝트 의존성을 준비한 후 각 worktree에서 코드 노트·PDB fixture·세션 파일 CTest 세 개, 직렬 데스크톱 세션 복원 CTest 한 개, F1 대화상자 열기·닫기 GUI 케이스를 검사한다. 이 구성이 증명하는 범위는 호스트 검사다. 실기 항목은 그 환경의 별도 필수 케이스와 결과를 기록한다.

## 결과 읽기

| 파일 | 내용 |
|---|---|
| `report.md`, `report.json` | 케이스별 판정, 배포 ZIP 해시, 소요 시간, 재검증 대상의 이전 보고서 |
| `<case>/steps.jsonl` | 백엔드 버전, 시간순 동작, 대상 창, 기대 바이트와 실제 바이트의 16진수 값 |
| `<case>/result.json` | 해당 케이스의 판정 근거와 재현용 입력 표식 |
| `<case>/failure.png` | 실패 시 대상 창의 소유권을 재확인하고 캡처한 경우의 이미지 |
| `<case>/ghost.stderr.log` | 백엔드 시작과 통신 문제 진단용 로그 |

`winparallel run`과 `retest`의 종료 코드는 전부 PASS일 때 0, 파일 불일치로 FAIL이 있으면 1, 판정 불가만 있거나 실행 자체가 불완전하면 2다. FAIL과 BLOCKED가 섞이면 보고서에 각각 집계한다. 재검증할 FAIL이 없을 때도 2를 반환한다. BLOCKED는 원인을 해결한 뒤 `run --case`로 다시 검사한다. 직접 pytest 기준선은 FAIL과 BLOCKED를 모두 실패 종료로 전달한다.

## 개발 검증

프로젝트 루트에서 첫 실험에 사용한 Python으로 실행한다.

~~~powershell
& $python -m winparallel verify --workspace .
~~~

위 테스트는 실제 pytest 워커와 별도 stdio 프로세스를 띄워 저장 누락, 수정본 재실행, 창 소유권 변경, 누락된 결과를 검사한다. 이때 GUI 백엔드는 테스트 대역이다. Windows 실험은 위의 파일럿 명령으로 별도 실행한다.

한 조건만 직접 확인할 때는 아래 PowerShell 명령을 쓴다. `WP_EXPERIMENT_SEED`가 같으면 기준선과 러너가 동일한 케이스 입력을 만든다.

~~~powershell
$env:WP_BUILD = $build
$env:WP_GHOST = $ghost
$env:WP_EXPERIMENT_SEED = "pilot-round-1"
& $python -m pytest -q --pyargs winparallel.pilot -n 3
~~~

설계 배경과 개발 계획은 별도 문서에서 볼 수 있다. [기획서](docs/기획서.md) · [개발 로드맵](docs/로드맵.md)
