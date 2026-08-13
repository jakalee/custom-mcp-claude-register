from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
load_dotenv(ENV_PATH)

HOST = os.getenv("JAGUAR_MCP_HOST", "0.0.0.0")
PORT = int(os.getenv("JAGUAR_MCP_PORT", "8898"))
TOKEN = os.getenv("JAGUAR_MCP_TOKEN", "").strip()
TIMEOUT = int(os.getenv("JAGUAR_MCP_TIMEOUT", "600"))
HERMES_API_URL = os.getenv("HERMES_API_URL", "http://127.0.0.1:8643").rstrip("/")
MUSTANG_API_URL = os.getenv("MUSTANG_API_URL", "http://127.0.0.1:8887").rstrip("/")
PUBLIC_BASE_URL = os.getenv("JAGUAR_MCP_PUBLIC_BASE_URL", f"http://127.0.0.1:{PORT}").rstrip("/")

if not TOKEN:
    raise RuntimeError(
        f"JAGUAR_MCP_TOKEN is required. Put it in {ENV_PATH}; never pass it in the URL query string."
    )


def _split_csv(value: str) -> list[str]:
    return [x.strip() for x in value.split(",") if x.strip()]


def _local_ips() -> list[str]:
    ips = {"127.0.0.1", "localhost"}
    try:
        hostname = socket.gethostname()
        ips.add(hostname)
        for info in socket.getaddrinfo(hostname, None):
            addr = info[4][0]
            if ":" not in addr:
                ips.add(addr)
    except Exception:
        pass
    return sorted(ips)


_base_allowed_hosts = []
for h in _local_ips():
    _base_allowed_hosts.extend([h, f"{h}:{PORT}"])
_base_allowed_hosts.extend(_split_csv(os.getenv("JAGUAR_MCP_ALLOWED_HOSTS", "")))
ALLOWED_HOSTS = sorted(set(_base_allowed_hosts))

_allowed_origins = [f"http://{h}:*" for h in _local_ips() if h != "localhost"] + [
    "http://localhost:*",
    "http://127.0.0.1:*",
    "https://claude.ai",
    "https://*.claude.ai",
]
_allowed_origins.extend(_split_csv(os.getenv("JAGUAR_MCP_ALLOWED_ORIGINS", "")))
ALLOWED_ORIGINS = sorted(set(_allowed_origins))


class JaguarOAuthProvider:
    """Minimal single-user OAuth authorization server for Claude custom connectors.

    Some Claude custom-connector UIs expose OAuth/DCR only, while some beta/admin
    UIs can send static headers. This provider supports Claude's OAuth discovery,
    dynamic client registration, PKCE authorization_code flow, and token exchange.

    It also accepts JAGUAR_MCP_TOKEN as a manual bearer token for curl/MCP
    Inspector tests. Do not publish your real .env token.
    """

    def __init__(self, static_token: str) -> None:
        self._clients: dict[str, OAuthClientInformationFull] = {}
        self._auth_codes: dict[str, AuthorizationCode] = {}
        self._access_tokens: dict[str, AccessToken] = {}
        if static_token:
            self._access_tokens[static_token] = AccessToken(
                token=static_token,
                client_id="manual",
                scopes=["jaguar"],
                expires_at=None,
                resource=f"{PUBLIC_BASE_URL}/mcp",
            )

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return self._clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        self._clients[client_info.client_id] = client_info

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        code = secrets.token_urlsafe(32)
        self._auth_codes[code] = AuthorizationCode(
            code=code,
            scopes=params.scopes or ["jaguar"],
            expires_at=time.time() + 300,
            client_id=client.client_id,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
        )
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        code = self._auth_codes.get(authorization_code)
        if code is None or code.client_id != client.client_id:
            return None
        return code

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        self._auth_codes.pop(authorization_code.code, None)
        access_token = secrets.token_urlsafe(32)
        self._access_tokens[access_token] = AccessToken(
            token=access_token,
            client_id=client.client_id,
            scopes=authorization_code.scopes,
            expires_at=None,
            resource=authorization_code.resource,
        )
        return OAuthToken(access_token=access_token, token_type="Bearer", scope=" ".join(authorization_code.scopes))

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        return None

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        raise TokenError(error="invalid_grant", error_description="Refresh tokens are not issued by this server.")

    async def load_access_token(self, token: str) -> AccessToken | None:
        access_token = self._access_tokens.get(token)
        if access_token is None:
            return None
        if access_token.expires_at is not None and access_token.expires_at < time.time():
            self._access_tokens.pop(token, None)
            return None
        return access_token

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        self._access_tokens.pop(token.token, None)


mcp = FastMCP(
    "Jaguar Hermes Agent",
    instructions=(
        "Personal MCP bridge to a local Hermes Agent instance. "
        "Use ask_jaguar for general agent work and ask_mustang for code-heavy delegation."
    ),
    host=HOST,
    port=PORT,
    streamable_http_path="/mcp",
    json_response=False,
    stateless_http=False,
    auth_server_provider=JaguarOAuthProvider(TOKEN),
    auth=AuthSettings(
        issuer_url=PUBLIC_BASE_URL,
        resource_server_url=f"{PUBLIC_BASE_URL}/mcp",
        required_scopes=["jaguar"],
        client_registration_options=ClientRegistrationOptions(
            enabled=True,
            valid_scopes=["jaguar"],
            default_scopes=["jaguar"],
        ),
        revocation_options=RevocationOptions(enabled=True),
    ),
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=ALLOWED_HOSTS,
        allowed_origins=ALLOWED_ORIGINS,
    ),
)


