# printowl 변경 이력

[프로젝트 소개](README.md) · [전체 릴리스와 다운로드](https://github.com/SHAWNLIM91/portfolio/releases) · [상시 서버 설치와 사용법](docs/ALWAYS_ON.md)

출력 전 점검부터 원격 감시, 스풀 관리와 실패 사례 비교까지의 기록입니다. 0.4.0부터 0.5.3까지의 개발 내역은 0.5.3에 모았습니다. 이전 공개 버전은 당시 소스와 배포 파일로 연결됩니다.

| 개발 기록 | 이 글에서 다루는 질문 |
| --- | --- |
| [0.5.3 · 실제 엉킴 알림과 실패 사례](docs/releases/0.5.3.md) | 휴대폰으로 어떤 알림이 왔고, 저장한 사진은 다음 판독에 어떻게 쓰일까요? |
| [0.2.2 · AI Agent 개별 프로젝트 제출문](docs/releases/0.2.2.md) | 어떤 불편에서 시작했고, AI의 오판을 어떻게 다뤘을까요? |
| [0.3.0 · 추가 개발과 실사진 검증](docs/releases/0.3.0.md) | 잔량 차감과 정비 알림을 어떻게 구현했고, 실사진에서 무엇을 놓쳤을까요? |

## [0.5.3](docs/releases/0.5.3.md) · 실패 사례를 다시 보는 방법

| 버전 | 달라진 점 |
| --- | --- |
| 0.5.3 | Mac과 iPhone에서 선택한 프린터의 실패 사진과 등록 시각을 최신순으로 네 장씩 봅니다. |
| 0.5.2 | 현재 카메라 화면이나 선택한 사진을 프린터별로 최대 300장 보관합니다. 중복을 제외하고 다음 로컬 판독에 한 장을 참고합니다. |
| 0.5.1 | 보조 감시를 설정한 Windows 서버가 첫 레이어부터 판독합니다. 같은 출력에서 엉킴이 세 번 연속 의심되면 카메라 확인을 요청합니다. 녹화와 판독 상태를 구분합니다. |
| 0.5.0 | [보조 모델과 화면 변화 검사](docs/ALWAYS_ON.md#scout)로 다음 로컬 판독 시점을 앞당깁니다. |
| 0.4.2 | Windows에서 출력별 영상과 판독 이력을 남기고, 엉킴·들뜸·이탈과 감시 중단을 구분합니다. |
| 0.4.1 | [BLE 보관함 센서](docs/ALWAYS_ON.md#drybox)를 스풀에 연결하고 최근 24회 온습도, 습도 상한과 수신 지연을 봅니다. |
| 0.4.0 | [홈 화면 웹앱](docs/ALWAYS_ON.md#clients)에서 프린터를 선택하고 작업 기록을 수정하거나 웹 푸시를 설정할 수 있습니다. |

## [0.3.0](https://github.com/SHAWNLIM91/portfolio/releases/tag/printowl-v0.3.0) · 스풀 잔량과 정비 알림

2026-12-14 · [이전 버전과 비교](https://github.com/SHAWNLIM91/portfolio/compare/printowl-v0.2.2...printowl-v0.3.0) · [소스](https://github.com/SHAWNLIM91/portfolio/tree/printowl-v0.3.0/printowl)

- **출력 전**　개봉·건조 후 경과일과 보관함 습도를 확인합니다. Bambu Lab PLA Basic, PETG HF, ASA의 제품별 기준을 적용합니다.
- **출력 중**　보고된 AMS 슬롯이나 외부 공급 위치로 스풀을 연결합니다. Mac에서는 단일 플레이트·단일 소재 3MF에서 예상 사용량을 읽고 iPhone에서는 직접 입력할 수 있습니다.
- **출력 후**　같은 작업의 완료를 확인하면 저장한 사용량을 한 번 차감합니다. 공급이 달라지거나 관측이 끊겨 완료를 확인할 수 없으면 보류합니다.
- **정비와 접속**　사용자가 정한 부품별 정비 주기에 맞춰 화면과 ntfy로 알립니다. 원격 연결이 끊기면 Tailscale과 서버 확인 방법을 안내합니다.
- **검증**　전체 자동화 시험 306건, 공개 소스 시험 277건이 통과했습니다. [공개 실사진 26장 평가](docs/VISION_EVALUATION.md)에서는 엉킴 9장을 모두 놓쳤습니다. 알림이 없어도 카메라를 직접 확인하세요.

## [0.2.2](https://github.com/SHAWNLIM91/portfolio/releases/tag/printowl-v0.2.2) · 경고 사진과 정상 확인

2026-12-14 · [이전 버전과 비교](https://github.com/SHAWNLIM91/portfolio/compare/printowl-v0.2.0...printowl-v0.2.2) · [소스](https://github.com/SHAWNLIM91/portfolio/tree/printowl-v0.2.2/printowl)

- 경고 당시 사진과 실시간 영상을 비교할 수 있습니다. 오탐을 정상으로 표시하면 해당 경고의 반복 알림을 종료하고 같은 프린터의 다음 판독에 정상 예시 한 장을 제공합니다.
- 5분 간격 최대 6회 알림과 30분 뒤 동일 작업인지 다시 확인하는 절차를 시험했습니다. 자동 일시정지 동작은 모의 장비에서만 검증했습니다.
- 전체 시험 292건과 공개 소스 시험 263건이 통과했습니다. [당시의 기획과 검증 범위](docs/releases/0.2.2.md)를 제출문에서 읽을 수 있습니다.

## [0.2.0](https://github.com/SHAWNLIM91/portfolio/releases/tag/printowl-v0.2.0) · 여러 대의 P1S 관리

2026-12-14 · [이전 버전과 비교](https://github.com/SHAWNLIM91/portfolio/compare/printowl-v0.1.18...printowl-v0.2.0) · [소스](https://github.com/SHAWNLIM91/portfolio/tree/printowl-v0.2.0/printowl)

- 집 서버 한 대에서 여러 P1S를 수집하고 Mac과 iPhone에서 각각 프린터를 선택할 수 있습니다.
- 카메라, 작업, 알림과 정비 이력을 프린터별로 분리했습니다. 같은 작업 ID를 가진 모의 프린터 두 대로 확인했습니다.

## [0.1.18](https://github.com/SHAWNLIM91/portfolio/releases/tag/printowl-v0.1.18) · 집에 두는 상시 서버

2026-12-14 · [이전 버전과 비교](https://github.com/SHAWNLIM91/portfolio/compare/printowl-v0.1.14...printowl-v0.1.18) · [소스](https://github.com/SHAWNLIM91/portfolio/tree/printowl-v0.1.18/printowl)

- 노트북을 들고 외출해도 집에서 수집이 계속되도록 Windows 상시 서버 설치 절차와 그림 가이드를 추가했습니다.
- Mac과 iPhone에서 정비 시간을 수정하고 같은 기록을 확인할 수 있습니다. iPhone이 잠긴 상태에서 ntfy 테스트 알림을 확인했습니다.

## [0.1.14](https://github.com/SHAWNLIM91/portfolio/releases/tag/printowl-v0.1.14) · 앱 호환성과 서버 업데이트

2026-12-11 · [이전 버전과 비교](https://github.com/SHAWNLIM91/portfolio/compare/printowl-v0.1.10...printowl-v0.1.14) · [소스](https://github.com/SHAWNLIM91/portfolio/tree/printowl-v0.1.14/printowl)

- iPhone에 서버 버전과 기능 호환성을 표시하고 월별 작업 기록, 스풀 등록, 경고 정상 확인을 지원했습니다.
- 선택형 APNs 알림과 실패 시 복원 기능이 있는 Windows 업데이트 도구를 추가했습니다. 당시 APNs 전달 경로와 복원은 모의 환경에서 시험했습니다.

## [0.1.10](https://github.com/SHAWNLIM91/portfolio/releases/tag/printowl-v0.1.10) · 첫 공개

2026-12-10 · [소스](https://github.com/SHAWNLIM91/portfolio/tree/printowl-v0.1.10/printowl)

- 실제 P1S의 진행률, 레이어, 온도와 카메라를 Mac과 iPhone에서 확인하고, Tailscale을 통해 집 밖에서도 조회했습니다.
- Ollama에서 서로 다른 프레임의 엉킴 징후를 비교했습니다. 정상 출력은 실제 장비에서 확인했고 반복 이상은 합성 입력으로 시험했습니다.
