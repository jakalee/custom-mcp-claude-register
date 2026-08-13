# 커스텀 MCP 클로드 등록하기

Claude custom connector에 개인 MCP 서버를 등록하는 예제입니다. 이 저장소는 Windows PC에서 실행 중인 로컬 Hermes Agent(재규어)와 Mustang API를 Claude에서 MCP 도구로 호출하기 위한 `FastMCP` 기반 Streamable HTTP 브리지를 포함합니다.

## 구성

```text
Claude Web / iPhone App
  → public HTTPS MCP URL
  → Tailscale Funnel or HTTPS reverse proxy
  → FastMCP streamable-http bridge
  → local Hermes CLI/API and Mustang API
```

제공 도구:

- `jaguar_status`: 브리지, Hermes API, Mustang API 상태 확인
- `ask_jaguar`: 로컬 Hermes Agent에게 작업 요청
- `ask_mustang`: 로컬 Mustang API `/ask`로 위임

## 왜 HTTPS 공인 URL이 필요한가

Claude custom connector는 등록 시 Anthropic 서버에서 MCP 서버에 직접 접근합니다. 따라서 다음 조건을 만족해야 합니다.

- `https://` URL이어야 합니다. `http://`는 등록 화면에서 거부될 수 있습니다.
- 사설 IP, LAN IP, Tailscale 100.x IP는 Anthropic 서버에서 접근할 수 없습니다.
- Tailscale을 쓴다면 `tailscale funnel`로 공인 HTTPS URL을 만들어야 합니다.

좋은 예:

```text
https://my-machine.my-tailnet.ts.net/mcp
https://mcp.example.com/mcp
```

나쁜 예:

```text
http://100.x.y.z:8898/mcp
http://192.168.0.10:8898/mcp
http://localhost:8898/mcp
```

## 빠른 시작

```bash
git clone <this-repo>
cd custom-mcp-claude-register/jaguar-mcp-bridge
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
copy .env.example .env
```

`.env`를 열어서 값을 수정합니다.

```env
JAGUAR_MCP_TOKEN=<random-secret-token>
JAGUAR_MCP_HOST=0.0.0.0
JAGUAR_MCP_PORT=8898
JAGUAR_MCP_PUBLIC_BASE_URL=https://your-machine.your-tailnet.ts.net
HERMES_API_URL=http://127.0.0.1:8643
MUSTANG_API_URL=http://127.0.0.1:8887
JAGUAR_MCP_ALLOWED_HOSTS=127.0.0.1:8898,localhost:8898,your-machine.your-tailnet.ts.net,your-machine.your-tailnet.ts.net:443
```

토큰 생성 예:

```bash
python - <<'PY'
import secrets
print(secrets.token_urlsafe(48))
PY
```

주의: 토큰을 URL query string에 넣지 마세요. 예: `?token=...` 금지. 로그에 남습니다.

## 서버 실행

```bash
python server.py
```

정상 실행 예:

```text
Jaguar MCP bridge starting on 0.0.0.0:8898
MCP URL: https://your-machine.your-tailnet.ts.net/mcp
Uvicorn running on http://0.0.0.0:8898
```

Health 확인:

```bash
curl http://127.0.0.1:8898/health
```

## Tailscale Funnel 설정

로컬 8898 포트를 공인 HTTPS로 노출합니다.

```bash
tailscale funnel --bg --yes 8898
tailscale funnel status --json
```

기대 형태:

```json
{
  "Web": {
    "your-machine.your-tailnet.ts.net:443": {
      "Handlers": {
        "/": {
          "Proxy": "http://127.0.0.1:8898"
        }
      }
    }
  }
}
```

이 경우 Claude 등록 URL은:

```text
https://your-machine.your-tailnet.ts.net/mcp
```

## MCP Inspector로 검증

등록 전에 반드시 MCP Inspector로 확인합니다.

### OAuth/DCR 경로 확인

```bash
npx -y @modelcontextprotocol/inspector --cli \
  --transport http \
  --server-url https://your-machine.your-tailnet.ts.net/mcp \
  --method tools/list \
  --format json
```

