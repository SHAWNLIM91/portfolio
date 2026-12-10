# printowl

**printowl**은 오래 걸리는 3D 출력을 Mac과 iPhone에서 확인할 수 있는 Bambu Lab P1S 모니터입니다. Mac 앱 창에서 진행률, 레이어, 남은 시간과 카메라를 보고, iPhone에서는 집 밖에서도 같은 장비를 확인합니다.

<img src="assets/portfolio/mac-print-demo.png" alt="printowl의 Mac 출력 화면에 보이는 합성 작업의 진행률과 장비 온도" width="740">

<img src="assets/portfolio/iphone-print-demo.png" alt="printowl iPhone 시뮬레이터에서 합성 작업의 진행률과 카메라를 보는 화면" width="260">

위 화면은 공개 시연용 합성 입력입니다.

## 구현과 검증

- **Mac과 iPhone**은 AppKit·WebKit과 SwiftUI로 구현했습니다. Python 서버가 P1S의 장비 보고와 카메라를 읽고, SQLite에 작업·필라멘트·정비 이력을 저장합니다.
- **원격 모니터링**은 소유자만 접근 가능한 Tailscale HTTPS 경로를 사용합니다. 실제 P1S의 출력 진행률과 카메라 수신을 확인했고, iPhone 셀룰러 연결에서도 두 정보가 표시되는 것을 확인했습니다.
- **이상 감시**는 Mac의 Ollama 모델로 카메라 프레임을 판독합니다. 같은 작업에서 풀린 필라멘트가 연속 두 프레임에 의심되면 알림과 근거를 남깁니다. 정상 출력 프레임은 실기로 판독했고, 반복 이상 알림은 합성 입력으로 검증했습니다.

## 프린터 없이 체험하기

Python 3.9 이상에서 공개 소스 폴더를 열고 실행합니다.

```sh
python3 -B -m guardian serve --db data/portfolio-demo.sqlite3
```

