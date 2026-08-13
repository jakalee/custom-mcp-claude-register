from __future__ import annotations

import secrets
from pathlib import Path

ENV = Path(__file__).resolve().parents[1] / "jaguar-mcp-bridge" / ".env"

if not ENV.exists():
    raise SystemExit(f"missing {ENV}; copy .env.example first")

new = secrets.token_urlsafe(48)
lines = []
found = False
for line in ENV.read_text(encoding="utf-8").splitlines():
    if line.startswith("JAGUAR_MCP_TOKEN="):
        lines.append("JAGUAR_MCP_TOKEN=" + new)
        found = True
    else:
        lines.append(line)
if not found:
    lines.insert(0, "JAGUAR_MCP_TOKEN=" + new)
ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"Rotated JAGUAR_MCP_TOKEN in {ENV}; new length={len(new)}")
