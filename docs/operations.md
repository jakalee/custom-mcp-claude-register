# 재규어 MCP 브리지 운영 메모

이 문서는 실제 사용자 PC에서 Claude custom connector용 Jaguar MCP bridge를 운영할 때의 체크리스트입니다.

## 파일 구조

```text
D:\Hermes\jaguar_mcp_bridge\
  server.py
  .env                 # secret, commit 금지
  start_jaguar_mcp.cmd
  logs\autostart.log
```

## 필수 실행 상태

1. 로컬 MCP 서버

```bash
netstat -ano | grep ':8898[[:space:]]'
curl http://127.0.0.1:8898/health
```

2. Tailscale Funnel

```bash
tailscale funnel status --json
```

기대:

```text
https://<machine>.<tailnet>.ts.net/
|-- proxy http://127.0.0.1:8898
```

3. 외부 HTTPS health

```bash
curl https://<machine>.<tailnet>.ts.net/health
```

## Claude 등록값

```text
Name: Jaguar
Server URL: https://<machine>.<tailnet>.ts.net/mcp
```

Static header UI가 있으면:

```text
Header name: Authorization
Header value: Bearer <JAGUAR_MCP_TOKEN>
```

OAuth UI만 있으면 별도 header를 넣지 않고 OAuth flow를 진행합니다. 이 저장소의 서버는 `/register`, `/authorize`, `/token`을 제공합니다.

## 토큰 교체

```bash
cd /d/Hermes/jaguar_mcp_bridge
python - <<'PY'
from pathlib import Path
import secrets
p=Path('.env')
new=secrets.token_urlsafe(48)
lines=[]
for line in p.read_text(encoding='utf-8').splitlines():
    if line.startswith('JAGUAR_MCP_TOKEN='):
        lines.append('JAGUAR_MCP_TOKEN='+new)
    else:
        lines.append(line)
p.write_text('\n'.join(lines)+'\n', encoding='utf-8')
print('rotated token; length', len(new))
PY
```

서버 재시작 후 새 토큰으로 Inspector 검증합니다.