def _redact(text: str) -> str:
    if not text:
        return ""
    text = text.replace(TOKEN, "[REDACTED_TOKEN]")
    return text[-8000:]


def _run_command(cmd: list[str], timeout: int = TIMEOUT, cwd: str | None = None) -> str:
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
    except subprocess.TimeoutExpired as e:
        partial = _redact(((e.stdout or "") + "\n" + (e.stderr or "")).strip())
        return (
            f"Request failed: command timed out after {timeout} seconds.\n"
            f"Split the request or use narrower tools.\nPartial output:\n{partial}"
        )
    except FileNotFoundError:
        return f"Request failed: command not found: {cmd[0]}. Check PATH/install."
    except Exception as e:
        return f"Request failed: {type(e).__name__}: {e}"

    out = _redact((proc.stdout or "").strip())
    err = _redact((proc.stderr or "").strip())
    if proc.returncode != 0:
        return (
            f"Request failed: command exited with returncode={proc.returncode}.\n"
            f"stdout:\n{out or '(none)'}\n\nstderr:\n{err or '(none)'}"
        )
    if out:
        return out
    if err:
        return err
    return "Request failed: the local agent returned an empty response. Check Hermes/API status."


@mcp.custom_route("/health", methods=["GET"])
async def health(_: Request) -> JSONResponse:
    return JSONResponse(
        {
            "status": "ok",
            "name": "Jaguar Hermes Agent MCP Bridge",
            "transport": "streamable-http",
            "mcp_path": "/mcp",
            "auth": "oauth_dcr_or_static_bearer_header",
            "host": HOST,
            "port": PORT,
            "allowed_hosts": ALLOWED_HOSTS,
            "tools": ["jaguar_status", "ask_jaguar", "ask_mustang"],
        }
    )


@mcp.custom_route("/", methods=["GET"])
async def root(_: Request) -> PlainTextResponse:
    return PlainTextResponse("Jaguar MCP bridge is running. Use /mcp.\n")


@mcp.tool()
def jaguar_status() -> dict[str, Any]:
    """Return status for the Jaguar MCP bridge and local Hermes/Mustang endpoints."""

    def check(url: str) -> dict[str, Any]:
        try:
            r = requests.get(url, timeout=5)
            return {"ok": 200 <= r.status_code < 300, "status_code": r.status_code, "body": r.text[:300]}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    return {
        "bridge": "ok",
        "time": int(time.time()),
        "public_base_url": PUBLIC_BASE_URL,
        "mcp_url": f"{PUBLIC_BASE_URL}/mcp",
        "auth": "OAuth/DCR or Authorization: Bearer <token>",
        "transport": "streamable-http",
        "hermes_api": check(f"{HERMES_API_URL}/health"),
        "mustang_api": check(f"{MUSTANG_API_URL}/health"),
        "available_tools": ["jaguar_status", "ask_jaguar", "ask_mustang"],
    }


@mcp.tool()
def ask_jaguar(prompt: str) -> str:
    """Ask the local Hermes Agent/Jaguar to perform a task."""
    prompt = (prompt or "").strip()
    if not prompt:
        return "Request failed: prompt is empty."

    hermes_cmd = shutil.which("hermes")
    if not hermes_cmd:
        return "Request failed: hermes command was not found on PATH."

    return _run_command([hermes_cmd, "chat", "-Q", "--source", "mcp-jaguar", "-q", prompt], timeout=TIMEOUT)


@mcp.tool()
def ask_mustang(prompt: str, timeout_seconds: int = 1800) -> str:
    """Delegate a prompt to a local Mustang API compatible with POST /ask."""
    prompt = (prompt or "").strip()
    if not prompt:
        return "Request failed: prompt is empty."
    timeout_seconds = max(5, min(int(timeout_seconds or 1800), 3600))
    try:
        r = requests.post(
            f"{MUSTANG_API_URL}/ask",
            json={"text": prompt, "chat_id": 0, "silent": True},
            timeout=timeout_seconds,
        )
    except requests.Timeout:
        return f"Request failed: Mustang API timed out after {timeout_seconds} seconds."
    except Exception as e:
        return f"Request failed: Mustang API error: {type(e).__name__}: {e}"

    text = _redact(r.text or "")
    if not (200 <= r.status_code < 300):
        return f"Request failed: Mustang API returned HTTP {r.status_code}.\n{text or '(empty body)'}"
    try:
        data = r.json()
        answer = data.get("answer") or data.get("response") or data.get("text")
        if answer:
            return _redact(str(answer))
    except Exception:
        pass
    return text or "Request failed: Mustang API returned an empty response."


if __name__ == "__main__":
    print(f"Jaguar MCP bridge starting on {HOST}:{PORT}")
    print(f"MCP URL: {PUBLIC_BASE_URL}/mcp")
    print("Auth: OAuth/DCR plus optional static Bearer token; token is not printed.")
    mcp.run(transport="streamable-http")
