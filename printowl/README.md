# printowl

[한국어](#한국어) · [English](#english)

## 한국어

**printowl**은 Bambu Lab P1S의 출력 상태와 카메라를 Mac과 iPhone에서 확인하는 읽기 전용 모니터입니다. 로컬 Vision이 같은 작업의 서로 다른 프레임에서 풀린 필라멘트 징후를 반복 확인하면 대시보드에 알리고, 판단 근거를 작업 이력에 남깁니다. 출력 전 microSD 점검과 스풀·정비 기록도 지원합니다.

- Python 서버와 SQLite가 관측 및 작업 이력을 관리합니다. Mac 앱은 AppKit·WebKit, iPhone 앱은 SwiftUI로 구성합니다.
- 0.1.14에는 iPhone 앱 0.1.5(빌드 6)의 서버 버전·호환성 표시, 선택형 네이티브 APNs 알림, 실패 시 복원을 지원하는 Windows 업데이트 소스가 포함됩니다.
- 실제 P1S에서 상태·카메라와 정상 출력의 Vision 판독을 확인했습니다. APNs 어댑터, 반복 이상과 Windows 업데이트 복원은 모의로 검증했습니다. 실제 잠금 화면 알림 전달과 프린터 자동 일시정지는 미검증입니다.

[iPhone 설정](ios/README.md) · [원격 모니터링](docs/REMOTE_ACCESS.md)

## English

**printowl** is a read-only monitor for the Bambu Lab P1S on Mac and iPhone. When local vision finds signs of loose filament in separate frames from the same print, printowl alerts the user and records the evidence in the job history. It also includes a pre-print microSD check and spool and maintenance records.

- Python and SQLite handle telemetry and job history. The Mac app uses AppKit and WebKit, and the iPhone app uses SwiftUI.
- v0.1.14 includes server-version and compatibility information in iPhone app 0.1.5 (build 6), optional native APNs notifications, and a Windows updater with rollback on failure.
- P1S telemetry, camera frames, and vision on a normal print were checked on hardware. The APNs adapter, repeated anomaly alerts, and Windows rollback were tested with simulated inputs. Lock-screen delivery and automatic pausing on hardware remain unverified.

[iPhone setup (Korean)](ios/README.md) · [Remote monitoring (Korean)](docs/REMOTE_ACCESS.md)

## 장비 없이 시연 · Try without a printer

Python 3.9 이상에서 아래 명령을 실행합니다. 모의·재생 화면은 프린터나 모델 없이 열립니다.

Run the following with Python 3.9 or later. The mock and replay views run without a printer or model.

```sh
python3 -B -m guardian serve --port 8765 --db data/public-demo.sqlite3
```

[정상 출력 · Normal print](http://127.0.0.1:8765/?view=print&scenario=mock-printing-normal) · [이상 알림 · Anomaly alert](http://127.0.0.1:8765/?scenario=mock-anomaly&auto_pause=off) · [합성 microSD 재생 · Synthetic microSD replay](http://127.0.0.1:8765/?view=preflight&scenario=replay-microsd-sample)

```sh
python3 -B -m unittest discover -s tests
```

<img src="assets/portfolio/mac-print-demo.png" alt="printowl Mac demo with synthetic data" width="740">
<img src="assets/portfolio/iphone-print-demo.png" alt="printowl iPhone demo with synthetic data" width="260">
