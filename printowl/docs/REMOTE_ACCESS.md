# printowl 원격 모니터

프린터와 같은 네트워크에 연결된 Mac의 printowl이 P1S 상태와 최신 카메라 프레임을 수신합니다. 외부에서는 동일한 Tailscale 계정으로 iPhone 앱이나 브라우저를 열어 진행률, 카메라, 자동 비전 알림을 확인합니다. Mac이 깨어 있고 printowl과 Tailscale이 실행 중이어야 합니다.

원격 연결은 Tailscale Serve의 HTTPS와 소유자 계정을 사용합니다. 서비스는 서버의 `127.0.0.1`에만 바인딩됩니다. 업데이트된 iPhone 앱은 동일한 소유자 권한으로 스풀을 등록하고 현재 Vision 경고에 정상 확인을 기록할 수 있습니다. 공유기 포트포워딩과 Tailscale Funnel은 구성에 필요하지 않습니다. 연결 주소에 발급한 HTTPS 인증서의 기기 이름과 tailnet DNS 이름은 공개 인증서 로그에 기록될 수 있습니다. [Tailscale HTTPS 설정](https://tailscale.com/docs/how-to/set-up-https-certificates)

## 소유자 설정

이 프로젝트와 Mac용 앱이 있으면 Mac의 터미널에서 아래 첫 두 줄을 실행해 계정 정보를 자동으로 저장할 수 있습니다. 생성된 주소만 표시합니다. `serve status`에 `8443`을 쓰는 다른 서비스가 없으면 마지막 명령을 실행한 뒤 printowl 0.1.6을 다시 엽니다. 처음 HTTPS를 쓰는 경우 터미널에 표시되는 Tailscale 승인 링크를 열고 마지막 명령을 다시 실행합니다. [Mac에서 Tailscale 터미널 사용](https://tailscale.com/docs/reference/tailscale-cli?tab=macos)

```sh
tailcli() { TAILSCALE_BE_CLI=1 /Applications/Tailscale.app/Contents/MacOS/Tailscale "$@"; }
tailcli status --json | python3 packaging/prepare_tailnet.py
tailcli serve status
# 8443이 비어 있을 때 실행
tailcli serve --bg --https=8443 http://127.0.0.1:8770
```

아래 단계의 2~3번은 계정과 주소를 직접 입력하거나 소스에서 실행할 때 사용합니다.

1. Mac과 iPhone에서 Tailscale에 동일한 계정으로 로그인합니다. Mac에서 P1S에 직접 연결된 printowl의 출력 탭을 확인합니다.
2. Mac의 실제 Tailscale DNS 이름과 로그인 이름을 확인합니다. 아래 예시의 두 값을 내 계정 정보로 바꿔 `~/Library/Application Support/printowl/remote.json`에 저장합니다.

   ```json
   {
     "owner": "your-login@example.com",
     "hostname": "your-mac.your-tailnet.ts.net:8443",
     "port": 8770
   }
   ```

3. 터미널에서 설정 파일의 읽기 권한을 소유자로 제한하고 printowl 0.1.6을 다시 엽니다. 직접 소스에서 실행한다면 등록 이력을 쓰도록 기존 데이터베이스와 설정 파일을 지정합니다.

   ```sh
   chmod 600 "$HOME/Library/Application Support/printowl/remote.json"
   # 패키징된 앱은 재실행 시 설정 파일을 자동으로 읽습니다.
   # 소스로 실행할 때만 아래 명령을 사용합니다.
   python3 -B -m guardian serve \
     --db "$HOME/Library/Application Support/printowl/print_guardian.sqlite3" \
     --remote-config "$HOME/Library/Application Support/printowl/remote.json"
   ```

4. 개발 세션과 별도로, 소유자가 승인한 Mac 운영 세션에서 `tailscale serve status`로 기존 서비스를 확인합니다. `8443`이 비어 있으면 다음 명령으로 루프백 서비스에만 연결합니다. Tailnet에서 HTTPS 사용이 아직 활성화되지 않았으면 Tailscale 안내에 따라 소유자가 설정합니다. 표준 HTTPS 포트 `443`을 사용할 때는 설정의 DNS 이름에서 `:8443`을 빼고 명령의 포트도 `443`으로 맞춥니다. [Tailscale Serve 명령](https://tailscale.com/docs/reference/tailscale-cli/serve)

   ```sh
   tailscale serve --bg --https=8443 http://127.0.0.1:8770
   ```

5. iPhone에서 Wi-Fi를 끄고 Tailscale에 연결합니다. printowl 앱의 연결 주소 또는 Safari 주소창에 `https://`와 실제 설정의 DNS 이름 및 포트를 입력합니다. 정상 출력의 진행률과 갱신되는 카메라 프레임을 확인합니다. 브라우저와 앱에 보이는 알림은 현재 출력 작업을 열어 두는 동안 갱신됩니다.

이 매핑을 제거하려면 소유자 운영 세션에서 다음 명령을 실행합니다. [Tailscale Serve 제거](https://tailscale.com/docs/reference/tailscale-cli/serve#disable-tailscale-serve)

```sh
tailscale serve --bg --https=8443 off
```

개발 시뮬레이션에서 소유자 검증, 상태 및 프레임 요청, 스풀 등록 재시도와 정상 확인의 접근 경계를 검사합니다. 실제 iPhone에서의 새 기능 검증은 서버와 앱을 함께 업데이트한 뒤 수행합니다.

Mac 설치본 0.1.13에는 잠금 화면용 APNs 런타임이 포함됩니다. Python 소스에서 운영할 때는 선택 항목 `.[push]`가 필요합니다. 권한이 있는 네이티브 iPhone 앱에서 Tailscale 소유자 인증으로 한 대를 등록합니다. 등록 토큰과 발송 기록은 서버 DB 옆의 접근 제한 폴더에 보존합니다. 일반 알림 문구만 보내며 Apple의 수락 응답은 iPhone의 실제 표시나 사용자 확인으로 집계하지 않습니다. [잠금 화면 설정](../ios/README.md#잠금-화면-알림)
