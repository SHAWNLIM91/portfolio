# SHAWNLIM91 · Portfolio

## [printowl](./printowl/)　3D 프린터 원격 모니터

[0.2.2 프로젝트 제출문](./printowl/docs/releases/0.2.2.md)　·　[0.3.0 추가 개발과 실사진 검증](./printowl/docs/releases/0.3.0.md)　·　[전체 변경 이력](./printowl/CHANGELOG.md)　·　[배포 파일](https://github.com/SHAWNLIM91/portfolio/releases/tag/printowl-v0.3.0)

장시간 출력 중인 **Bambu Lab P1S**를 집 밖에서도 확인하려고 만들었습니다. 집에 둔 PC 하나로 여러 P1S의 상태와 카메라를 모으고, Mac과 iPhone에서 각각 원하는 프린터를 선택합니다. 필라멘트가 풀려 쌓이는 징후가 반복되면 잠금 화면으로 알립니다. [오탐으로 확인한 사진](./printowl/docs/ALWAYS_ON.md#review)을 같은 프린터의 다음 로컬 판독에 활용합니다.

[![합성 데이터로 시연한 printowl 원격 대시보드와 iPhone 앱](./printowl/assets/portfolio/multiple-printers.png)](./printowl/)

**0.3.0**　[스풀 잔량과 부품별 정비 주기](./printowl/docs/ALWAYS_ON.md#supplies)를 관리합니다. [공개 실사진 검증](./printowl/docs/VISION_EVALUATION.md)에서 엉킴 라벨 9장을 모두 놓쳐 카메라 직접 확인을 안내합니다.

**Python · SQLite · SwiftUI · AppKit · WebKit · Ollama · Tailscale**

[프로젝트와 실기 검증](./printowl/)　·　[상시 서버 설치 및 사용법](./printowl/docs/ALWAYS_ON.md)　·　[여러 대 연결](./printowl/docs/ALWAYS_ON.md#multiple)　·　[그림 가이드 PDF](./printowl/docs/printowl-server-guide.pdf)　·　[English](./printowl/#english)

One home PC monitors multiple Bambu Lab P1S printers over the local network. Hardware validation used one P1S. Concurrent collection was tested with simulated printers. The macOS and iPhone apps share print progress, camera frames and maintenance history over a private connection.
