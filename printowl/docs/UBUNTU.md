# Ubuntu에서 printowl 서버 실행

집에 있는 Ubuntu PC가 P1S의 상태 포트 `8883`과 카메라 포트 `6000`에 연결할 수 있어야 합니다. Ubuntu PC의 터미널에서 `python3 --version`으로 Python 3.9 이상인지 확인하세요. 설치와 설정은 printowl을 계속 실행할 Ubuntu 사용자로 진행합니다.

## 배포 파일 설치

`printowl-0.1.11-server.tar.gz`를 Ubuntu로 옮깁니다. 묶음에 Python wheel, `packaging/linux/printowl.service`, 이 안내가 들어 있습니다. 릴리스에 체크섬이 있으면 압축을 풀기 전에 대조합니다. 압축을 푼 후 wheel과 `packaging` 폴더가 함께 보이는 최상위 폴더에서 이후 명령을 실행합니다. 별도로 받은 공개 소스와 같은 버전의 wheel을 써도 됩니다.

```bash
install -d -m 700 "$HOME/.local/share/printowl" "$HOME/.config/printowl"
python3 -m venv "$HOME/.local/share/printowl/venv"
"$HOME/.local/share/printowl/venv/bin/python" -m pip install --no-index --no-deps \
  ./printowl-0.1.11-py3-none-any.whl
"$HOME/.local/share/printowl/venv/bin/printowl" --version
```

`venv`가 없어 가상 환경을 만들 수 없으면 Ubuntu 관리자가 `sudo apt install python3-venv`로 설치한 뒤 가상 환경 만들기부터 다시 실행합니다.

## 프린터와 원격 접속 설정

1. `~/.config/printowl/printer.env`에 아래 두 줄을 저장합니다. 각 값을 직접 접속할 P1S의 사설 IP와 일련번호로 바꿉니다.

   ```dotenv
   PRINTOWL_P1S_HOST=192.0.2.10
   PRINTOWL_P1S_SERIAL=YOUR_P1S_SERIAL
   ```

2. 신뢰할 수 있는 Bambu Studio 설치본의 공개 인증서 `printer.cer`를 `~/.config/printowl/printer.cer`로 복사합니다. 이 파일은 P1S와 통신할 때 TLS 인증서를 확인하는 데 사용합니다.
3. Ubuntu 터미널에서 다음 명령을 실행하고 안내가 나오면 해당 P1S의 LAN Access Code를 입력합니다. 코드가 터미널에 표시되지 않으며, 서비스는 같은 사용자만 읽을 수 있는 파일에서 코드를 읽습니다.

   ```bash
   (
     umask 077
     read -r -s -p 'P1S LAN Access Code: ' printowl_code
     printf '\n'
     if [ -n "$printowl_code" ]; then
       printf '%s\n' "$printowl_code" > "$HOME/.config/printowl/access-code"
     fi
   )
   ```

