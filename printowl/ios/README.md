# printowl for iPhone

iOS 17 이상용 SwiftUI 모니터입니다. printowl 서버가 보내는 출력 상태, 카메라, 현재 필라멘트 공급원과 장비 설정을 표시합니다. 상단 메뉴에서 월별 작업 기록과 부품별 정비를 조회할 수 있습니다. Tailscale 소유자는 **필라멘트 → 스풀 등록**과 Vision 경고 카드의 **정상으로 표시**를 사용할 수 있습니다.

## iPhone에서 실행

1. Mac에서 [Printowl.xcodeproj](Printowl.xcodeproj)를 Xcode로 엽니다.
2. `Printowl` 타깃의 **Signing & Capabilities**에서 본인의 Team을 고릅니다. Xcode에서 기본 Bundle Identifier가 이미 사용 중이라고 안내하면 고유한 값으로 변경합니다.
3. Mac과 신뢰 관계를 맺은 iPhone에서 Developer Mode를 켭니다. Xcode의 실행 대상에서 iPhone을 선택하고 Run을 눌러 앱을 설치합니다. [Apple의 기기 실행 절차](https://developer.apple.com/documentation/xcode/running-your-app-on-simulated-or-physical-devices)
4. iPhone에서 Mac과 같은 비공개 Tailscale 네트워크에 연결합니다. printowl **설정**에 Mac에서 구성한 Serve 주소를 입력합니다. 기본 HTTPS 포트와 `:8443`을 지원합니다.
5. 연결 후 출력 상태와 카메라의 각 마지막 수신 시각을 확인합니다. **앱을 보고 있을 때 시스템 알림**을 켜면 앱을 열어 둔 동안 경고 배너와 소리를 받을 수 있습니다.

## 잠금 화면 알림

Xcode에서 Push Notifications 권한이 있는 팀을 고르고 **Signing & Capabilities → Push Notifications**를 활성화해 iPhone 앱을 서명합니다. Personal Team 무료 개발용 서명으로는 `aps-environment`를 부여할 수 없습니다. [Apple 지원 역량](https://developer.apple.com/help/account/reference/supported-capabilities-ios) · [APNs 서명 권한](https://developer.apple.com/documentation/bundleresources/entitlements/aps-environment)

Mac 설치본 0.1.13 또는 `.[push]`를 설치한 소스 서버에서 DB 옆 `print_guardian.apns.json`을 구성합니다. 필드는 `team_id`, `key_id`, `topic`, `environment`, `private_key`입니다. `topic`은 실제 서명한 Bundle Identifier이며, 개발용 `aps-environment`에는 `development`를 입력합니다. `private_key`는 같은 폴더에 둔 APNs `.p8` 파일의 이름입니다. 설정 파일과 키 파일은 서버 계정만 읽게 합니다. [Apple 토큰 인증 안내](https://developer.apple.com/documentation/usernotifications/establishing-a-token-based-connection-to-apns)

서버를 열고 iPhone printowl 설정에서 잠금 화면 알림을 허용합니다. **테스트 알림**을 누른 뒤 화면을 잠그면 서버가 약 7초 뒤 발송을 시도합니다. 실제 출력 경고는 등록한 서버의 카메라와 Vision에 최신 반복 판독이 있을 때 전송됩니다. 항상 켜 두는 부트캠프를 쓴다면 부트캠프 서버를 업데이트하고 그 서버의 주소에 등록합니다.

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
