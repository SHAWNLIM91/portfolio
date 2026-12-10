# printowl for iPhone

iOS 17 이상용 SwiftUI 모니터입니다. Mac의 printowl 서버가 보내는 진행률, 레이어, 남은 시간, 노즐·베드 온도, P1S 카메라, 자동 Vision 경고를 표시합니다. iPhone은 Mac의 읽기 전용 연결로 접근합니다. 상단 메뉴에서 출력, 대시보드, 출력 전 점검, 작업 기록, 필라멘트, 정비, 설정을 열 수 있습니다.

## iPhone에서 실행

1. Mac에서 [Printowl.xcodeproj](Printowl.xcodeproj)를 Xcode로 엽니다.
2. `Printowl` 타깃의 **Signing & Capabilities**에서 본인의 Team을 고릅니다. Xcode에서 기본 Bundle Identifier가 이미 사용 중이라고 안내하면 고유한 값으로 변경합니다.
3. Mac과 신뢰 관계를 맺은 iPhone에서 Developer Mode를 켭니다. Xcode의 실행 대상에서 iPhone을 선택하고 Run을 눌러 앱을 설치합니다. [Apple의 기기 실행 절차](https://developer.apple.com/documentation/xcode/running-your-app-on-simulated-or-physical-devices)
4. iPhone에서 Mac과 같은 비공개 Tailscale 네트워크에 연결합니다. printowl **설정**에 Mac에서 구성한 Serve 주소를 입력합니다. 기본 HTTPS 포트와 `:8443`을 지원합니다.
5. 연결 후 출력 상태와 카메라의 각 마지막 수신 시각을 확인합니다. 이상 알림은 앱 화면에 표시됩니다. **앱을 보고 있을 때 시스템 알림**을 켜면 iOS 배너와 소리도 받을 수 있습니다. iOS 배너 동작은 앱이 열려 있는 동안에 한합니다.

Mac에서 printowl과 Tailscale Serve가 동작 중이어야 합니다. 주소에는 `https://mac-name.tailnet-name.ts.net`처럼 호스트 또는 지원 포트까지만 넣습니다.

## 개발 빌드

```shell
xcodebuild -project ios/Printowl.xcodeproj -scheme Printowl \
  -configuration Debug -destination 'generic/platform=iOS Simulator' \
  CODE_SIGNING_ALLOWED=NO build
xcodebuild -project ios/Printowl.xcodeproj -scheme Printowl \
  -configuration Release -destination 'generic/platform=iOS' \
  CODE_SIGNING_ALLOWED=NO build
```

Debug 시뮬레이터는 로컬 테스트용 `http://127.0.0.1` 또는 `http://localhost`와 테스트 포트를 허용합니다. 테스트 서버는 `/api/v1/print`의 버전 1 스냅샷, `/api/v1/frame.jpg?frame=<SHA-256>`의 일치하는 최신 JPEG와 `/api/v1/views/{dashboard|preflight|jobs|materials|maintenance}`의 카드 데이터를 반환합니다. 단말용 빌드는 비공개 Serve HTTPS 주소를 받습니다. 카메라와 출력 상태의 신선도는 각각 검사합니다.

화면의 부엉이 벡터와 홈 화면 아이콘은 [제공된 pictogram.svg](../assets/printowl-designs/pictogram.svg)를 사용합니다.
