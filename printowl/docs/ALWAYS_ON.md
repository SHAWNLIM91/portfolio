# printowl 상시 서버 설치와 사용법

[프로젝트 소개](../README.md) · [여러 대 연결](#multiple) · [그림 가이드 PDF](printowl-server-guide.pdf) · [iPhone 앱 설치](../ios/README.md) · [연결 문제 해결](#trouble)

**외출할 때도 P1S와 통신할 PC 한 대를 집에 켜 두세요.** GitHub에는 코드와 문서가 있습니다. 수집과 영상 판독은 집 PC가 실행합니다. 출력을 걸고 나갈 때 작업용 Mac을 가져가도 됩니다.

![P1S가 집 Windows PC에 상태와 영상을 보내고 Mac과 iPhone이 같은 비공개 주소로 접속하는 구성](../assets/portfolio/server-map.svg)

| 어디에 두나요 | 필요한 것 | 역할 |
| --- | --- | --- |
| 프린터 옆 네트워크 | P1S와 유선 또는 Wi-Fi로 통신 가능한 Windows x64 PC | 상태·카메라 수집, 기록 저장, 선택한 경우 영상 판독 |
| 외출하는 사람 | 같은 소유자 계정의 Tailscale에 연결한 iPhone 또는 Mac | 집 서버의 HTTPS 주소로 접속해 조회·기록 |
| 선택 사항 | 서버의 Ollama와 iPhone의 ntfy | 모델은 집에서 실행하고, 일반 경고 문구만 ntfy.sh로 전송 |

실기 구성은 인텔 맥북의 Boot Camp Windows였습니다. 일반 Windows x64 PC도 같은 방식으로 설치할 수 있습니다. 새로 구성할 때는 보안 업데이트를 받는 운영체제를 사용하세요. [Windows 지원 안내](https://www.microsoft.com/en-us/windows/end-of-support) · [Ubuntu 대안](UBUNTU.md) · [Mac 서버 대안](REMOTE_ACCESS.md)

## 1. 집 PC 준비

`P1S ↔ 집 공유기 ↔ Windows PC`

1. PC를 전원에 연결하고 전원 사용 중 **절전 모드**를 ‘안 함’으로 설정합니다. 화면은 꺼져도 됩니다. 노트북을 닫으면 잠드는지 확인하고 통풍이 잘되는 곳에 둡니다. Boot Camp는 Windows로 부팅해 둡니다.
2. 같은 집 네트워크에서 [Bambu Studio](https://bambulab.com/en/download/studio)로 P1S가 보이는지 확인합니다. LAN 통신을 허용하는 펌웨어·모드가 필요합니다. 게스트 Wi-Fi의 기기 격리와 프린터 주소 변경에 유의하세요. 공유기에서 P1S 주소를 예약하면 재연결에 유리합니다.
3. 프린터 사설 IPv4, 일련번호, LAN Access Code를 준비합니다. 설치할 때 이 PC에서만 입력합니다. 서버 역할은 한 대에만 맡기고 다른 printowl의 직접 카메라 수집은 종료합니다.
4. [Windows용 Tailscale](https://tailscale.com/docs/install/windows)을 설치해 본인 계정으로 로그인합니다. 태그 없는 개인 기기를 사용합니다. Mac과 iPhone에도 같은 계정으로 연결합니다. [HTTPS 설정](https://tailscale.com/docs/how-to/set-up-https-certificates)에서 인증서에 쓸 기기 이름과 네트워크 이름이 공개 인증서 로그에 남을 수 있음을 확인합니다.
5. 소스에서 설치 폴더를 만들려면 [Python 3.9 이상](https://www.python.org/downloads/windows/)과 [Git](https://git-scm.com/download/win)이 필요합니다. Windows PowerShell에서 아래 결과를 확인합니다.

```powershell
py -3 --version
git --version
Test-Path "$env:ProgramFiles\Bambu Studio\resources\cert\printer.cer"
& "$env:ProgramFiles\Tailscale\tailscale.exe" serve status
```

인증서 파일은 `True`, Tailscale의 `8443`은 미사용이어야 합니다. `False`면 Bambu Studio의 실제 설치 경로에서 공개 CA 묶음 `printer.cer`를 확인하고 아래에서 만든 설치 폴더에 복사합니다. 다른 서비스가 이미 `8443`을 쓰고 있으면 덮어쓰지 마세요.

## 2. Windows 첫 설치

`소스 → 설치 폴더 → PrintowlServer → 로컬 대시보드`

이미 `PrintowlServer` 작업이 있다면 [기존 서버 업데이트](#update)로 이동합니다. 처음 설치할 때 Windows PowerShell에서 다음을 실행하세요.

```powershell
git clone https://github.com/SHAWNLIM91/portfolio.git
Set-Location .\portfolio\printowl
py -3 packaging\windows\build_install.py
```

[빌드 도구](../packaging/windows/build_install.py)가 [Python 공식 Windows 내장용 ZIP](https://www.python.org/downloads/release/python-3149/)을 내려받고 SHA-256을 대조해 `dist\printowl-windows`를 만듭니다. 미리 받은 경우 마지막 명령에 `--runtime "받은 ZIP의 전체 경로"`를 붙입니다. 기존 폴더를 보호하므로 재빌드에는 새 `--output-dir`을 사용하세요.

1. 설치 폴더에서 `Install-Printowl.cmd`를 열고 관리자 권한 요청을 확인합니다. 소스의 `packaging\windows`에는 실행 환경이 들어 있지 않습니다.
2. P1S의 IP, 일련번호, LAN Access Code를 순서대로 넣습니다. 코드는 입력 중 보이지 않습니다. 설치기는 코드에 Windows DPAPI를 적용하고 접근 권한을 제한한 `%ProgramData%\printowl`에 저장합니다.
3. 설치기는 Windows 작업 스케줄러에 **PrintowlServer**를 부팅 시 실행하도록 등록합니다. Tailscale [Run unattended](https://tailscale.com/docs/how-to/run-unattended)와 [Serve](https://tailscale.com/docs/reference/tailscale-cli/serve)를 설정합니다. HTTPS 승인 안내가 뜨면 해당 네트워크 소유자가 확인합니다.
4. `Private printowl address`에 나온 **집 PC의 HTTPS 주소 전체**를 본인 기기에 보관합니다. 주소 예시는 `https://home-pc.example-tailnet.ts.net:8443`입니다. 예시 주소는 접속되지 않습니다.

| 경로 | 올바른 용도 |
| --- | --- |
| `http://127.0.0.1:8765/?view=print` | 집 PC에서만 여는 설정·출력 화면 |
| `127.0.0.1:8770` | Serve가 연결하는 로컬 원격용 서비스. 직접 열면 403이 정상일 수 있습니다. |
| `https://집PC.내네트워크.ts.net:8443` | 같은 Tailscale 소유자가 Mac과 iPhone에 저장할 주소 형식 |

공유기에서 프린터나 서버 포트를 인터넷에 열지 마세요. `8765`를 Serve에 연결하거나 Funnel을 켜지 않습니다.

## 3. 집 PC에서 먼저 확인

`부팅 → 작업 실행 → P1S 수신 → 원격 주소 확인`

[로컬 출력 화면](http://127.0.0.1:8765/?view=print)을 엽니다. 출력 중이면 Bambu Studio의 작업과 진행률을 비교합니다. 대기 중이면 진행률이 그대로여도 됩니다. 아래 명령으로 수집과 접속을 나눠 확인합니다.

```powershell
Get-ScheduledTask -TaskName PrintowlServer | Select-Object TaskName, State
Invoke-RestMethod 'http://127.0.0.1:8765/healthz'
Invoke-RestMethod 'http://127.0.0.1:8765/api/camera' |
    Select-Object state, fresh, received_at, unique_frames
& "$env:ProgramFiles\Tailscale\tailscale.exe" serve status
```

`Running`과 서버 응답이 보이면 카메라 명령을 몇 초 뒤 한 번 더 실행합니다. `fresh`가 참이고 `received_at`과 `unique_frames`가 갱신되는지 봅니다. Serve에는 `8443 → http://127.0.0.1:8770`이 표시돼야 합니다. 서버 실행과 프린터 수신은 따로 확인하세요.

<a id="multiple"></a>
## 선택 사항 · P1S 여러 대 연결

**한 대만 쓰는 경우**는 [Mac과 iPhone 연결](#clients)로 넘어가세요. 기존 서버를 사용한다면 [서버 업데이트](#update)를 먼저 마칩니다. 추가 등록은 0.3.0의 Windows 상시 서버 또는 로컬 모드의 Mac에서 할 수 있습니다. Ubuntu와 NAS의 설치 절차는 첫 프린터 한 대 기준입니다.

![각 앱에서 다른 기기를 보는 예시. 합성 데이터로 Mac 원격 화면은 2호기 68%, iPhone 시뮬레이터는 1호기 17%를 표시](../assets/portfolio/multiple-printers.png)

| 순서 | 어디에서 | 확인할 내용 |
| --- | --- | --- |
| 1 | 집 서버 → 설정 | Windows는 집 PC에서 [로컬 설정](http://127.0.0.1:8765/?view=settings)을 엽니다. Mac을 서버로 쓴다면 **로컬 대시보드 → 설정**을 엽니다. 첫 기기의 연결 상태를 확인합니다. |
| 2 | 설정 → 프린터 추가 | 첫 프린터는 **P1S 1**로 표시됩니다. 추가 기기마다 다른 이름을 붙입니다. 추가할 장비의 사설 IP, 일련번호, LAN Access Code를 입력하고 카메라 수신 여부를 선택합니다. **프린터 추가**를 누른 뒤 새 기기의 상태 수신 시각을 확인합니다. 다음 기기도 같은 순서로 추가합니다. |
| 3 | Mac 또는 iPhone | 원격 접속 주소는 한 개만 저장합니다. Mac의 화면 상단 또는 iPhone의 printowl 아래에서 프린터 이름을 누릅니다. 두 번째 기기부터 선택 메뉴가 표시됩니다. 목록에서 출력 상태와 경고를 확인하고 원하는 프린터를 선택하세요. |
| 4 | 각 기기의 출력 탭 | Bambu Studio와 기기별 작업명, 진행률과 장면을 대조합니다. 정비 기록과 스풀은 지금 선택한 프린터에 저장됩니다. 작성 중인 내용은 전환 전에 저장하세요. |

**알림과 이력**　카메라를 켠 기기마다 Vision을 별도로 실행합니다. 알림 수신 경로는 서버에서 공유합니다. 일반 경고가 오면 목록에서 경고가 표시된 프린터를 선택해 영상을 확인하세요. 한 기기의 정상 확인은 다른 기기의 경고를 해제하지 않습니다. 같은 서버에서 여러 장면을 분석하면 판독이 늦어질 수 있습니다. 설치 지역과 누적 사용시간도 프린터별로 설정합니다.

**연결 변경**　추가 기기를 선택한 뒤 서버의 **설정 → 프린터 등록**에서 같은 일련번호의 IP나 코드를 수정하고 저장합니다. 기기를 교체할 때는 **등록 해제** 후 새 기기를 추가합니다. 기존 프린터의 기록은 보관되며 같은 일련번호를 다시 등록하면 해당 기록이 열립니다. 첫 프린터는 기본 주소를 유지하므로 추가 기기가 있는 동안 그대로 두세요.

**비공개 데이터**　프린터 이름은 원격 목록에 표시됩니다. 이름에 IP나 코드를 넣지 마세요. 추가 코드 저장에는 Windows 서버의 DPAPI 또는 Mac 키체인을 사용합니다. 백업할 때 기존 DB 옆의 `.printers` 폴더도 함께 보관하세요. Windows에서는 `%ProgramData%\printowl\data\print_guardian.printers`에 있습니다. 다른 컴퓨터로 옮길 때는 LAN Access Code를 다시 입력해야 할 수 있습니다.

**시험 범위**　모의 P1S 두 대로 동시 수집과 기록 분리를 확인했습니다. 실제 장비 검증은 P1S 한 대에서 진행했습니다. 실제 동시 운용 가능 대수는 확인하지 않았습니다.

<a id="clients"></a>
## 4. Mac과 iPhone 연결

![동일한 서버의 출력을 보여 주는 원격 대시보드와 iPhone 시뮬레이터. 합성 시연 화면](../assets/portfolio/printowl-overview.png)

**Mac**　가장 빠른 확인 방법은 Tailscale을 연결한 Mac 브라우저에서 집 PC의 HTTPS 주소를 여는 것입니다. Apple Silicon Mac에서 앱을 직접 빌드하려면 Xcode 명령줄 도구와 [uv](https://docs.astral.sh/uv/getting-started/installation/)를 준비하고 Mac의 `portfolio/printowl` 폴더에서 실행합니다.

```sh
bash packaging/macos/build.sh
```

`dist`의 로컬 테스트용 DMG를 열어 printowl.app을 응용 프로그램으로 옮깁니다. **연결 → 원격 모니터 설정… → 집 PC 주소 입력 → 저장** 후 앱을 완전히 종료하고 다시 엽니다. 창 제목이 **printowl · 원격 모니터**이면 Mac을 꺼도 집 서버가 계속 수집합니다.

**iPhone**　[설치 안내](../ios/README.md)에 따라 Xcode에서 `Printowl` 스킴을 자신의 iPhone에 설치합니다. **설정 → Tailscale HTTPS 주소 → 주소 저장**을 누릅니다. Mac과 같은 집 PC 주소를 쓰세요. 화면만 볼 때는 Tailscale을 켜고 같은 주소를 Safari로 열어도 됩니다.

**외출 전 확인**　휴대폰 Wi-Fi만 끄고 Tailscale을 연결한 채 셀룰러에서 출력 탭을 엽니다. 상태 수신 시각과 카메라가 갱신되는지 확인합니다. 출력이 없는 시간에 집 PC를 계획대로 재부팅할 때는 Windows 로그인 전에 같은 검사를 반복합니다.

<a id="alerts"></a>
## 5. 로컬 Vision과 잠금 화면 알림 선택

`새 프레임 두 장 → 반복 의심 → ntfy → 사용자 확인`

**로컬 Vision**　집 PC에서 실행합니다. 상태와 카메라만 쓰면 이 단계는 생략해도 됩니다. [Ollama Windows x64 ZIP](https://github.com/ollama/ollama/releases/tag/v0.40.21)의 `ollama-windows-amd64.zip`을 받아 `%USERPROFILE%\Downloads\printowl-ollama-0.40.21-amd64.zip`이라는 이름으로 저장합니다. 설치 도구는 이 버전의 SHA-256을 검사합니다. 다른 Ollama가 `11434`를 사용 중이면 두 번째 인스턴스를 설치하지 마세요.

관리자 Windows PowerShell에서 `portfolio\printowl` 폴더로 이동한 뒤 아래를 실행합니다. 설치 중에는 모델 다운로드와 첫 판독에 시간이 걸립니다.

```powershell
.\packaging\windows\Install-Printowl-Vision.ps1
Get-ScheduledTask -TaskName PrintowlVision | Select-Object TaskName, State
```

`PrintowlVision`이 부팅 시 Ollama를 실행합니다. 서버에서 [qwen3.5:9b-q4_K_M](https://ollama.com/library/qwen3.5:9b-q4_K_M)을 판독에 사용합니다. 출력 중 새 상태 보고와 카메라 프레임이 들어와야 자동 판독합니다. 모델 소견이 없을 때는 감시가 되는지 점검하세요.

**ntfy**　참여를 선택하면 [ntfy.sh](https://docs.ntfy.sh/publish/)에 일반 경고 문구가 전달됩니다. 사진·작업명·주소는 보내지 않습니다. 공개 토픽의 이름을 아는 사람은 구독하거나 발송할 수 있습니다. 토픽을 채팅·스크린샷·저장소에 올리지 마세요.

1. 처음 설정할 때만 집 PC의 **관리자 PowerShell**에서 아래를 실행합니다. 난수 토픽을 기존 데이터 폴더에 저장합니다. 기존 설정은 유지합니다.
2. 다음 예정된 Windows 재시작 후 설정을 읽습니다. 출력 중에는 모니터링을 중단하지 마세요.
3. iPhone에서 Tailscale을 연결하고 집 PC HTTPS 주소 뒤에 `/setup/ntfy`를 붙여 엽니다. 표시된 한 줄을 [ntfy 앱](https://apps.apple.com/us/app/ntfy/id1625396347)에서 **+ → Topic**에 붙여넣고 기본 서버 `ntfy.sh`를 구독합니다. 알림과 잠금 화면 표시를 허용하세요.

```powershell
$path = Join-Path $env:ProgramData 'printowl\data\print_guardian.ntfy.json'
if (-not (Test-Path -LiteralPath $path)) {
    $topic = 'printowl-' + [guid]::NewGuid().ToString('N')
    $json = @{topic = $topic} | ConvertTo-Json -Compress
    [IO.File]::WriteAllText($path, $json, [Text.UTF8Encoding]::new($false))
}
```

**테스트 한 건**　printowl을 닫고 iPhone을 잠급니다. 같은 소유자 계정으로 Tailscale을 연결한 Mac 터미널에서 아래 명령을 실행합니다. 첫 줄의 예시를 실제 집 PC 주소로 바꾸고 끝에 `/`를 붙이지 마세요.

```sh
server='https://home-pc.example-tailnet.ts.net:8443'
curl -fsS -H "Origin: $server" -H 'Content-Type: application/json' \
  --data '{}' "$server/api/v1/ntfy/test"
```

`accepted`가 참이면 알림 서비스가 발송을 수락했습니다. 실제 표시는 iPhone 잠금 화면에서 확인합니다.

<a id="review"></a>
### 경고를 확인하고 오탐을 알려 주기

| 경고 확정 | 5 · 10 · 15 · 20 · 25분 | 30분 |
| --- | --- | --- |
| 같은 출력에서 연속 두 장에 이상이 보이면 첫 알림을 보냅니다. | 이상이 계속 확인될 때만 최대 다섯 번 더 보냅니다. | 서버가 발송 수락, 정상 확인, 같은 출력과 최신 근거를 다시 검사합니다. |

1. **출력**에서 경고 사진을 실시간 영상과 비교하세요. 발송 횟수는 알림 서비스가 수락한 횟수입니다. iPhone에서 열어 본 횟수는 세지 않습니다.
2. **오탐이면** 30분 전에 **정상으로 표시**를 누르고 확인하세요. 해당 경고의 알림과 일시정지 절차가 끝납니다. 새로 이상이 반복되면 별도 경고를 받습니다.
3. **이상이 맞다면** Bambu Studio 또는 Handy에서 직접 일시정지하고 상태를 확인하세요. **현재 P1S는 30분이 지나도 자동으로 멈추지 않습니다.** 장치가 작업 ID를 대조한 뒤에만 멈추는 기능을 확인하지 못했습니다. 30분 후의 요청과 실제 상태 확인은 모의 장비로 시험했습니다.

집 서버가 프린터별로 경고를 확정한 사진 한 장을 로컬 DB에 임시 보관합니다. 미확인 사진은 서버가 실행되고 기기가 등록된 동안 약 한 시간 후 정리합니다. 사진이 남아 있으면 정상 확인 시 지난 정상 예시를 이 사진으로 교체합니다. 예시를 지우려면 집 서버의 **로컬 화면 → 설정 → 정상 예시 삭제**를 누르세요. 백업에도 사진이 들어갈 수 있으니 비공개로 보관하세요.

다음 자동 판독 때 Ollama가 같은 프린터의 정상 예시 한 장과 새 사진을 함께 봅니다. 모델 가중치는 바뀌지 않습니다. 두 장 판독에 실패하면 현재 사진만 다시 판독합니다. 프린터별 사진은 알림 서비스와 공개 저장소에 보내지 않습니다.

## 6. 평소 사용 순서

| 시점 | 화면에서 할 일 |
| --- | --- |
| 출력 전 | 집 PC의 **설정 → 외기 지역**에서 지역명과 좌표를 등록합니다. 좌표는 Open-Meteo 조회에 쓰이며 외기 모델값은 실내·AMS 측정값과 구분합니다. |
| 카드 확인 | **출력 전 점검**에서 microSD 장착과 읽기·쓰기 근거를 따로 봅니다. 직접 확인한 결과만 집 PC에서 기록합니다. 앱이 시험 파일을 쓰거나 포맷하지 않습니다. |
| 출력 중 | Bambu Studio 또는 Handy에서 시작합니다. **출력**에서 최신 수신 시각·레이어·공급 슬롯·목표 온도와 **대시보드**의 감시 상태를 확인합니다. |
| 재료와 기록 | **필라멘트**에서 스풀을 등록합니다. **작업 기록**에서 월을 선택합니다. |
| 정비 | **정비 → 사용시간 입력/수정**에서 기준일과 누적시간을 넣습니다. 이후 관측된 출력 시간만 더합니다. 부품마다 교체일과 당시 사용시간을 남깁니다. 다른 기기에서는 정비 탭을 다시 엽니다. |

<a id="supplies"></a>
### 스풀 한 개로 출력할 때

**① 필라멘트 → ② 작업별 사용량 → ③ 완료 영수증**

1. **필라멘트 → 스풀 등록**에서 제품명, 제조사, 재질, 색상과 실제 남은 질량(g)을 저장하세요. **공급 위치와 보관 관리**에서 외부 스풀 또는 AMS의 유닛과 슬롯을 지정하세요. 한 위치에는 스풀 한 개만 연결합니다. 옮기려면 먼저 이전 스풀의 위치를 해제하세요.
2. **출력 전 점검**에서 한국 날짜 기준 개봉·건조 경과일, 보관 방법과 측정일을 확인하세요. 오늘 보관함에서 직접 읽은 습도를 입력하면 그날의 기준과 비교합니다. 과거 습도, 설치 지역의 외기, 실내나 AMS의 값으로 빈칸을 채우지 않습니다. 개봉 후 일수만으로 건조 여부를 확정하지 않습니다.
3. Bambu Studio나 Handy에서 출력을 시작하세요. **필라멘트 → 작업별 사용량**에서 공급 위치와 스풀을 확인합니다. 프린터가 보고한 위치를 우선하며, 위치에 스풀이 없고 위치 미지정 후보 중 재질과 6자리 RGB 색상이 정확히 일치하는 스풀이 한 개일 때만 자동으로 선택합니다. 애매하면 직접 선택하세요.
4. **사용량**에 슬라이서의 예상 g을 입력합니다. Mac에서는 해당 작업의 단일 플레이트·단일 소재로 슬라이스한 .gcode.3mf를 선택해 [슬라이서가 기록한 used_g](https://github.com/bambulab/BambuStudio/blob/master/src/libslic3r/Format/bbs_3mf.cpp#L225-L230)를 읽을 수 있습니다. 파일은 Mac에서만 열립니다. 작업과 수치를 확인한 뒤 저장하세요. 빈칸으로 저장하면 스풀만 연결되고 이전 예상량이 지워집니다.
5. **완료** 보고가 오면 한 번 차감하고 출처, 사용량과 남은 g을 기록합니다. 예를 들어 잔량 500 g에서 예상량 26.5 g을 차감하면 473.5 g입니다. 입력을 미뤘다면 완료 후 예상량 또는 저울로 확인한 사용량을 저장하는 즉시 차감합니다. 차감 후에는 **잔량 보정**에서 실제 남은 g으로 맞출 수 있습니다.

업데이트 후 서버가 관측한 최근 24개 작업이 입력 대상입니다. 사용량을 계산할 근거가 없는 경우, 같은 작업의 시작과 명시적 완료를 연속 확인하지 못한 경우, 공급 변경과 잔량 부족은 자동 차감을 보류합니다. 교체한 스풀을 각각 재서 보정하세요. 슬라이서의 예상량에는 실제 폐기량과 차이가 있을 수 있습니다.

### 보관·건조 기준

아래는 Bambu Lab 제품명과 재질을 모두 확인한 경우에 적용하는 안내입니다. 제품별 기술자료의 열풍식 건조기 조건과 [필라멘트 안내서](https://cdn1.bambulab.com/filament/filament-guide/wksdyyzd8n9/filament-guide-en.pdf)의 건조 필요 구분을 사용합니다. 장비를 작동시키는 기능은 없습니다.

| 제품별 제조사 자료 | 보관 | 열풍식 건조기 | 출력 전 건조 |
| --- | --- | --- | --- |
| [PLA Basic](https://store.bblcdn.eu/s8/default/073e722a4aa44f7cbfdc419d597475cc/Bambu_PLA_Basic_Technical_Data_Sheet.pdf) | 밀봉·건조제, 20% RH 미만 | 50 °C, 8시간 | 선택 |
| [PETG HF](https://store.bblcdn.com/s6/default/20423d7f839c4a66b9712508549c68b4/Bambu_PETG_HF_TDS.pdf) | 밀봉·건조제, 20% RH 미만 | 65 °C, 8시간 | 필수 |
| [ASA](https://store.bblcdn.com/ad7b08230c164e72856cffbe06bb7dc9.pdf) | 밀봉·건조제, 20% RH 미만 | 80 °C, 8시간 | 선택 |

다른 제품은 그 제품의 제조사 자료를 확인하세요. 실제 장비와 스풀의 허용 조건을 먼저 확인하세요. 건조 이력은 현재 수분 함량을 보증하지 않습니다.

### 정비 알림 설정

**정비 이력 등록 → 부품별 정비 알림 → 주기 저장** 순서입니다. 부품명과 작업 종류가 같은 가장 최근 기록에서 시작합니다. 누적 가동시간을 기준으로 할 때는 정비 당시 시간과 현재 누적시간을, 날짜 기준은 정비일을 입력하세요. 사용자가 직접 정한 주기이며 기본은 꺼짐입니다. 0을 저장하면 끕니다.

시기가 되면 대시보드와 정비 탭에서 확인할 수 있습니다. 집 서버에 ntfy 구독이 구성된 경우 각 주기에 일반 알림을 한 번 시도합니다. 부품 이름과 사용시간은 전송하지 않습니다. 실제 작업을 마치면 새 정비 이력을 등록하세요. 다음 주기 계산이 시작됩니다.

> **비전의 한계**　[공개 사진 26장 평가](VISION_EVALUATION.md)에서 엉킴 9장을 모두 놓쳤습니다. 알림이 없어도 카메라로 직접 확인하세요.

<a id="trouble"></a>
## 문제가 생기면

| 증상 | 먼저 확인할 것 |
| --- | --- |
| 외출하면 끊김 | 앱에 저장한 주소가 집 PC인지 확인합니다. PC 절전 여부, 덮개 동작, Windows 부팅 상태와 Tailscale 로그인 상태를 봅니다. |
| 집 PC에서도 안 열림 | `PrintowlServer` 상태, `/healthz`와 `%ProgramData%\printowl\data\server.log`를 확인합니다. 서비스가 떠 있어도 프린터 주소가 바뀌면 수집이 끊깁니다. |
| 로컬은 되고 외부는 403 또는 502 | 403이면 소유자 계정·호스트 이름을, 502이면 집 PC의 작업 상태와 Serve의 `8770` 연결을 확인합니다. [원격 접속 복구](REMOTE_ACCESS.md) |
| 프린터 선택이 안 보임 | 집 서버의 등록 수와 버전을 확인합니다. Mac 원격 화면을 새로 열고, iPhone은 0.2.0 이상에서 같은 주소를 사용하세요. |
| 카메라만 끊김 | 다른 printowl 수집기를 종료하고 새 프레임을 기다립니다. 인증서, 장비 이름, P1S의 LAN 연결 상태도 확인합니다. |
| 판독 실패 | `PrintowlVision`과 `%ProgramData%\printowl\data\ollama.log`의 모델 로드 및 처리 시간을 확인합니다. 카메라 수신만으로 판독 성공을 판단하지 마세요. |
| 알림 없음 | 원격 설정의 ntfy 구성 표시, 구독 토픽, iPhone 알림 권한과 집중 모드를 확인하고 위 테스트를 한 번 실행합니다. |

<a id="update"></a>
## 기존 서버 업데이트

출력하지 않을 때 작업을 중지한 상태에서 `%ProgramData%\printowl`을 비공개 위치에 백업하세요. 설정·키·DB와 관련 파일이 들어 있습니다. 설치된 서버의 동작 상태를 원래대로 돌린 다음, **업데이트할 버전의 소스**에서 다음 명령으로 갱신 ZIP을 만듭니다. 아래 예시는 0.3.0 기준입니다.

```powershell
py -3 -m pip wheel --no-deps . --wheel-dir dist
py -3 packaging\windows\build_upgrade.py dist\printowl-0.3.0-py3-none-any.whl dist
Get-FileHash dist\printowl-0.3.0-windows-update.zip -Algorithm SHA256
```

생성한 `.sha256`과 대조하고 집 PC에서 ZIP 전체를 풀어 `Update-Printowl.cmd`를 실행합니다. 기본 묶음은 ntfy 구성을 지원합니다. APNs 의존성이 필요한 서버는 [iPhone 서명 설정](../ios/README.md)과 `--include-push` 옵션 및 uv를 별도로 확인하세요. 재시작 후 집 PC의 `/healthz`, 원격 화면의 서버 버전과 기존 이력, 새 카메라 수신을 확인합니다.
