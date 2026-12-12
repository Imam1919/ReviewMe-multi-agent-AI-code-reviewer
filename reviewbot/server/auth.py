"""Dashboard login: "Sign in with GitHub" using the GitHub App's user authorization.

Flow:
  /auth/login     -> redirect to GitHub with a random `state` (kept in a short-lived cookie)
  /auth/callback  -> GitHub sends back `code`; we swap it for a user token, read who the user
                     is and which installations of OUR app they can access, then set a signed
                     session cookie. The user token itself is never stored.
  /auth/logout    -> clears the cookie

Sessions are signed (HMAC-SHA256) cookies, so the server keeps no session table. A user
only ever sees repositories from installations GitHub says they can access.

AUTH_MODE=dev skips GitHub entirely and logs you in as "dev" with access to everything.
It's for local development only.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Annotated
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from ..github_client import api_url
from .settings import ServerSettings

SESSION_COOKIE = "rb_session"
STATE_COOKIE = "rb_oauth_state"
SESSION_DAYS = 7
ALL = "*"


# --------------------------------------------------------------------------------------
# Signed cookies
# --------------------------------------------------------------------------------------


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(payload: dict, secret: str) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    mac = _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{mac}"


def unsign(token: str | None, secret: str) -> dict | None:
    """Return the payload if the signature is valid and it hasn't expired, else None."""
    if not token or "." not in token:
        return None
    body, mac = token.rsplit(".", 1)
    expected = _b64(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(expected, mac):
        return None
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if payload.get("exp", 0) < time.time():
        return None
    return payload


# --------------------------------------------------------------------------------------
# Current user
# --------------------------------------------------------------------------------------


@dataclass
class SessionUser:
    login: str
    name: str | None
    avatar_url: str | None
    installations: list[int] | str  # GitHub installation ids, or "*" in dev mode

    @property
    def all_access(self) -> bool:
        return self.installations == ALL


def get_settings(request: Request) -> ServerSettings:
    return request.app.state.settings


Settings = Annotated[ServerSettings, Depends(get_settings)]


def current_user(request: Request) -> SessionUser:
    s: ServerSettings = request.app.state.settings
    payload = unsign(request.cookies.get(SESSION_COOKIE), s.session_secret or "")
    if not payload:
        raise HTTPException(status_code=401, detail="Not signed in")
    return SessionUser(
        login=payload["login"],
        name=payload.get("name"),
        avatar_url=payload.get("avatar"),
        installations=payload.get("inst", []),
    )


def require_csrf_header(request: Request) -> None:
    """Changes must come from our own frontend. Browsers won't let another site add a custom
    header to a cross-site request without CORS, which we don't allow."""
    if request.headers.get("X-Requested-With") != "reviewbot":
        raise HTTPException(status_code=403, detail="Missing X-Requested-With header")


def _set_session(response, s: ServerSettings, payload: dict) -> None:
    payload = {**payload, "exp": int(time.time()) + SESSION_DAYS * 86400}
    response.set_cookie(
        SESSION_COOKIE, sign(payload, s.session_secret), max_age=SESSION_DAYS * 86400,
        httponly=True, samesite="lax", secure=s.secure_cookies, path="/",
    )


# --------------------------------------------------------------------------------------
# GitHub OAuth client
# --------------------------------------------------------------------------------------


class GitHubOAuth:
    def __init__(self, settings: ServerSettings, transport: httpx.AsyncBaseTransport | None = None):
        self.s = settings
        self.transport = transport

    @property
    def redirect_uri(self) -> str:
        return f"{self.s.public_url}/auth/callback"

    def authorize_url(self, state: str) -> str:
        query = urlencode({"client_id": self.s.github_client_id, "redirect_uri": self.redirect_uri,
                           "state": state})
        return f"{self.s.github_web_url}/login/oauth/authorize?{query}"

    async def login(self, code: str) -> dict:
        """Swap the code for a user token, then read the user and their installations."""
        async with httpx.AsyncClient(timeout=20, transport=self.transport) as http:
            r = await http.post(
                f"{self.s.github_web_url}/login/oauth/access_token",
                data={"client_id": self.s.github_client_id,
                      "client_secret": self.s.github_client_secret,
                      "code": code, "redirect_uri": self.redirect_uri},
                headers={"Accept": "application/json"},
            )
            data = r.json() if r.status_code == 200 else {}
            token = data.get("access_token")
            if not token:
                raise HTTPException(
                    status_code=400,
                    detail=f"GitHub login failed: {data.get('error_description') or r.status_code}",
                )
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                       "User-Agent": "reviewbot"}
            user = (await http.get(f"{api_url()}/user", headers=headers)).json()
            installations: list[int] = []
            page = 1
            while True:  # only installations of THIS app that the user can access
                r = await http.get(f"{api_url()}/user/installations",
                                   params={"per_page": 100, "page": page}, headers=headers)
                batch = r.json().get("installations", []) if r.status_code == 200 else []
                installations += [i["id"] for i in batch]
                if len(batch) < 100:
                    break
                page += 1
        return {"login": user.get("login", "unknown"), "name": user.get("name"),
                "avatar": user.get("avatar_url"), "inst": installations}


# --------------------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------------------

router = APIRouter()


@router.get("/api/auth/config", tags=["auth"])
async def auth_config(s: Settings):
    """Tells the login page which button to show."""
    return {"mode": s.auth_mode, "login_url": "/auth/dev-login" if s.auth_mode == "dev"
            else "/auth/login"}


@router.get("/auth/login", tags=["auth"], include_in_schema=False)
async def login(request: Request, s: Settings):
    if s.auth_mode != "github":
        return RedirectResponse("/auth/dev-login")
    missing = [n for n, v in (("GITHUB_CLIENT_ID", s.github_client_id),
                              ("GITHUB_CLIENT_SECRET", s.github_client_secret)) if not v]
    if missing:
        raise HTTPException(status_code=503,
                            detail=f"Sign-in isn't set up yet. Add {', '.join(missing)} to .env.")
    state = secrets.token_urlsafe(24)
    oauth: GitHubOAuth = request.app.state.oauth
    response = RedirectResponse(oauth.authorize_url(state))
    response.set_cookie(STATE_COOKIE, sign({"state": state, "exp": int(time.time()) + 600},
                                           s.session_secret), max_age=600, httponly=True,
                        samesite="lax", secure=s.secure_cookies, path="/")
    return response


@router.get("/auth/callback", tags=["auth"], include_in_schema=False)
async def callback(request: Request, s: Settings, code: str = "", state: str = ""):
    saved = unsign(request.cookies.get(STATE_COOKIE), s.session_secret or "")
    if not code or not saved or not hmac.compare_digest(saved.get("state", ""), state):
        raise HTTPException(status_code=400, detail="Login expired or was tampered with. Try again.")
    oauth: GitHubOAuth = request.app.state.oauth
    payload = await oauth.login(code)
    response = RedirectResponse(s.after_login_url)
    response.delete_cookie(STATE_COOKIE, path="/")
    _set_session(response, s, payload)
    return response


@router.get("/auth/dev-login", tags=["auth"], include_in_schema=False)
async def dev_login(s: Settings):
    if s.auth_mode != "dev":
        raise HTTPException(status_code=404, detail="Not found")
    response = RedirectResponse(s.after_login_url)
    _set_session(response, s, {"login": "dev", "name": "Local developer", "avatar": None,
                               "inst": ALL})
    return response


@router.post("/auth/logout", tags=["auth"], dependencies=[Depends(require_csrf_header)])
async def logout():
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response
