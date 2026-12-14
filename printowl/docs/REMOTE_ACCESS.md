# printowl 원격 연결

집에 둔 **수집 서버 한 대**와 외부 클라이언트를 같은 Tailscale 소유자 계정으로 연결합니다. 서버에서만 P1S에 직접 연결합니다. [Windows 설치](ALWAYS_ON.md) · [Mac과 iPhone 연결](ALWAYS_ON.md#clients) · [Ubuntu 설치](UBUNTU.md)

![집 서버와 외부 앱 연결도](../assets/portfolio/server-map.svg)

## 여러 대를 연결하는 경우

[프린터 추가](ALWAYS_ON.md#multiple)는 집 서버의 로컬 대시보드에서 수행합니다. Tailscale Serve 주소와 소유자는 그대로 둡니다. 원격 메뉴에서 프린터 이름을 선택하면 해당 기기의 카메라와 작업 이력이 열립니다.

- `GET /api/v1/printers`는 소유자에게 기기 구분값, 표시 이름, 작업 상태, 진행률과 경고 여부를 반환합니다.
- 첫 프린터는 종전 API를 사용합니다. 추가 기기는 목록의 ID를 사용해 `/p/<id>/api/v1/print`처럼 접근합니다. 프레임, 조회, 정비 수정과 정상 확인에도 같은 경로 규칙이 적용됩니다.
- 등록이 해제된 ID는 404를 반환합니다. 다른 프린터로 자동 저장되지 않습니다.

## Windows에서 원격 연결 복구

로컬 대시보드와 서버 작업이 정상인데 원격 주소가 열리지 않으면 집 PC의 PowerShell에서 확인합니다.

```powershell
$tailscale = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
& $tailscale serve status
Get-NetTCPConnection -State Listen -LocalPort 8770
```

- 정상 경로는 **집 PC의 HTTPS 8443 → 127.0.0.1의 8770**입니다. 이 경로가 있으면 같은 계정의 다른 기기에서 집 PC HTTPS 주소 뒤에 `/api/v1/version`을 붙여 서버 버전을 확인합니다.
- Tailscale에서 [Run unattended](https://tailscale.com/docs/how-to/run-unattended)를 확인합니다. 로그인 전에 접속하려면 PC가 깨어 있고 이 옵션도 켜져 있어야 합니다.
- 경로가 없고 8443이 비어 있으며 8770이 printowl을 가리킬 때만 아래 명령으로 복구합니다. [Serve](https://tailscale.com/docs/reference/tailscale-cli/serve)를 처음 쓸 때는 HTTPS 승인 링크가 표시될 수 있습니다.

```powershell
& $tailscale serve --bg --https=8443 http://127.0.0.1:8770
```

## 집에 두는 Mac을 서버로 쓰는 경우

**Windows에 이미 설치했다면 건너뜁니다.** Mac에서 사용자가 로그인해 있고, Mac이 깨어 있고, printowl과 Tailscale이 실행 중이어야 합니다. [HTTPS 인증서](https://tailscale.com/docs/how-to/set-up-https-certificates)에 쓰인 기기 이름과 tailnet 이름은 공개 인증서 로그에 남을 수 있습니다.

1. Mac 앱의 **연결 → 로컬 대시보드 사용**을 선택하고 앱을 다시 엽니다. **설정 → 프린터 등록**에서 IP, 일련번호, LAN Access Code를 입력합니다. 키체인 사용을 승인하고 상태와 카메라를 확인합니다.
2. Tailscale에 로그인한 후 Mac 터미널에서 `portfolio/printowl` 폴더로 이동합니다. 아래 명령은 소유자와 호스트를 `~/Library/Application Support/printowl/remote.json`에 저장합니다. 주소만 본인 기기에 보관합니다.

```sh
printowl_tailscale() { TAILSCALE_BE_CLI=1 /Applications/Tailscale.app/Contents/MacOS/Tailscale "$@"; }
printowl_tailscale status --json | python3 packaging/prepare_tailnet.py
printowl_tailscale serve status
```

3. printowl을 완전히 종료하고 다시 엽니다. Mac의 Serve 포트 8443을 다른 서비스가 사용하지 않을 때만 같은 터미널에서 아래 명령을 실행합니다. 앱의 로컬 관리 포트 8765는 외부로 연결하지 마세요.

```sh
printowl_tailscale serve --bg --https=8443 http://127.0.0.1:8770
```

4. [iPhone](../ios/README.md)에서 같은 소유자 계정으로 Tailscale을 연결한 후 Mac의 HTTPS 주소를 입력합니다. Wi-Fi를 끈 상태에서 진행률과 카메라 갱신을 확인합니다.

## 어떤 데이터가 어디로 가나요

| 목적 | 전송·보관 내용 |
| --- | --- |
| 원격 화면 | 집 PC가 카메라와 화면에 필요한 상태·이력을 인증된 클라이언트로 보냅니다. 관리용 8765와 원격용 8770은 루프백에서만 수신합니다. 신뢰할 수 있는 개인 PC에서 운영하세요. |
| Vision | 활성화하면 로컬 Ollama가 프레임을 처리합니다. 프린터별로 미확인 경고 사진 한 장과 직접 정상으로 표시한 예시 한 장을 로컬 DB에 보관합니다. 해당 경고 사진은 소유자 화면에서만 확인합니다. [보관과 삭제](ALWAYS_ON.md#review) |
| 외기 | 지역 등록 후 Open-Meteo에 좌표를 보내 외기 모델값을 가져옵니다. |
| 알림 | [ntfy](ALWAYS_ON.md#alerts)를 선택하면 ntfy.sh에 토픽과 고정 문구를 보냅니다. 토픽을 아는 사람은 구독·발송할 수 있습니다. 별도 구성한 [APNs](../ios/README.md#잠금-화면-알림)는 기기 토큰과 알림·수신 확인에 필요한 정보를 사용합니다. |

Mac이나 Ubuntu의 ntfy 설정 파일은 서버 DB 옆에서 `.sqlite3`을 `.ntfy.json`으로 바꾼 이름을 씁니다. JSON의 `topic`에 `printowl-`과 임의로 생성한 소문자 16진수 32자리를 이어 붙입니다. 서버 계정 전용 파일로 만들고 접근 모드를 `600`으로 제한하세요. 서버를 다시 열고 [구독과 테스트](ALWAYS_ON.md#alerts)를 진행합니다.

공유기 포트포워딩과 Tailscale Funnel은 사용하지 않습니다. 비공개 서버 주소, 토픽, 인증 파일, 작업 DB, 원본 프레임과 운영 로그는 공개 저장소에 넣지 마세요.
