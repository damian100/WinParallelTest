# WinParallel

Notepad++와 클래식 Windows 메모장에서 저장이 끝났다고 표시한 시점에 파일 바이트를 읽어 검증하는 Windows 회귀 테스트 러너다. 이전 보고서를 지정하면 실패했던 케이스만 새 빌드에서 같은 입력으로 다시 실행한다. [개정 기획서](docs/기획서.md)

현재 단계는 Workspace별 병렬 GUI 테스트다. 장기적으로는 각 에이전트의 소스 수정과 빌드부터 통합 후보의 회귀 검사까지 연결한다. [개발 로드맵](docs/로드맵.md)

## Windows에서 첫 실험

로그인한 Windows x64 PC와 Python 3.12 이상이 필요하다. 저장소 또는 소스 ZIP을 푼 폴더에서 PowerShell로 실행한다.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install .
.\.venv\Scripts\python .\scripts\windows_pilot.py
~~~

마지막 명령은 공식 Notepad++ 8.9.9.1 포터블과 Ghost 0.24.8 Windows x64 배포 파일을 임시 폴더에 내려받고, 고정한 SHA-256을 대조한 뒤 사용한다. Ghost와 pytest로 직접 실행하는 워커 1개·3개 조건, WinParallel로 실행하는 워커 3개 조건을 같은 입력으로 비교한다. 실행마다 새 폴더를 만들며 앱 설치나 관리자 권한은 필요하지 않다. 이미 파일을 받았다면 경로를 지정할 수 있다. [Notepad++ 배포 파일](https://github.com/notepad-plus-plus/notepad-plus-plus/releases/tag/v8.9.9.1) · [Ghost 배포 파일](https://github.com/NORTHTEKDevs/ghost/releases/tag/v0.24.8)

~~~powershell
$python = ".\.venv\Scripts\python.exe"
$build = "C:\qa\npp.8.9.9.1.portable.x64.zip"
$ghost = "C:\qa\ghost\ghost-mcp.exe"
& $python .\scripts\windows_pilot.py --build $build --ghost $ghost --repeat 3
~~~

각 조건의 결과와 소요 시간은 결과 폴더의 `comparison.json`에 남는다. 콘솔 로그와 개별 판정 근거는 같은 폴더 아래에 있다. 유휴 상태의 사용자 데스크톱에서 실행하면 약 50ms 간격으로 관측한 전경 창 전환 수와 커서 위치 변화 수도 비교할 수 있다. 사용자 자신의 조작도 변화 수에 포함된다. 짧은 포커스 전환과 키 전달 오류는 표본 사이에서 발생할 수 있다. 간섭 수용 실험에서는 다른 창에 정해진 문장을 계속 입력하고 마지막에 그 창의 텍스트도 확인한다.

GitHub Actions는 PR에서 `tests`, `Windows GUI (notepad++)`, `Windows GUI (classic-notepad)`를 실행한다. **Actions → Windows pilot → Run workflow**에서도 실행할 수 있다. 편집기별 비교는 세 번 반복하고, 판정·로그·테스트 입력 파일은 `windows-pilot-results`와 `windows-classic-notepad-results` 아티팩트에 남는다. 사용자가 다른 창에 입력하는 실험은 로그인한 PC에서 진행한다.

비교 실험 뒤에는 같은 공식 바이너리에서 저장 회귀를 의도적으로 만든다. 두 프로필에서 같은 표식을 입력하고 F9, F6을 차례로 누른다. 첫 프로필의 F9는 ‘끝 공백 제거’를 실행하고, 두 번째 프로필에서는 F9에 명령이 할당되어 있지 않다. F6으로 저장한 실제 파일에서 끝 공백 두 개가 사라지면 FAIL, 두 공백을 포함해 바이트 전체가 일치하면 PASS다. 정확히 이 차이를 관측하면 `save-control.json`의 `confirmed`가 참이 된다. 포커스·커서 변화는 결과에 기록한 뒤 사용자의 동작과 함께 해석한다.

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

케이스 전용 설정이 F6, F9, F10을 Notepad++ 메뉴 명령에 연결한다. 일반 저장과 다른 이름으로 저장 취소에서는 F10으로 열 편집기를 열어 빈 문서에 표식을 삽입한다. Windows에서 Ghost가 숨은 데스크톱 이름을 반환하면, 다른 이름으로 저장은 소유 창의 메뉴 명령으로 실행한다. 기본 Ctrl+S 조합의 키 이벤트는 별도의 사용 시나리오다. Ghost는 표준 입출력으로 연결하며, 숨은 데스크톱에 시작한 PID의 창만 입력과 캡처 대상으로 쓴다. 현재 대화상자 제목은 영어와 한국어를 지원한다.

## 프로젝트의 GUI 케이스 연결

검사할 프로젝트의 Python 모듈을 WinParallel과 같은 환경에 설치한다. 모듈은 팀의 앱 준비와 케이스 함수를 `SUITE`로 공개한다.

~~~python
from winparallel.project import ProjectSuite
from .gui_checks import exercise, prepare

SUITE = ProjectSuite(cases=("save", "cancel-save-as"), version=1, prepare=prepare, exercise=exercise)
~~~

- `prepare(archive, runtime)`에서 배포 ZIP을 세션의 `runtime`에 풀고 실행 파일의 경로를 반환한다. 일반 ZIP은 `winparallel.runner.unpack_executable(archive, runtime, "your-app.exe")`를 사용할 수 있다.
- `async exercise(desktop, app, case, seed, evidence)`에서 `evidence.directory`에 입력 파일을 만들고, `desktop`으로 앱을 실행해 창을 찾고 조작한다. 저장을 관측한 뒤 `evidence.expect_bytes(path, expected)`로 디스크의 결과를 검사한다. 케이스의 입력이나 판정 의미가 바뀌면 `version`을 올린다.

프로젝트 CI의 빌드 단계가 만든 ZIP을 검증 단계에 전달한다. `run`의 종료 코드로 빌드 판정을 연결하고 런 디렉터리를 결과 아티팩트로 보관한다.

~~~powershell
& $python -m winparallel run --editor python:myproject.gui_suite --workspace $PWD --build $build --ghost $ghost
~~~

프로젝트 케이스를 재실행할 때는 `retest`에도 같은 `--editor python:myproject.gui_suite`를 명시한다.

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

~~~shell
python -m pip install -e .
python -m pytest -q
~~~

위 테스트는 실제 pytest 워커와 별도 stdio 프로세스를 띄워 저장 누락, 수정본 재실행, 창 소유권 변경, 누락된 결과를 검사한다. 이때 GUI 백엔드는 테스트 대역이다. Windows 실험은 위의 파일럿 명령으로 별도 실행한다.

한 조건만 직접 확인할 때는 아래 PowerShell 명령을 쓴다. `WP_EXPERIMENT_SEED`가 같으면 기준선과 러너가 동일한 케이스 입력을 만든다.

~~~powershell
$env:WP_BUILD = $build
$env:WP_GHOST = $ghost
$env:WP_EXPERIMENT_SEED = "pilot-round-1"
& $python -m pytest -q --pyargs winparallel.pilot -n 3
~~~