[모의 출력 화면 열기](http://127.0.0.1:8765/?view=print&scenario=mock-printing-normal) · [microSD 오류 재생 화면 열기](http://127.0.0.1:8765/?view=preflight&scenario=replay-microsd-sample)

## 설치와 실행

### Apple Silicon Mac 테스트 빌드

`printowl-0.1.10-macos-arm64.dmg`를 열고 **printowl.app**을 **Applications**로 옮긴 뒤 실행합니다. 대시보드는 printowl 앱 창에서 열리고, 앱을 다시 열면 실행 중인 대시보드에 연결합니다. ZIP 파일도 같은 앱을 제공합니다. Python 런타임은 Mac 앱에 포함돼 있습니다.

이 빌드는 로컬 검증용입니다. 인터넷으로 배포하는 Mac 앱에는 [Developer ID 서명과 Apple 공증](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)을 적용합니다.

### Python 설치

Python 3.9 이상이 있는 환경에서 wheel을 별도 가상 환경에 설치합니다.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install ./printowl-0.1.10-py3-none-any.whl
.venv/bin/printowl serve --open-browser
```

대시보드는 같은 컴퓨터의 브라우저에서 열립니다. 스풀, 정비 및 작업 이력은 사용자 계정의 앱 데이터 폴더에 저장됩니다. 터미널에서 시작한 서버는 Ctrl+C로 종료할 수 있습니다.

## 실제 P1S 상태 보기

### Mac 앱에서 등록

프린터에 접속 가능한 Mac에서 **설정 → 프린터 등록**을 열고 프린터 IP·일련번호·LAN Access Code를 저장합니다. **연결 진단**에 상태 포트와 카메라의 연결 결과가 자동으로 표시됩니다. Mac 앱은 Access Code를 로그인 키체인에 저장하고 재실행 시 등록한 프린터에 연결합니다. 등록 해제는 연결을 중지하고 저장한 등록 정보와 키체인 항목을 삭제합니다.

### 터미널에서 실행

프린터와 연결 가능한 네트워크에서 아래 명령의 `P1S_IP`와 `P1S_SERIAL`을 장비 정보로 바꿉니다. LAN Access Code는 실행 중 터미널에 입력합니다.

```sh
.venv/bin/printowl serve --open-browser --printer-host 'P1S_IP' --printer-serial 'P1S_SERIAL'
```

Mac 앱만 설치한 경우 위 명령의 `.venv/bin/printowl` 자리에 앱에 들어 있는 실행 파일 경로를 넣습니다. 앱을 Applications 폴더로 옮겼다면 `/Applications/printowl.app/Contents/Resources/backend/printowl`입니다.

상단의 **데이터** 메뉴에서 **Live · P1S LAN 직접 수신(읽기 전용)**을 고르고 **전환**을 누릅니다. printowl은 현재 펌웨어와 접속 모드에서 허용되는 브로커의 상태 보고를 TLS로 구독합니다. 기본 신뢰 인증서는 설치된 Bambu Studio의 공개 CA 묶음입니다. 지원되는 다른 CA 묶음은 `--ca-file`로 지정할 수 있습니다.

기본 화면은 P1S 직접 수신입니다. 연결을 설정하기 전에는 프린터 미연결로 표시합니다. 장비 없이 예제를 보려면 **설정 → 테스트 도구**를 엽니다. 프린터 연동은 읽기 전용입니다. 실제 P1S의 출력 진행률과 카메라 수신을 별도 읽기 경로에서 확인했습니다. Mac의 직접 LAN 접근은 사용 환경마다 확인해야 합니다.

### 카메라와 자동 Vision 감시

같은 실행 명령에 `--camera`를 추가하면 알려진 P1S 카메라 연결을 별도로 시도합니다. 인증서와 장비 이름 검증에 성공하고 새 프레임을 받으면 **출력**과 **대시보드** 탭에 JPEG를 표시합니다. 접속 모드 및 펌웨어에 따라 이 경로의 가용성은 달라질 수 있습니다.

출력 중 로컬 Ollama의 `qwen3.5:9b-q4_K_M` 모델로 새 프레임을 자동 판독합니다. 판독 시작 사이에는 최소 10초를 둡니다. 같은 작업의 판독 가능한 연속 프레임 두 장에서 풀린 필라멘트가 의심되면 출력 화면에 알림을 띄우고 작업 이력에 근거 프레임 식별자를 남깁니다. 영상은 실행 중 메모리에만 유지합니다. **최신 프레임 판독**으로 수동 확인도 가능합니다.

### 외부에서 보기와 iPhone 앱

Mac에 Tailscale Serve를 구성하면 같은 Tailscale 계정으로 외부 브라우저와 iPhone에서 진행률, 카메라와 자동 감시 알림을 확인할 수 있습니다. iPhone 앱은 iOS 17 이상을 지원하며 대시보드, 출력 전 점검, 작업 기록, 필라멘트, 정비를 볼 수 있습니다. iPhone 연결과 알림은 앱의 설정에서 관리합니다. [외부 연결 설정](docs/REMOTE_ACCESS.md) · [iPhone 앱 설치](ios/README.md)

### 설치 지역 외기

**설정 → 외기 지역**에서 지역 이름과 위·경도를 저장하면 **출력 전 점검**에서 Open-Meteo의 외기 기온, 상대습도, 구간 강수량을 표시합니다. 모델값의 유효 시각과 앱의 조회 시각을 구분합니다. 설정한 좌표는 소수점 셋째 자리로 반올림해 외기 조회에 사용합니다.

## 소스에서 빌드

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/printowl serve --open-browser
```

공개 소스의 자동 검사는 `python3 -B -m unittest discover -s tests`로 실행합니다. Mac 앱을 빌드하려면 Apple Silicon Mac에 Xcode 명령줄 도구와 `uv`를 설치하고 `bash packaging/macos/build.sh`를 실행합니다.