4. PC와 iPhone의 Tailscale을 같은 계정에 연결하고, Ubuntu 기기의 Tailscale DNS 이름을 확인합니다. `~/.config/printowl/remote.json`에 아래 형식을 저장합니다. `owner`에는 Tailscale 로그인 이름을, `hostname`에는 Ubuntu 기기의 전체 DNS 이름과 `:8443`을 입력합니다. `port`는 printowl의 루프백 포트입니다. [Ubuntu용 Tailscale](https://tailscale.com/docs/install/linux)

   ```json
   {
     "owner": "owner@example.com",
     "hostname": "lenovo.example-tailnet.ts.net:8443",
     "port": 8770
   }
   ```

   ```bash
   chmod 600 "$HOME/.config/printowl/"{printer.env,printer.cer,access-code,remote.json}
   ```

설정 파일과 작업 이력은 사용자 폴더에 보관합니다. 공개 소스나 릴리스에 포함하는 것은 wheel, 서비스 템플릿과 이 문서입니다.

## 서비스 실행과 P1S 확인

Ubuntu의 `8765`, `8770` 포트에 이미 실행 중인 서비스가 있는지 확인합니다. 두 포트를 이 구성에 사용할 수 있으면 압축을 푼 최상위 폴더에서 사용자 서비스를 설치합니다. [systemd 서비스 매뉴얼](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html)

```bash
ss -ltn '( sport = :8765 or sport = :8770 )'
mkdir -p "$HOME/.config/systemd/user"
install -m 644 packaging/linux/printowl.service "$HOME/.config/systemd/user/printowl.service"
systemctl --user daemon-reload
systemctl --user enable --now printowl.service
systemctl --user status printowl.service
```

Ubuntu에서 [출력 화면](http://127.0.0.1:8765/?view=print&scenario=lan)을 엽니다. 정상 출력 중인 작업의 진행률 또는 레이어가 갱신되고 서로 다른 카메라 프레임 두 장 이상이 들어오는지 확인합니다. 브라우저가 없으면 Ubuntu 터미널에서 아래 명령을 몇 초 간격으로 반복해 새 상태 수신 시각과 프레임 수가 갱신되는지 확인합니다.

```bash
curl -fsS http://127.0.0.1:8765/api/live-link |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["last_report"].get("received_at"))'
curl -fsS http://127.0.0.1:8765/api/camera |
  python3 -c 'import json, sys; camera = json.load(sys.stdin); print(camera.get("fresh"), camera.get("unique_frames"))'
```

서비스 문제는 `journalctl --user -u printowl.service -n 50`으로 확인합니다. SQLite 이력은 `~/.local/share/printowl/print_guardian.sqlite3`에 저장됩니다.

## 외부 접속과 재부팅 후 실행

Ubuntu에서 `tailscale serve status`로 기존 HTTPS 매핑을 확인합니다. `8443`이 이 서비스에 사용할 수 있는 상태라면 아래처럼 같은 PC의 루프백 `8770`에 연결합니다. HTTPS 승인이 필요하다는 안내가 나오면 tailnet 관리자가 승인한 뒤 다시 실행합니다. `8765`는 Ubuntu 로컬 화면용입니다. [Tailscale Serve 명령](https://tailscale.com/docs/reference/tailscale-cli/serve)

```bash
tailscale serve --bg --https=8443 http://127.0.0.1:8770
```

iPhone에서 Tailscale을 켜고 Wi-Fi를 끕니다. printowl 앱의 연결 주소 또는 Safari에 `https://`와 Ubuntu의 전체 Tailscale DNS 이름 및 `:8443`을 입력합니다. 같은 작업의 최신 진행률과 카메라 프레임을 확인합니다. 이전 Mac의 주소를 사용하던 앱은 Ubuntu 주소로 바꿉니다.

사용자가 로그인하기 전부터 서비스를 시작하려면 기기 소유자가 그 Ubuntu 계정에 `loginctl enable-linger "$USER"`를 승인합니다. `loginctl show-user "$USER" -p Linger`에서 `Linger=yes`를 확인한 뒤, 예정된 재부팅 후 사용자 서비스와 iPhone의 새 데이터 수신을 다시 확인합니다. [systemd 로그인 관리자 매뉴얼](https://www.freedesktop.org/software/systemd/man/latest/loginctl.html)

## 자동 비전 감시 선택 사항

진행률과 카메라 수신을 확인한 뒤 Ubuntu의 로컬 Ollama에서 `qwen3.5:9b-q4_K_M`을 설치해 자동 비전 감시를 시험할 수 있습니다. printowl은 같은 PC의 `127.0.0.1:11434`로 판독을 요청합니다. 정상 출력의 새 프레임을 판독하는지 먼저 확인합니다. [Linux용 Ollama](https://docs.ollama.com/linux)

## 기존 외기 지역 등록

Ubuntu의 로컬 대시보드에서 **설정 → 외기 지역**에 이전 설정의 지역 이름과 위·경도를 입력합니다. **출력 전 점검**을 열어 기온, 습도, 강수량과 조회 시각을 확인합니다. 같은 호스트의 Tailscale HTTPS 화면에도 이 외기 카드가 표시됩니다.
