"""HTTPS 安全控制网关（登录鉴权、防 CSRF、严格 CSP 与静态前端托管）。"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import ssl
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, Optional

from aiohttp import web

from .config import ConfigError
from .config_io import load_json, save_json
from .supervisor import EngineSupervisor

log = logging.getLogger("duobot.web")

SESSION_COOKIE = "duobot_sid"
SESSION_TTL = 7 * 86400
PBKDF2_ITERS = 310_000
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


class Auth:
    """PBKDF2-HMAC-SHA256 面板密码认证与内存会话管理。"""

    def __init__(self, path: str):
        self.path = path
        self.salt = ""
        self.digest = ""
        self._sessions: Dict[str, float] = {}
        self._fails: Dict[str, Deque[float]] = defaultdict(deque)
        self._load()

    def _load(self) -> None:
        data = load_json(self.path)
        self.salt = str(data.get("salt") or "")
        self.digest = str(data.get("digest") or "")

    @property
    def configured(self) -> bool:
        return bool(self.salt and self.digest)

    def _hash(self, password: str, salt_hex: str) -> str:
        raw = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), PBKDF2_ITERS
        )
        return raw.hex()

    def set_password(self, password: str) -> None:
        if not isinstance(password, str) or len(password) < 8:
            raise ConfigError("面板密码至少需要 8 位字符")
        salt_hex = os.urandom(16).hex()
        digest_hex = self._hash(password, salt_hex)
        save_json(
            self.path,
            {"alg": "pbkdf2_sha256", "iters": PBKDF2_ITERS, "salt": salt_hex, "digest": digest_hex},
        )
        self.salt = salt_hex
        self.digest = digest_hex
        self._sessions.clear()

    def verify_password(self, password: str) -> bool:
        if not self.configured or not isinstance(password, str):
            return False
        got = self._hash(password, self.salt)
        return hmac.compare_digest(got, self.digest)

    def rate_limited(self, ip: str) -> bool:
        now = time.time()
        q = self._fails[ip]
        while q and now - q[0] > 60:
            q.popleft()
        return len(q) >= 10

    def record_fail(self, ip: str) -> None:
        self._fails[ip].append(time.time())

    def new_session(self) -> str:
        now = time.time()
        expired = [k for k, exp in self._sessions.items() if exp < now]
        for k in expired:
            del self._sessions[k]
        sid = secrets.token_urlsafe(32)
        self._sessions[sid] = now + SESSION_TTL
        return sid

    def valid_session(self, sid: str) -> bool:
        if not sid:
            return False
        exp = self._sessions.get(sid)
        if exp is None or exp < time.time():
            self._sessions.pop(sid, None)
            return False
        self._sessions[sid] = time.time() + SESSION_TTL
        return True

    def drop_session(self, sid: str) -> None:
        self._sessions.pop(sid, None)


def _read_static(filename: str) -> bytes:
    path = os.path.join(STATIC_DIR, filename)
    with open(path, "rb") as f:
        return f.read()


class DuoPanel:
    def __init__(
        self,
        supervisor: EngineSupervisor,
        auth: Auth,
        host: str,
        port: int,
        ssl_context: Optional[ssl.SSLContext],
    ):
        self.sup = supervisor
        self.auth = auth
        self.host = host
        self.port = int(port)
        self.ssl_context = ssl_context
        self._runner: Optional[web.AppRunner] = None
        self._site: Optional[web.TCPSite] = None
        self.app = web.Application(middlewares=[self._security_middleware], client_max_size=2 * 1024 * 1024)
        self._setup_routes()

    @web.middleware
    async def _security_middleware(self, request: web.Request, handler):
        resp = await handler(request)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        )
        return resp

    def _setup_routes(self) -> None:
        r = self.app.router
        r.add_get("/", self.handle_index)
        r.add_get("/healthz", self.handle_healthz)
        r.add_get("/static/style.css", self.handle_css)
        r.add_get("/static/app.js", self.handle_js)
        r.add_get("/static/login.js", self.handle_login_js)

        r.add_post("/api/auth/login", self.handle_login)
        r.add_post("/api/auth/logout", self.handle_logout)
        r.add_post("/api/auth/password", self.handle_password)

        r.add_get("/api/duo/bootstrap", self.handle_bootstrap)
        r.add_post("/api/duo/platforms", self.handle_platforms)
        r.add_post("/api/duo/credentials", self.handle_credentials)
        r.add_post("/api/duo/profiles", self.handle_profiles)
        r.add_get("/api/duo/spread", self.handle_spread)
        r.add_get("/api/duo/auto", self.handle_auto_get)
        r.add_post("/api/duo/auto", self.handle_auto_set)
        r.add_get("/api/duo/positions", self.handle_positions)
        r.add_get("/api/duo/accounts", self.handle_accounts)
        r.add_post("/api/duo/close", self.handle_close)
        r.add_post("/api/duo/close-all", self.handle_close_all)
        r.add_post("/api/duo/reconcile", self.handle_reconcile)
        r.add_post("/api/duo/resume", self.handle_resume)
        r.add_post("/api/duo/dismiss", self.handle_dismiss)
        r.add_get("/api/duo/export/{kind}", self.handle_export)

    def _require_auth(self, request: web.Request) -> Optional[web.Response]:
        sid = request.cookies.get(SESSION_COOKIE, "")
        if not self.auth.valid_session(sid):
            return web.json_response({"error": "请先登录面板"}, status=401)
        return None

    async def _read_json(self, request: web.Request) -> Dict[str, Any]:
        ctype = (request.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            raise web.HTTPBadRequest(text='{"error":"请求必须使用 application/json"}', content_type="application/json")
        try:
            data = await request.json()
        except Exception as exc:
            raise web.HTTPBadRequest(text='{"error":"JSON 格式不合法"}', content_type="application/json") from exc
        if not isinstance(data, dict):
            raise web.HTTPBadRequest(text='{"error":"JSON 顶层必须是对象"}', content_type="application/json")
        return data

    # ------------------------------------------------------------------ 页面与静态资源
    async def handle_healthz(self, _request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "engine_state": self.sup.engine_state})

    async def handle_index(self, request: web.Request) -> web.Response:
        sid = request.cookies.get(SESSION_COOKIE, "")
        fname = "index.html" if self.auth.valid_session(sid) else "login.html"
        return web.Response(body=_read_static(fname), content_type="text/html", charset="utf-8")

    async def handle_css(self, _request: web.Request) -> web.Response:
        return web.Response(body=_read_static("style.css"), content_type="text/css", charset="utf-8")

    async def handle_js(self, request: web.Request) -> web.Response:
        if self._require_auth(request):
            return web.Response(status=401, text="// unauthorized", content_type="application/javascript")
        return web.Response(body=_read_static("app.js"), content_type="application/javascript", charset="utf-8")

    async def handle_login_js(self, _request: web.Request) -> web.Response:
        return web.Response(body=_read_static("login.js"), content_type="application/javascript", charset="utf-8")

    # ------------------------------------------------------------------ 登录与密码
    async def handle_login(self, request: web.Request) -> web.Response:
        ip = request.remote or "unknown"
        if self.auth.rate_limited(ip):
            return web.json_response({"error": "尝试次数过多，请 1 分钟后再试"}, status=429)
        body = await self._read_json(request)
        pw = str(body.get("password") or "")
        if not self.auth.verify_password(pw):
            self.auth.record_fail(ip)
            return web.json_response({"error": "密码不正确"}, status=401)
        sid = self.auth.new_session()
        resp = web.json_response({"ok": True})
        resp.set_cookie(
            SESSION_COOKIE,
            sid,
            httponly=True,
            samesite="Strict",
            secure=(self.ssl_context is not None),
            max_age=SESSION_TTL,
            path="/",
        )
        return resp

    async def handle_logout(self, request: web.Request) -> web.Response:
        sid = request.cookies.get(SESSION_COOKIE, "")
        if sid:
            self.auth.drop_session(sid)
        resp = web.json_response({"ok": True})
        resp.del_cookie(SESSION_COOKIE, path="/")
        return resp

    async def handle_password(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        body = await self._read_json(request)
        old_pw = str(body.get("old_password") or "")
        new_pw = str(body.get("new_password") or "")
        if not self.auth.verify_password(old_pw):
            return web.json_response({"error": "当前密码不正确"}, status=400)
        try:
            self.auth.set_password(new_pw)
        except ConfigError as exc:
            return web.json_response({"error": str(exc)}, status=400)
        sid = self.auth.new_session()
        resp = web.json_response({"ok": True})
        resp.set_cookie(
            SESSION_COOKIE,
            sid,
            httponly=True,
            samesite="Strict",
            secure=(self.ssl_context is not None),
            max_age=SESSION_TTL,
            path="/",
        )
        return resp

    # ------------------------------------------------------------------ 业务路由
    async def handle_bootstrap(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        return web.json_response(await self.sup.bootstrap_payload())

    async def handle_platforms(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        body = await self._read_json(request)
        st, data = await self.sup.update_platforms(body)
        return web.json_response(data, status=st)

    async def handle_credentials(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        body = await self._read_json(request)
        st, data = await self.sup.update_credentials(body)
        return web.json_response(data, status=st)

    async def handle_profiles(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        body = await self._read_json(request)
        st, data = await self.sup.manage_profiles(body)
        return web.json_response(data, status=st)

    async def handle_spread(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        q = request.query
        params: Dict[str, Any] = {
            "limit": q.get("limit", "100"),
            "watch": "0",
        }
        if q.get("pair") and q.get("pair") != "all":
            params["pair"] = q.get("pair")
        if q.get("signal") == "1":
            params["signal"] = "1"
        if q.get("base"):
            params["base"] = q.get("base")
        st, data = await self.sup.proxy_get("/api/rh-spread", params=params, timeout_sec=10.0)
        return web.json_response(data, status=st)

    async def handle_auto_get(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        st, data = await self.sup.proxy_get("/api/rh-spread/auto", timeout_sec=10.0)
        return web.json_response(data, status=st)

    async def handle_auto_set(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        body = await self._read_json(request)
        st, data = await self.sup.proxy_post("/api/rh-spread/auto", body, timeout_sec=15.0)
        return web.json_response(data, status=st)

    async def handle_positions(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        q = request.query
        mode = q.get("mode", "live" if self.sup.settings.live_enabled else "paper")
        try:
            page = max(1, int(q.get("closed_page", "1")))
        except ValueError:
            page = 1
        try:
            per_page = max(1, min(100, int(q.get("closed_per_page", "20"))))
        except ValueError:
            per_page = 20
        show_dismissed = q.get("show_dismissed") == "true"
        st, data = await self.sup.get_positions(mode, page, per_page, show_dismissed)
        return web.json_response(data, status=st)

    async def handle_accounts(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        st, data = await self.sup.get_accounts()
        return web.json_response(data, status=st)

    async def handle_close(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        body = await self._read_json(request)
        mode = str(body.get("mode") or ("live" if self.sup.settings.live_enabled else "paper"))
        st, data = await self.sup.close_position(mode, str(body.get("position_id") or ""))
        return web.json_response(data, status=st)

    async def handle_close_all(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        body = await self._read_json(request)
        mode = str(body.get("mode") or ("live" if self.sup.settings.live_enabled else "paper"))
        st, data = await self.sup.close_all_positions(mode)
        return web.json_response(data, status=st)

    async def handle_reconcile(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        body = await self._read_json(request)
        mode = str(body.get("mode") or ("live" if self.sup.settings.live_enabled else "paper"))
        st, data = await self.sup.reconcile_and_monitor(mode)
        return web.json_response(data, status=st)

    async def handle_resume(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        body = await self._read_json(request)
        paused = bool(body.get("paused", False))
        st, data = await self.sup.set_pause(paused)
        return web.json_response(data, status=st)

    async def handle_dismiss(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        body = await self._read_json(request)
        st, data = await self.sup.proxy_post("/api/trade/dismiss", body, timeout_sec=15.0)
        return web.json_response(data, status=st)

    async def handle_export(self, request: web.Request) -> web.Response:
        err = self._require_auth(request)
        if err:
            return err
        kind = request.match_info.get("kind", "")
        st, content, ctype, fname = await self.sup.export_data(kind)
        if st != 200:
            return web.Response(status=st, body=content, content_type="application/json")
        return web.Response(
            status=200,
            body=content,
            headers={
                "Content-Type": ctype,
                "Content-Disposition": f'attachment; filename="{fname}"',
            },
        )

    async def start(self) -> None:
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, self.host, self.port, ssl_context=self.ssl_context)
        await self._site.start()
        scheme = "https" if self.ssl_context else "http"
        log.info("多合一安全面板已监听：%s://%s:%d", scheme, self.host, self.port)

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()
            self._runner = None
            self._site = None
