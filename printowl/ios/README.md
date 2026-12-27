# printowl for iPhone

iOS 17 이상용 SwiftUI 모니터입니다. printowl 서버가 보내는 출력 상태, 카메라, 현재 필라멘트 공급원과 장비 설정을 표시합니다. 상단 메뉴에서 월별 작업 기록과 부품별 정비를 조회할 수 있습니다. Tailscale 소유자는 **필라멘트 → 스풀 등록**과 Vision 경고 카드의 **정상으로 표시**를 사용할 수 있습니다.

## 필라멘트와 정비

**필라멘트**에서 스풀 등록 후 공급 위치와 보관함 습도를 관리합니다. 새 출력이 시작되면 작업을 펼쳐 자동 선택된 스풀과 예상 사용량을 확인하고 저장하세요. 완료 보고에서 한 번만 차감합니다. **정비**에서 부품과 작업별 알림 주기를 직접 정하세요. [입력 예시와 차감 보류 조건](../docs/ALWAYS_ON.md#supplies)

원격 연결이 끊어지면 iPhone의 인터넷과 Tailscale, 집 서버의 온라인 상태를 확인하세요. 자동 재연결 후 탭의 새로고침으로 다른 기기의 변경을 불러오세요.

## 경고 사진 확인

0.3.0 빌드 12에서 0.3.0 서버에 연결하면 **출력** 탭에서 실시간 영상과 경고 당시 사진, 발송 횟수와 30분 판단 상태를 비교할 수 있습니다. 오탐이면 **정상으로 표시 → 정상으로 기록**을 누릅니다. 사진이 남아 있으면 집 서버에서 해당 프린터의 다음 판독에 정상 예시로 사용합니다. [보관 기간과 삭제](../docs/ALWAYS_ON.md#review)를 확인하세요. 현재 P1S의 일시정지는 Studio나 Handy에서 직접 합니다.

## 실패한 사진 등록과 조회

이 소스의 iPhone 앱을 빌드해 0.5.3 서버에 연결합니다. **출력 → 실패사례 등록하기**에서 **현재 화면 등록** 또는 **사진 선택 후 등록**을 누릅니다. **실패사례 목록**에서 선택한 프린터의 사진과 등록 시각을 최신순으로 네 장씩 확인합니다. [보관 수량과 비교 방식](../docs/releases/0.5.3.md)

## 여러 대에서 한 대 선택

![프린터 두 대를 각 앱에서 선택한 합성 시연 화면](../assets/portfolio/multiple-printers.png)

1. [집 서버의 로컬 설정](../docs/ALWAYS_ON.md#multiple)에서 두 번째 P1S를 등록합니다.
2. 서버 주소 하나를 저장하고 상단 printowl 아래의 프린터 이름을 누릅니다. 목록에서 진행률과 경고를 보고 선택합니다.
3. 필라멘트나 정비 내역을 저장하기 전에 이름을 확인하세요. 프린터를 바꾸면 기존 영상과 작성 중인 입력을 비웁니다. 한 대만 등록된 서버에서는 선택 메뉴가 숨겨집니다.

## iPhone에서 실행

1. Mac에서 [Printowl.xcodeproj](Printowl.xcodeproj)를 Xcode로 엽니다.
2. `Printowl` 타깃의 **Signing & Capabilities**에서 본인의 Team을 고릅니다. Xcode에서 기본 Bundle Identifier가 이미 사용 중이라고 안내하면 고유한 값으로 변경합니다.
3. Mac과 신뢰 관계를 맺은 iPhone에서 Developer Mode를 켭니다. Xcode의 실행 대상에서 iPhone을 선택하고 Run을 눌러 앱을 설치합니다. [Apple의 기기 실행 절차](https://developer.apple.com/documentation/xcode/running-your-app-on-simulated-or-physical-devices)
4. iPhone에서 집 PC와 동일한 소유자 계정으로 Tailscale을 연결합니다. printowl **설정 → Tailscale HTTPS 주소**에 [집 서버의 Serve 주소](../docs/ALWAYS_ON.md#clients)를 입력하고 **주소 저장**을 누릅니다. 기본 HTTPS 포트와 `:8443`을 지원합니다.
5. 연결 후 출력 상태와 카메라의 각 마지막 수신 시각을 확인합니다. **앱을 보고 있을 때 시스템 알림**을 켜면 앱을 열어 둔 동안 경고 배너와 소리를 받을 수 있습니다.

## 잠금 화면 알림

무료 ntfy 앱으로 [잠금 화면 알림을 설정하고 시험](../docs/ALWAYS_ON.md#alerts)할 수 있습니다. 이때 기본 `Printowl` 스킴을 사용합니다. printowl에서 같은 경고를 정상으로 표시하거나 정비 이력을 편집할 수 있습니다.

### 선택 사항 · 네이티브 APNs

네이티브 APNs 알림과 단말 수신 기록에는 유료 Apple Developer Program의 Push Notifications와 App Groups 권한이 필요합니다. Xcode에서 `PrintowlPush` 스킴을 선택하고 `PrintowlPush`와 `PrintowlNotificationService` 타깃의 서명 팀을 같은 개발팀으로 설정합니다. [Apple 지원 역량](https://developer.apple.com/help/account/reference/supported-capabilities-ios) · [APNs 서명 권한](https://developer.apple.com/documentation/bundleresources/entitlements/aps-environment)

[PrintowlPush.xcconfig](Signing/PrintowlPush.xcconfig)의 앱 Bundle Identifier와 App Group을 개발팀에 등록한 값으로 설정합니다. 확장 Bundle Identifier는 앱 식별자에 `.NotificationService`를 붙인 값입니다. 두 App ID에 같은 App Group을 연결하고 `PrintowlPush` 앱 ID에서 Push Notifications를 활성화합니다.

APNs를 지원하는 printowl 설치본 또는 `.[push]`를 설치한 소스 서버에서 DB 옆 `print_guardian.apns.json`을 구성합니다. 필드는 `team_id`, `key_id`, `topic`, `environment`, `private_key`입니다. `topic`은 `PrintowlPush`의 실제 Bundle Identifier입니다. Debug 서명에는 `development`, 배포용 Release 서명에는 `production`을 사용합니다. `private_key`는 같은 폴더에 둔 APNs `.p8` 파일의 이름입니다. 설정 파일과 키 파일은 서버 계정만 읽게 합니다. [Apple 토큰 인증 안내](https://developer.apple.com/documentation/usernotifications/establishing-a-token-based-connection-to-apns)

서버를 열고 iPhone printowl 설정에서 잠금 화면 알림을 허용합니다. **테스트 알림**을 누른 뒤 화면을 잠그면 서버가 약 7초 뒤 발송을 시도합니다. 실제 출력 경고는 등록한 서버의 카메라와 Vision에 최신 반복 판독이 있을 때 전송됩니다. 항상 켜 두는 부트캠프를 쓴다면 부트캠프 서버를 업데이트하고 그 서버의 주소에 등록합니다.

알림 확장은 실제 경고가 제공한 수신 토큰을 설정에 선택한 Tailscale 서버에 전송합니다. 단말에서 선택한 서버와 알림을 등록한 서버가 일치해야 수신 기록을 남길 수 있습니다. 서버에 도달하지 못해도 iOS는 받은 알림 내용을 표시합니다. 주소에는 `https://mac-name.tailnet-name.ts.net`처럼 호스트 또는 지원 포트까지만 넣습니다.

## 개발 빌드

```shell
xcodebuild -project ios/Printowl.xcodeproj -scheme Printowl \
  -configuration Debug -destination 'generic/platform=iOS Simulator' \
  CODE_SIGNING_ALLOWED=NO build
xcodebuild -project ios/Printowl.xcodeproj -scheme Printowl \
  -configuration Release -destination 'generic/platform=iOS' \
  CODE_SIGNING_ALLOWED=NO build
xcodebuild -project ios/Printowl.xcodeproj -scheme PrintowlPush \
  -configuration Release -destination 'generic/platform=iOS' \
  CODE_SIGNING_ALLOWED=NO build
```

Debug 시뮬레이터는 로컬 테스트용 `http://127.0.0.1` 또는 `http://localhost`와 테스트 포트를 허용합니다. 테스트 서버는 `/api/v1/print`의 버전 1 스냅샷, `/api/v1/frame.jpg?frame=<SHA-256>`의 일치하는 최신 JPEG와 `/api/v1/views/{dashboard|preflight|jobs|materials|maintenance}`의 카드 데이터를 반환합니다. 단말용 빌드는 비공개 Serve HTTPS 주소를 받습니다. 카메라와 출력 상태의 신선도는 각각 검사합니다.

화면의 부엉이 벡터와 홈 화면 아이콘은 [제공된 pictogram.svg](../assets/printowl-designs/pictogram.svg)를 사용합니다.
