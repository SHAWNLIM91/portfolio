# printowl

**Bambu Lab P1S의 출력을 Mac과 iPhone에서 지켜보는 개인 프로젝트**입니다. 집 PC가 상태와 카메라를 수신하고, 필라멘트가 풀려 쌓인 모습이 반복해서 보이면 확인을 요청합니다.

[상시 서버 설치와 사용법](../docs/ALWAYS_ON.md) · [여러 대 연결](../docs/ALWAYS_ON.md#multiple) · [그림 가이드 PDF](../docs/printowl-server-guide.pdf) · [iPhone 빌드](../ios/README.md) · [장비 없이 체험](#장비-없이-체험) · [English](#english)

![합성 데이터로 구성한 Mac 원격 대시보드와 iPhone 화면. 두 화면에 동일한 출력의 진행률과 온도가 표시됩니다.](../assets/portfolio/printowl-overview.png)

*공개 시연에는 합성 입력과 부엉이 아이콘을 사용했습니다. 원격 대시보드와 iPhone 시뮬레이터의 화면입니다.*

## 개발 과정과 배포 파일

| 버전 | 개발 기록 | 다운로드 |
| --- | --- | --- |
| **0.3.0** | [필라멘트 잔량 자동 차감과 정비 알림, 실사진 26장 검증](../docs/releases/0.3.0.md) | [0.3.0 릴리스](https://github.com/SHAWNLIM91/portfolio/releases/tag/printowl-v0.3.0) |
| **0.2.2** | [AI Agent 개별 프로젝트 제출문 · 문제 정의부터 구현과 검증까지](../docs/releases/0.2.2.md) | [0.2.2 릴리스](https://github.com/SHAWNLIM91/portfolio/releases/tag/printowl-v0.2.2) |

[첫 공개부터 버전별 변경 이력 보기](../CHANGELOG.md) · [전체 릴리스](https://github.com/SHAWNLIM91/portfolio/releases)

## 왜 집에 서버를 두었나

처음에는 작업용 노트북이 프린터에 직접 연결됐습니다. 노트북을 들고 외출하자 집에 남은 P1S에서 새 데이터를 받을 기기가 사라졌습니다. 그래서 인텔 맥북에 Boot Camp로 Windows를 설치하고 **집에 남는 수집 서버**로 사용했습니다. 외출할 때는 클라이언트만 들고 갑니다.

![집 안 P1S와 Windows 서버, 집 밖 Mac·iPhone의 연결 경로](../assets/portfolio/server-map.svg)

- **출력 전**　microSD 장착, 읽기, 쓰기 근거를 따로 보여 줍니다. 설치 지역의 외기와 보관한 필라멘트 정보도 확인합니다.
- **출력 중**　진행률, 레이어, 남은 시간, 온도, 필라멘트 공급원과 목표 설정을 확인합니다. 장비가 제공한 항목만 표시합니다.
- **출력 후**　월별로 작업을 찾고 부품별 교체 날짜와 당시 사용시간을 기록합니다. iPhone에서 수정한 정비 내역은 같은 서버에 연결한 Mac에서도 확인할 수 있습니다.

## 여러 대를 쓸 때

서버 한 대가 등록된 P1S의 상태와 카메라를 동시에 수집합니다. Mac에서 2호기의 필라멘트를 등록하는 동안 iPhone에서는 1호기의 진행률을 볼 수 있습니다. 한 대만 쓰면 기존 주소와 기록을 유지하고 기기 선택 메뉴는 숨깁니다.

![합성 데이터로 촬영한 Mac 원격 화면의 2호기 68%와 iPhone 시뮬레이터의 1호기 17%](../assets/portfolio/multiple-printers.png)

**같은 작업 번호가 두 프린터에서 들어오면 어떻게 될까요?** 추가 프린터마다 [연결과 SQLite 저장소](../guardian/fleet.py)를 분리하고 경고 ID에 기기 구분값을 넣었습니다. 한쪽에서 정상 확인을 눌러도 다른 쪽 경고는 남습니다. [설정과 등록 해제](../docs/ALWAYS_ON.md#multiple) · [동시 수집 시험](../tests/test_fleet.py)

## 출력 전부터 완료까지

| 시점 | printowl 0.3.0에서 확인할 내용 |
| --- | --- |
| 출력 전 | 개봉·건조 후 경과일과 보관함 습도, 제품별 자료를 비교합니다. 지역 날씨는 외기 정보로 따로 남깁니다. |
| 출력 중 | 공급 위치로 스풀을 연결합니다. Mac에서 슬라이스한 3MF의 예상 사용량을 읽거나 iPhone에서 g을 입력해 작업에 저장합니다. |
| 출력 완료 | 완료 보고를 확인하면 한 번 차감합니다. 재연결로 관측이 끊겼거나 공급이 바뀌면 보류합니다. |
| 정비 시점 | 부품과 작업별로 직접 정한 주기가 오면 화면에 표시하고 설정된 ntfy로 알립니다. |

[스풀 관리와 정비 알림 사용법](../docs/ALWAYS_ON.md#supplies) · [반복 보고와 동시 수정 시험](../tests/test_inventory.py)

## 경고가 오탐이라면

**직접 카메라를 확인하세요.** [공개 실사진 평가](../docs/VISION_EVALUATION.md)에서 엉킴 라벨 9장 모두를 정상으로 분류했습니다. 결함 표시가 없는 17장의 오탐은 0건이었습니다. 이 표본으로 개인 P1S의 성능을 보장할 수 없습니다.

**경고 사진과 실시간 영상 비교 → 정상으로 표시 → 다음 판독에 같은 프린터의 정상 예시 반영**

서버는 같은 작업에서 이상이 반복될 때 처음과 5·10·15·20·25분에 알립니다. 사용자가 오탐으로 확인하면 그 사건의 알림을 끝냅니다. 경고 사진 한 장을 로컬 모델에 참고 자료로 제시합니다. 가중치는 바뀌지 않으며 새 이상은 다시 알릴 수 있습니다. [사진 보관과 삭제](../docs/ALWAYS_ON.md#review)

30분에 서버가 여섯 번의 발송 수락과 최신 근거, 작업 연속성, 정상 확인 여부를 대조합니다. **실기 자동 일시정지는 꺼져 있습니다.** 검증된 모의 장비에서만 작업 ID를 지정해 한 번 요청하고, 통신 수락과 실제 상태 보고를 분리해 확인했습니다. [판단 코드](../guardian/vision_pause.py) · [모의 시험](../tests/test_vision_cycle.py)

## 만들면서 해결한 문제

| 관찰한 현상 | 설계와 확인 방법 |
| --- | --- |
| 셀룰러에서 새 프레임을 기다릴 때 영상이 깜빡였습니다. | 다음 JPEG를 디코딩한 뒤 교체합니다. 갱신이 끊기면 지난 화면을 숨깁니다. [iPhone 구현](../ios/Printowl/Monitor.swift) · [원격 화면](../guardian/remote_dashboard.py) |
| Windows에서 정상 출력도 판독 시간이 60초를 넘었습니다. | Windows의 판독 제한을 180초로 조정했습니다. 재검증한 정상 출력 세 건은 약 160초, 100초, 90초가 걸렸습니다. 느린 판독은 감지 공백을 만들 수 있습니다. [로컬 모델 호출](../guardian/local_vision.py) |
| 한 장의 사진에서는 출력물과 늘어진 필라멘트를 혼동할 수 있습니다. | 같은 출력에서 서로 다른 연속 두 장의 수신 간격이 120초 이내이고 둘 다 충분히 선명한 이상 소견일 때만 사건을 엽니다. 작업 변경이나 판독 실패 시 누적을 초기화합니다. [감시 로직](../guardian/auto_vision.py) |
| 휴대폰과 Mac이 같은 기록을 동시에 수정할 수 있습니다. | SQLite에 변경 버전을 저장하고 오래된 편집을 거절합니다. 두 기기에서 수정과 원복을 대조했습니다. [저장소](../guardian/store.py) · [원격 API](../guardian/remote_read.py) |

## 검증 범위

Mac과 서버는 **0.3.0**, iPhone은 **0.3.0 빌드 12**입니다. 실기 기록은 기존 P1S 한 대에서 확인한 결과입니다.

| 검증 방식 | 결과 |
| --- | --- |
| 여러 대 동시 수집 · 모의 | 같은 작업 ID로 17%와 68%를 동시에 전달했습니다. 카메라, 정상 확인, 정비 시간과 스풀을 분리했고 등록 해제·재등록 후 기존 이력을 확인했습니다. 실제 P1S 여러 대의 동시 부하는 측정하지 않았습니다. |
| 실제 P1S와 집 PC | 진행률 변화, 서로 다른 카메라 프레임 수신, 정상 출력의 로컬 Vision 판독을 확인했습니다. |
| 실제 iPhone과 Mac | Wi-Fi를 끈 iPhone에서 진행률과 카메라를 확인했습니다. iPhone에서 바꾼 정비 시간이 Mac에서 탭을 다시 열었을 때 일치했습니다. |
| 실제 잠금 화면 | printowl을 닫고 iPhone을 잠근 상태에서 ntfy **테스트 알림**을 확인했습니다. |
| 합성 데이터와 모의 시각 | 반복 이상, 5분 간격 최대 6회 발송, 정상 확인, 중복 차단, 오래된 상태와 작업 변경을 시험했습니다. [감시 테스트](../tests/test_auto_vision.py) · [알림 테스트](../tests/test_ntfy_push.py) |
| 남은 검증 | 개인 P1S의 연속 영상에 대한 오탐률·미탐률과 장비 자동 일시정지는 검증하지 않았습니다. microSD 인식만으로 읽기·쓰기 성공을 판정하지 않습니다. |

**실제 P1S에는 제어 명령을 보내지 않습니다.** 30분이 지나도 출력을 자동으로 멈추지 않습니다. 알림을 받으면 영상을 확인하고 필요한 조작은 사용자가 Bambu Studio나 Bambu Handy에서 합니다. printowl은 무인 출력의 안전을 보장하지 않습니다.

## 장비 없이 체험

Python 3.9 이상과 Git이 있으면 프린터, Tailscale, 모델 없이 실행할 수 있습니다. 이미 내려받았다면 `printowl` 폴더에서 마지막 줄만 실행합니다. Windows에서는 `python3` 대신 `py -3`을 사용할 수 있습니다.

```sh
git clone https://github.com/SHAWNLIM91/portfolio.git
cd portfolio/printowl
python3 -B -m guardian serve --port 8765 --db data/public-demo.sqlite3
```

터미널을 열어 둔 채 [정상 출력](http://127.0.0.1:8765/?view=print&scenario=mock-printing-normal) → [필라멘트 이상](http://127.0.0.1:8765/?scenario=mock-anomaly&auto_pause=off) → [microSD 오류 재생](http://127.0.0.1:8765/?view=preflight&scenario=replay-microsd-sample) 순으로 확인합니다. 브라우저에서는 `http://127.0.0.1:8765`의 **설정 → 테스트 도구**로도 들어갈 수 있습니다. 종료는 Ctrl+C입니다.

```sh
python3 -B -m unittest discover -s tests
```

## 실제 프린터로 사용하기

1. [Windows 상시 서버](../docs/ALWAYS_ON.md)를 P1S와 같은 집 네트워크에 둡니다. [Ubuntu](../docs/UBUNTU.md) 또는 [집에 두는 Mac](../docs/REMOTE_ACCESS.md)도 선택할 수 있습니다. 수집 서버는 한 대만 실행합니다.
2. [Mac 앱과 iPhone 연결](../docs/ALWAYS_ON.md#clients)에서 같은 서버 주소를 저장하고 셀룰러로 검사합니다.
3. [로컬 Vision과 ntfy](../docs/ALWAYS_ON.md#alerts)를 선택해서 구성합니다. 제3자 서비스의 동작과 전송 데이터는 [원격 연결 안내](../docs/REMOTE_ACCESS.md)에 정리했습니다.

[0.3.0의 배포 파일](https://github.com/SHAWNLIM91/portfolio/releases/tag/printowl-v0.3.0)에서 Windows x64 첫 설치는 **windows-x64-install.zip**으로 끝나는 파일을, 기존 서버 갱신은 **windows-update.zip**으로 끝나는 파일을 받으세요. Ubuntu 묶음과 Python wheel도 제공합니다. Mac과 iPhone은 [빌드 안내](../docs/ALWAYS_ON.md#clients)를 따르세요. 공증된 DMG, iPhone 개인 서명과 장비 설정은 포함하지 않습니다.

## English

**printowl** monitors one or more Bambu Lab P1S printers from macOS and iPhone. An always-on Windows PC on the printer’s LAN collects status and camera frames. The clients connect through Tailscale Serve. Python and SQLite keep job and maintenance history on the server. The Mac app uses AppKit and WebKit, and the iPhone app uses SwiftUI.

Version 0.3.0 links active trays to registered spools, debits confirmed usage once on completion and tracks storage readings and service intervals. [Testing on public photos](../docs/VISION_EVALUATION.md) found nine misses in nine spaghetti samples and no false positives among 17 unflagged frames. Check the camera directly.

For a local demo, run the commands [above](#장비-없이-체험) inside the checkout. For hardware use, [build the Windows installer](../packaging/windows/build_install.py), follow the [home server guide](../docs/ALWAYS_ON.md) and point both clients to the same private HTTPS URL.

[Multi-printer setup](../docs/ALWAYS_ON.md#multiple) is available on Windows and macOS hosts. Independent job histories, cameras and alert reviews were tested with simulated printers. Hardware checks used a single P1S.

After a false alarm, marking the incident normal ends its reminders. The local model uses the last confirmed example for that printer alongside the next frame. No model weights change. Only a simulated job-conditional adapter was tested at the 30-minute deadline.

Cellular monitoring, normal-print inference, cross-device edits and a locked-screen ntfy test were verified on hardware. Repeated anomalies were simulated. The printer integration is read-only and automatic pause is disabled.