Claude 개인 계정 UI가 OAuth만 지원하는 경우를 위해 이 브리지는 OAuth discovery, dynamic client registration, PKCE authorization_code flow를 지원합니다.

### Static Bearer header 경로 확인

관리자/베타 UI에서 static header를 지원하는 경우, 수동 bearer로도 검증할 수 있습니다.

```bash
TOKEN=$(python - <<'PY'
from pathlib import Path
for line in Path('.env').read_text(encoding='utf-8').splitlines():
    if line.startswith('JAGUAR_MCP_TOKEN='):
        print(line.split('=',1)[1])
PY
)

npx -y @modelcontextprotocol/inspector --cli \
  --transport http \
  --server-url https://your-machine.your-tailnet.ts.net/mcp \
  --header "Authorization: Bearer $TOKEN" \
  --method tools/list \
  --format json
```

## Claude custom connector 등록

Claude 웹에서:

```text
Settings → Connectors → Add custom connector
```

추천 이름:

```text
Jaguar
```

Server URL:

```text
https://your-machine.your-tailnet.ts.net/mcp
```

### static header UI가 있는 경우

인증 방식에서 `Custom header`, `API key`, `Bearer token` 류를 선택합니다.

```text
Header name: Authorization
Header value: Bearer <JAGUAR_MCP_TOKEN>
```

### OAuth UI만 있는 경우

이 브리지는 OAuth/DCR을 지원하므로 Claude가 다음 엔드포인트를 자동으로 사용합니다.

- `/.well-known/oauth-protected-resource/mcp`
- `/register`
- `/authorize`
- `/token`

브리지는 개인용이므로 `/authorize`를 자동 승인합니다. 실제 운영/다중 사용자 환경에서는 별도 로그인/동의 화면을 구현하세요.

## 흔한 오류

### Not found / 404

로그에 아래가 보이면 Claude가 OAuth로 등록을 시도 중인 것입니다.

```text
GET /authorize?... 404 Not Found
POST /register 404 Not Found
```

해결:

- static header UI를 쓰고 있는지 확인하거나
- OAuth/DCR 지원 버전의 `server.py`를 사용하세요.

### 401 Unauthorized

- `Authorization` 헤더가 빠졌습니다.
- `Bearer ` prefix가 빠졌습니다.
- 토큰이 `.env`와 다릅니다.

### 421 Misdirected Request / Invalid Host header

MCP SDK의 DNS rebinding protection입니다. `.env`의 `JAGUAR_MCP_ALLOWED_HOSTS`에 실제 Host header 값을 추가하세요.

예:

```env
JAGUAR_MCP_ALLOWED_HOSTS=127.0.0.1:8898,localhost:8898,my-machine.my-tailnet.ts.net,my-machine.my-tailnet.ts.net:443
```

### http URL 등록 실패

Claude는 public HTTPS URL을 요구합니다. Tailscale IP나 LAN IP가 아니라 Funnel/리버스 프록시 HTTPS URL을 쓰세요.

## Windows 자동 시작

예시 `start_jaguar_mcp.cmd`를 자신의 경로에 맞게 수정한 뒤 Task Scheduler에 등록합니다.

```bash
schtasks.exe /Create \
  /TN "Jaguar MCP Bridge" \
  /TR "D:\Hermes\jaguar_mcp_bridge\start_jaguar_mcp.cmd" \
  /SC ONLOGON \
  /DELAY 0000:15 \
  /RL LIMITED \
  /F
```

검증:

```bash
schtasks.exe /Query /TN "Jaguar MCP Bridge" /FO LIST /V
curl https://your-machine.your-tailnet.ts.net/health
```

## 보안 주의

- `.env`는 절대 커밋하지 마세요.
- 토큰이 채팅/로그/GitHub에 노출되면 즉시 교체하세요.
- 공인 Funnel을 열면 전 세계에서 URL에 접근할 수 있습니다. 인증 또는 OAuth 보호 없이 열지 마세요.
- 개인용 자동 승인 OAuth는 개인 서버 전용 패턴입니다. 팀/공개 서비스에는 부적합합니다.
