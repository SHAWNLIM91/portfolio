# SHAWNLIM91 · Portfolio

## [printowl](https://github.com/SHAWNLIM91/printowl)　Bambu Lab P1S 원격 모니터

**The print failed. The owl didn't.**　출력은 실패했다. 부엉이는 실패하지 않았다.

4인치 어댑터를 출력하다가 iPhone으로 필라멘트 엉킴 알림을 받았습니다. 카메라를 열어 보니 베드 위에 노란 스파게티가 한가득이었습니다.

[![왼쪽은 필라멘트 엉킴을 세 번 연속 의심한 실제 iPhone 알림입니다. 오른쪽은 실패한 P1S 출력 사진입니다.](./printowl/assets/portfolio/printowl-p1s-2026-12-26.svg)](https://github.com/SHAWNLIM91/printowl)

*실제 P1S 카메라 사진과 알림입니다. 개인정보 보호를 위해 iPhone 배경은 AI로 만들었습니다.*

집에 있는 PC가 프린터 상태와 카메라 영상을 수집합니다. 필라멘트가 엉킨 모습이 반복되면 휴대폰에 확인을 요청합니다. 실제 장비는 알림 전용입니다. P1S 한 대로 실기 확인을 했고 여러 대 동시 연결은 모의 시험으로 검증했습니다.

**[독립 오픈소스 프로젝트](https://github.com/SHAWNLIM91/printowl)**로 옮겼습니다. 최신 코드, 설치 파일, 오류 제보와 아이디어는 새 저장소에서 관리합니다. 이곳에는 0.5.3까지의 작업 기록을 보관합니다.

**0.5.3**에서는 Mac과 iPhone에서 실패 사진을 등록하고 프린터별로 다시 볼 수 있습니다. 한 장을 다음 로컬 판독에 참고합니다. [실제 알림 사례와 검증 결과](./printowl/docs/releases/0.5.3.md)에서 무엇을 확인했고 어떤 검증이 남았는지 정리했습니다.

[프로젝트 · GPLv3](https://github.com/SHAWNLIM91/printowl) · [한국어](https://github.com/SHAWNLIM91/printowl/blob/main/README.ko.md) · [다운로드](https://github.com/SHAWNLIM91/printowl/releases/latest) · [기여 방법](https://github.com/SHAWNLIM91/printowl/blob/main/CONTRIBUTING.md) · [이슈](https://github.com/SHAWNLIM91/printowl/issues)

### 개발 기록

- [0.5.3 · 엉킴 알림부터 실패 사례 비교까지](./printowl/docs/releases/0.5.3.md)
- [0.3.0 · 스풀 관리와 공개 실사진 26장 평가](./printowl/docs/releases/0.3.0.md)
- [0.2.2 · AI Agent 프로젝트 제출문](./printowl/docs/releases/0.2.2.md)

**Python · SQLite · SwiftUI · AppKit · WebKit · Ollama · OpenCV**

printowl monitors Bambu Lab P1S printers from a computer on the same network. The alert and camera photo above are real. The iPhone wallpaper was generated for privacy. You decide whether to stop the print. [Visit the standalone open-source project](https://github.com/SHAWNLIM91/printowl).
