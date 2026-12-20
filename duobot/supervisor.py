"""底层 Rust 高频引擎 (arb-web) 进程守护、无缝热重载与安全代理层。"""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import os
import secrets
import signal
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, List, Optional, Tuple

import aiohttp

from . import __version__
from .config import ConfigError, GatewaySettings, ProfileBook
from .venues import (
    VENUES_META,
    VENUE_BY_ID,
    build_venue_env,
    compute_pairs,
    masked_credentials_summary,
    redact,
    validate_venue_credentials,
)

log = logging.getLogger("duobot.supervisor")

MAX_LOG_LINES = 120
BEIJING_TZ = timezone(timedelta(hours=8))


def _fmt_bj(iso_str: Any) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso_str).replace("Z", "+00:00"))
        return dt.astimezone(BEIJING_TZ).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return str(iso_str)


class EngineSupervisor:
    """管理本地回环地址上的 Rust `arb-web` 进程，所有敏感私钥仅通过内存环境变量注入。"""

    def __init__(
        self,
        data_dir: str,
        engine_bin: str,
        signer_lib: str,
        internal_port: int = 18921,
    ):
        self.data_dir = os.path.abspath(data_dir)
        self.engine_dir = os.path.join(self.data_dir, "engine")
        self.rh_dir = os.path.join(self.engine_dir, "rh-spread")
        self.journals_dir = os.path.join(self.engine_dir, "journals")
        os.makedirs(self.rh_dir, mode=0o700, exist_ok=True)
        os.makedirs(self.journals_dir, mode=0o700, exist_ok=True)

        self.engine_bin = os.path.abspath(engine_bin)
        self.signer_lib = os.path.abspath(signer_lib)
        self.internal_port = int(internal_port)
        self.internal_url = f"http://127.0.0.1:{self.internal_port}"
        self.internal_token = secrets.token_hex(24)

        self.settings_path = os.path.join(self.data_dir, "gateway_settings.json")
        self.profiles_path = os.path.join(self.data_dir, "profiles.json")
        self.settings = GatewaySettings.load(self.settings_path)
        self.profiles = ProfileBook(self.profiles_path)

        self.proc: Optional[asyncio.subprocess.Process] = None
        self._reader_tasks: List[asyncio.Task] = []
        self._lock = asyncio.Lock()
        self._session: Optional[aiohttp.ClientSession] = None
        self._shutting_down = False
        self._monitor_task: Optional[asyncio.Task] = None

        self.logs: Deque[str] = deque(maxlen=MAX_LOG_LINES)
        self.engine_state = "stopped"  # stopped / starting / running / error
        self.engine_pid: Optional[int] = None
        self.engine_started_at: Optional[float] = None
        self.last_engine_error: str = ""
        self.last_fallback_notice: str = ""

    # ------------------------------------------------------------------ 生命周期
    async def start(self) -> None:
        self._shutting_down = False
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=65))
        async with self._lock:
            await self._launch_with_fallback()
        self._monitor_task = asyncio.create_task(self._watchdog_loop())

    async def shutdown(self) -> None:
        self._shutting_down = True
        if self._monitor_task:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass
            self._monitor_task = None
        async with self._lock:
            await self._stop_process()
        if self._session:
            await self._session.close()
            self._session = None

    def _log_line(self, prefix: str, line: str) -> None:
        clean = redact(line.rstrip("\r\n"), self.profiles.all_secret_values())
        if not clean:
            return
        ts = datetime.now(BEIJING_TZ).strftime("%H:%M:%S")
        self.logs.append(f"[{ts}] {prefix}{clean}")

    async def _drain_stream(self, stream: Optional[asyncio.StreamReader], prefix: str) -> None:
        if stream is None:
            return
        try:
            while True:
                raw = await stream.readline()
                if not raw:
                    break
                text = raw.decode("utf-8", errors="replace")
                self._log_line(prefix, text)
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # noqa: BLE001
            self._log_line("!", f"读取引擎日志中断: {type(exc).__name__}")

    def _pair_plan(self) -> Dict[str, Any]:
        return compute_pairs(
            self.settings.selected_venues,
            self.settings.disabled_pairs,
            allow_bitget_mexc=self.settings.allow_bitget_mexc,
        )

    def _build_env(self, live_enabled: bool) -> Tuple[Dict[str, str], Dict[str, Any]]:
        plan = self._pair_plan()
        active_pairs: List[str] = plan["active_pairs"]
        active_venues: List[str] = plan["active_venues"]
        if len(active_pairs) < 1 or len(active_venues) < 2:
            raise ConfigError("至少需要保留 1 组激活的对冲配对（至少 2 个平台）")

        env: Dict[str, str] = {
            "PATH": os.environ.get("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"),
            "HOME": os.environ.get("HOME", "/tmp"),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "RUST_BACKTRACE": "0",
            "ARB_BIND_HOST": "127.0.0.1",
            "ARB_HTTP_PORT": str(self.internal_port),
            "ARB_WEB_TOKEN": self.internal_token,
            "ARB_RH_SPREAD": "on",
            "ARB_RH_SPREAD_WATCH": "off",
            "ARB_RH_SPREAD_PAIRS": ",".join(active_pairs),
            "ARB_VENUES": ",".join(active_venues),
            "ARB_RH_MIN_MINUTES": str(self.settings.min_warmup_minutes),
            "ARB_RH_SPREAD_ALERT_PCT": str(self.settings.alert_net_pct),
            "ARB_RH_SPREAD_EQUITIES_ONLY": "on" if self.settings.equities_only else "off",
            "ARB_RH_SPREAD_DIR": self.rh_dir,
            "ARB_LEDGER": os.path.join(self.engine_dir, "arb-paper-ledger.jsonl"),
            "ARB_LIVE_LEDGER": os.path.join(self.engine_dir, "arb-live-ledger.jsonl"),
            "ARB_LIVE_JOURNAL_DIR": self.journals_dir,
            "ARB_PRECHECK_STATE": os.path.join(self.engine_dir, "precheck-watches.json"),
            "ARB_HL_BOOK": self.settings.hl_book_mode,
            "ARB_HL_WS_ORDERS": "on" if self.settings.hl_ws_orders else "off",
            "ARB_MAX_DAILY_LOSS_USDT": str(self.settings.max_daily_loss_usdt),
            "ARB_MAX_POSITION_USDT": "off",
            "ARB_MAX_OPEN_POSITIONS": "off",
            "ARB_SCAN_INTERVAL_SEC": str(self.settings.scan_interval_sec),
            "ARB_SHUTDOWN_GRACE_SEC": "45",
            "ARB_WEB_PAPER_WATCH_SEC": str(self.settings.paper_watch_sec),
            "ARB_RH_MAKER_SHADOW": "on" if "binance" in active_venues else "off",
            "ARB_LOG": "info",
        }
        if live_enabled:
            slip_frac = max(0.0001, min(0.05, self.settings.market_slippage_pct / 100.0))
            env["ARB_WEB_LIVE"] = "trade"
            env["ARB_LIVE_VENUES"] = ",".join(active_venues)
            env["ARB_WEB_MARKET_SLIPPAGE"] = f"{slip_frac:.6f}".rstrip("0").rstrip(".")
            env["ARB_WEB_LIVE_WATCH_SEC"] = str(self.settings.live_watch_sec)
        else:
            env["ARB_WEB_LIVE"] = "off"

        venue_env = build_venue_env(
            active_venues=active_venues,
            creds=self.profiles.active_credentials,
            signer_lib_path=self.signer_lib,
            live_enabled=live_enabled,
        )
        env.update(venue_env)
        return env, plan

    async def _stop_process(self) -> None:
        proc = self.proc
        if proc is None:
            self.engine_pid = None
            self.engine_state = "stopped"
            return
        if proc.returncode is None:
            self._log_line("* ", "正在通知高频引擎优雅停机（等待在途订单排空）…")
            try:
                proc.send_signal(signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=50.0)
            except asyncio.TimeoutError:
                self._log_line("! ", "引擎优雅退出超时，强制结束进程")
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(proc.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    pass
        for t in self._reader_tasks:
            t.cancel()
        for t in self._reader_tasks:
            try:
                await t
            except asyncio.CancelledError:
                pass
        self._reader_tasks.clear()
        self.proc = None
        self.engine_pid = None
        self.engine_state = "stopped"

    async def _spawn_and_wait_healthy(self, live_enabled: bool, timeout_sec: float = 75.0) -> Tuple[bool, str]:
        if not os.path.isfile(self.engine_bin):
            msg = f"找不到 Rust 引擎二进制文件：{self.engine_bin}（请先运行 ./install.sh 完成编译）"
            self.engine_state = "error"
            self.last_engine_error = msg
            self._log_line("! ", msg)
            return False, msg

        try:
            env, plan = self._build_env(live_enabled=live_enabled)
        except ConfigError as exc:
            msg = str(exc)
            self.engine_state = "error"
            self.last_engine_error = msg
            return False, msg

        start_log_len = len(self.logs)
        self.engine_state = "starting"
        mode_text = "实盘连接" if live_enabled else "纸面 / 实时监控"
        self._log_line(
            "* ",
            f"启动高频引擎 [{mode_text}] · 配对={','.join(plan['active_pairs'])} · HL盘口={self.settings.hl_book_mode} · 预热={self.settings.min_warmup_minutes}分钟",
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                self.engine_bin,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.engine_dir,
                env=env,
            )
        except OSError as exc:
            msg = f"无法启动 arb-web：{exc}"
            self.engine_state = "error"
            self.last_engine_error = msg
            self._log_line("! ", msg)
            return False, msg

        self.proc = proc
        self.engine_pid = proc.pid
        self.engine_started_at = time.time()
        self._reader_tasks = [
            asyncio.create_task(self._drain_stream(proc.stdout, "")),
            asyncio.create_task(self._drain_stream(proc.stderr, "")),
        ]

        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            if proc.returncode is not None:
                await asyncio.sleep(0.25)
                recent = list(self.logs)[start_log_len:]
                tail = "\n".join(recent[-8:]) if recent else f"退出码 {proc.returncode}"
                msg = redact(f"引擎启动失败退出（code={proc.returncode}）：{tail}", self.profiles.all_secret_values())
                await self._stop_process()
                self.engine_state = "error"
                self.last_engine_error = msg
                return False, msg
            if await self._check_health():
                self.engine_state = "running"
                self.last_engine_error = ""
                self._log_line("* ", f"高频引擎已就绪（PID {proc.pid}，模式：{mode_text}）")
                return True, ""
            await asyncio.sleep(0.5)

        msg = "引擎启动健康检查超时（可能首次拉取多所市场较慢或网络不通）"
        await self._stop_process()
        self.engine_state = "error"
        self.last_engine_error = msg
        return False, msg

    async def _launch_with_fallback(self) -> None:
        self.last_fallback_notice = ""
        if self.settings.live_enabled:
            plan = self._pair_plan()
            ok, issues = validate_venue_credentials(
                plan["active_venues"],
                self.profiles.active_credentials,
                signer_lib_path=self.signer_lib,
            )
            if not ok:
                flat = "; ".join(f"{g}: {'，'.join(es)}" for g, es in issues.items())
                self.settings.live_enabled = False
                self.settings.save(self.settings_path)
                self.last_fallback_notice = f"所选平台凭据未通过校验，已自动回退到纸面/行情监控模式：{flat}"
                self._log_line("! ", self.last_fallback_notice)
            else:
                started, err = await self._spawn_and_wait_healthy(live_enabled=True)
                if started:
                    return
                # 实盘连接失败（例如 API Key 错误、IP 未加白名单），自动降级拉起监控确保前端不瘫痪
                self.settings.live_enabled = False
                self.settings.save(self.settings_path)
                self.last_fallback_notice = f"实盘账户连接失败，已自动降级回纸面/行情监控模式（前端可正常查看日志与修正密钥）。原因：{err}"
                self._log_line("! ", self.last_fallback_notice)
                self.last_engine_error = self.last_fallback_notice
        ok, err = await self._spawn_and_wait_healthy(live_enabled=False)
        if not ok:
            self.last_engine_error = err

    async def _watchdog_loop(self) -> None:
        while not self._shutting_down:
            await asyncio.sleep(5)
            if self._shutting_down:
                break
            if self._lock.locked():
                continue
            proc = self.proc
            if proc is not None and proc.returncode is not None:
                code = proc.returncode
                self._log_line("! ", f"检测到高频引擎意外退出（code={code}），正在自动拉起…")
                async with self._lock:
                    if self._shutting_down:
                        break
                    await self._stop_process()
                    await self._launch_with_fallback()

    async def _check_health(self) -> bool:
        if not self._session:
            return False
        try:
            async with self._session.get(
                f"{self.internal_url}/healthz",
                timeout=aiohttp.ClientTimeout(total=2.0),
            ) as resp:
                return resp.status == 200
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------------ 内部代理
    def _auth_headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.internal_token}",
            "Accept": "application/json",
        }

    async def proxy_get(
        self,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        timeout_sec: float = 15.0,
    ) -> Tuple[int, Any]:
        if not self._session or self.engine_state != "running":
            return 503, {"error": self.last_engine_error or "高频引擎正在启动或未就绪，请稍候几秒"}
        try:
            clean_params = {k: str(v) for k, v in (params or {}).items() if v is not None and str(v) != ""}
            async with self._session.get(
                f"{self.internal_url}{path}",
                params=clean_params,
                headers=self._auth_headers(),
                timeout=aiohttp.ClientTimeout(total=timeout_sec),
            ) as resp:
                try:
                    data = await resp.json(content_type=None)
                except Exception:  # noqa: BLE001
                    text = await resp.text()
                    data = {"error": redact(text[:400], self.profiles.all_secret_values())}
                return resp.status, data
        except asyncio.TimeoutError:
            return 504, {"error": "高频引擎响应超时"}
        except Exception as exc:  # noqa: BLE001
            return 502, {"error": f"连接高频引擎失败：{type(exc).__name__}"}

    async def proxy_post(
        self,
        path: str,
        body: Dict[str, Any],
        timeout_sec: float = 65.0,
    ) -> Tuple[int, Any]:
        if not self._session or self.engine_state != "running":
            return 503, {"error": self.last_engine_error or "高频引擎正在启动或未就绪，请稍候几秒"}
        try:
            headers = self._auth_headers()
            headers["Content-Type"] = "application/json"
            async with self._session.post(
                f"{self.internal_url}{path}",
                json=body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=timeout_sec),
            ) as resp:
                try:
                    data = await resp.json(content_type=None)
                except Exception:  # noqa: BLE001
                    text = await resp.text()
                    data = {"error": redact(text[:400], self.profiles.all_secret_values())}
                return resp.status, data
        except asyncio.TimeoutError:
            return 504, {"error": "高频引擎操作超时（若正在实盘下单/平仓，请先点击「重新核对」确认真实状态）"}
        except Exception as exc:  # noqa: BLE001
            return 502, {"error": f"连接高频引擎失败：{type(exc).__name__}"}

    # ------------------------------------------------------------------ 业务接口
    async def bootstrap_payload(self) -> Dict[str, Any]:
        plan = self._pair_plan()
        creds_summary = masked_credentials_summary(
            self.profiles.active_credentials, signer_lib_path=self.signer_lib
        )
        trade_cfg = None
        auto_data = None
        if self.engine_state == "running":
            st1, cfg = await self.proxy_get("/api/trade/config", timeout_sec=5.0)
            if st1 == 200:
                trade_cfg = cfg
            st2, ad = await self.proxy_get("/api/rh-spread/auto", timeout_sec=5.0)
            if st2 == 200:
                auto_data = ad
        return {
            "version": __version__,
            "venues_meta": VENUES_META,
            "settings": self.settings.to_dict(),
            "pair_plan": plan,
            "credentials": creds_summary,
            "profiles": self.profiles.list_public(),
            "active_profile_id": self.profiles.active_id,
            "engine": {
                "state": self.engine_state,
                "pid": self.engine_pid,
                "uptime_sec": int(time.time() - self.engine_started_at) if self.engine_started_at and self.engine_state == "running" else 0,
                "last_error": self.last_engine_error,
                "fallback_notice": self.last_fallback_notice,
                "signer_present": os.path.isfile(self.signer_lib),
                "binary_present": os.path.isfile(self.engine_bin),
                "logs": list(self.logs)[-80:],
            },
            "trade_config": trade_cfg,
            "auto": auto_data,
        }

    async def _disable_auto_if_running(self) -> None:
        if self.engine_state != "running":
            return
        st, ad = await self.proxy_get("/api/rh-spread/auto", timeout_sec=4.0)
        if st == 200 and isinstance(ad, dict) and ad.get("settings", {}).get("enabled"):
            self._log_line("* ", "切换平台或重连前自动关闭新开仓（保护已有仓位）")
            await self.proxy_post("/api/rh-spread/auto", {"enabled": False}, timeout_sec=8.0)

    async def _count_live_open_positions(self) -> int:
        if not self.settings.live_enabled or self.engine_state != "running":
            return 0
        st, data = await self.proxy_get("/api/positions", {"mode": "live", "closed_per_page": 1}, timeout_sec=8.0)
        if st == 200 and isinstance(data, dict):
            return len(data.get("open") or [])
        return 0

    async def update_platforms(self, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        candidate = GatewaySettings(**self.settings.to_dict())
        for key in (
            "selected_venues",
            "disabled_pairs",
            "allow_bitget_mexc",
            "live_enabled",
            "market_slippage_pct",
            "min_warmup_minutes",
            "hl_book_mode",
            "hl_ws_orders",
            "max_daily_loss_usdt",
            "live_watch_sec",
            "paper_watch_sec",
            "scan_interval_sec",
            "alert_net_pct",
            "equities_only",
        ):
            if key in body and body[key] is not None:
                setattr(candidate, key, body[key])
        try:
            candidate.validate()
        except ConfigError as exc:
            return 400, {"error": str(exc)}

        plan = compute_pairs(
            candidate.selected_venues,
            candidate.disabled_pairs,
            allow_bitget_mexc=candidate.allow_bitget_mexc,
        )
        if not plan["active_pairs"] or len(plan["active_venues"]) < 2:
            return 400, {"error": "请至少保留 1 组启用的对冲配对（至少涉及 2 个平台）"}

        if candidate.live_enabled:
            ok, issues = validate_venue_credentials(
                plan["active_venues"],
                self.profiles.active_credentials,
                signer_lib_path=self.signer_lib,
            )
            if not ok:
                flat = "；".join(
                    f"{VENUE_BY_ID[g]['short'] if g in VENUE_BY_ID else g}：{'、'.join(es)}"
                    for g, es in issues.items()
                )
                return 400, {"error": f"开启实盘连接前，请先补齐或修正所选平台的 API 密钥：{flat}", "issues": issues}

        # 如果切换了实盘启用状态，需要明确确认（从纸面切实盘时可选 confirm="LIVE"）
        need_restart = candidate.to_dict() != self.settings.to_dict() or self.engine_state != "running"
        old_venues = set(self._pair_plan()["active_venues"])
        new_venues = set(plan["active_venues"])
        if self.settings.live_enabled and old_venues != new_venues:
            open_cnt = await self._count_live_open_positions()
            if open_cnt > 0:
                removed = sorted(old_venues - new_venues)
                if removed:
                    return 409, {
                        "error": f"当前还有 {open_cnt} 笔实盘持仓未平，不能移除正在使用的平台（{', '.join(removed)}）；请先平仓后再调整。"
                    }

        async with self._lock:
            if need_restart:
                await self._disable_auto_if_running()
            self.settings = candidate
            self.settings.save(self.settings_path)
            if need_restart:
                await self._stop_process()
                await self._launch_with_fallback()

        return 200, {
            "ok": True,
            "bootstrap": await self.bootstrap_payload(),
        }

    async def update_credentials(self, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        updates = body.get("credentials") or {}
        clear_fields = body.get("clear_fields") or []
        reconnect = bool(body.get("reconnect", True))
        if not isinstance(updates, dict) or not isinstance(clear_fields, list):
            return 400, {"error": "凭据参数格式错误"}

        # 暂存新凭据做预校验
        self.profiles.update_credentials(updates, clear_fields=clear_fields)
        self._log_line("* ", "已使用 AES-256-GCM 加密保存当前账号 API 凭据")

        plan = self._pair_plan()
        restarted = False
        if reconnect and (self.settings.live_enabled or "entropy_rebate_pct" in updates):
            async with self._lock:
                if self.settings.live_enabled:
                    ok, issues = validate_venue_credentials(
                        plan["active_venues"],
                        self.profiles.active_credentials,
                        signer_lib_path=self.signer_lib,
                    )
                    if not ok:
                        self.settings.live_enabled = False
                        self.settings.save(self.settings_path)
                        self.last_fallback_notice = "保存后所选平台凭据不完整，已自动切换为纸面/监控模式"
                await self._disable_auto_if_running()
                await self._stop_process()
                await self._launch_with_fallback()
                restarted = True

        return 200, {
            "ok": True,
            "restarted": restarted,
            "bootstrap": await self.bootstrap_payload(),
        }

    async def manage_profiles(self, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        action = str(body.get("action") or "").strip().lower()
        try:
            if action == "create":
                created = self.profiles.create(str(body.get("name") or ""))
                return 200, {"ok": True, "created": created, "bootstrap": await self.bootstrap_payload()}
            if action == "rename":
                self.profiles.rename(str(body.get("id") or ""), str(body.get("name") or ""))
                return 200, {"ok": True, "bootstrap": await self.bootstrap_payload()}
            if action == "delete":
                self.profiles.delete(str(body.get("id") or ""))
                return 200, {"ok": True, "bootstrap": await self.bootstrap_payload()}
            if action == "switch":
                if self.settings.live_enabled:
                    return 409, {"error": "实盘已连接状态下禁止切换账号，请先切回「纸面/监控模式」并确保空仓后再切账号"}
                self.profiles.switch(str(body.get("id") or ""))
                async with self._lock:
                    await self._disable_auto_if_running()
                    await self._stop_process()
                    await self._launch_with_fallback()
                return 200, {"ok": True, "bootstrap": await self.bootstrap_payload()}
            return 400, {"error": f"不支持的账号操作：{action}"}
        except ConfigError as exc:
            return 400, {"error": str(exc)}

    async def get_positions(
        self,
        mode: str,
        closed_page: int = 1,
        closed_per_page: int = 20,
        show_dismissed: bool = False,
    ) -> Tuple[int, Any]:
        mode_norm = "live" if mode == "live" else "paper"
        pos_task = self.proxy_get(
            "/api/positions",
            {
                "mode": mode_norm,
                "closed_page": closed_page,
                "closed_per_page": closed_per_page,
                "show_dismissed": "true" if show_dismissed else "false",
            },
            timeout_sec=15.0,
        )
        rnd_task = self.proxy_get("/api/trade/round", {"mode": mode_norm}, timeout_sec=10.0)
        (st_p, data_p), (st_r, data_r) = await asyncio.gather(pos_task, rnd_task)
        if st_p != 200:
            return st_p, data_p
        if isinstance(data_p, dict):
            data_p["round_info"] = data_r if st_r == 200 else None
        return 200, data_p

    async def get_accounts(self) -> Tuple[int, Any]:
        creds = masked_credentials_summary(
            self.profiles.active_credentials, signer_lib_path=self.signer_lib
        )
        if not self.settings.live_enabled:
            return 200, {
                "live_enabled": False,
                "accounts": [],
                "reconciliation": None,
                "credentials": creds,
            }
        st_l, live_data = await self.proxy_get("/api/trade/live/status", timeout_sec=25.0)
        if st_l != 200:
            return st_l, live_data
        if isinstance(live_data, dict):
            live_data["live_enabled"] = True
            live_data["credentials"] = creds
        return 200, live_data

    async def close_position(self, mode: str, position_id: str) -> Tuple[int, Any]:
        pid = str(position_id or "").strip()
        if not pid:
            return 400, {"error": "缺少仓位编号 position_id"}
        mode_norm = "live" if mode == "live" else "paper"
        payload: Dict[str, Any] = {"mode": mode_norm, "position_id": pid}
        if mode_norm == "live":
            payload["confirm"] = pid
        return await self.proxy_post("/api/trade/close", payload, timeout_sec=65.0)

    async def close_all_positions(self, mode: str) -> Tuple[int, Any]:
        mode_norm = "live" if mode == "live" else "paper"
        # 先关掉自动新开仓，防止边平边开
        await self._disable_auto_if_running()
        st, pos_data = await self.proxy_get(
            "/api/positions", {"mode": mode_norm, "closed_per_page": 1}, timeout_sec=15.0
        )
        if st != 200 or not isinstance(pos_data, dict):
            return st, pos_data if isinstance(pos_data, dict) else {"error": "读取持仓失败"}
        open_list = pos_data.get("open") or []
        if not open_list:
            return 200, {"ok": True, "closed": [], "message": "当前没有需要平仓的持仓"}
        results: List[Dict[str, Any]] = []
        for item in open_list:
            pid = str(item.get("id") or "")
            if not pid:
                continue
            cst, cdata = await self.close_position(mode_norm, pid)
            results.append(
                {
                    "id": pid,
                    "symbol": item.get("symbol"),
                    "ok": cst == 200 and not (isinstance(cdata, dict) and cdata.get("error")),
                    "error": cdata.get("error") if isinstance(cdata, dict) else f"HTTP {cst}",
                }
            )
        return 200, {"ok": True, "results": results}

    async def reconcile_and_monitor(self, mode: str) -> Tuple[int, Any]:
        mode_norm = "live" if mode == "live" else "paper"
        st_m, mon = await self.proxy_post("/api/trade/monitor", {"mode": mode_norm}, timeout_sec=65.0)
        live_status = None
        if mode_norm == "live" and self.settings.live_enabled:
            st_l, ls = await self.proxy_get("/api/trade/live/status", timeout_sec=25.0)
            if st_l == 200:
                live_status = ls
        return st_m, {"monitor": mon, "live_status": live_status}

    async def set_pause(self, paused: bool) -> Tuple[int, Any]:
        return await self.proxy_post("/api/trade/pause", {"paused": bool(paused)}, timeout_sec=10.0)

    async def export_data(self, kind: str) -> Tuple[int, bytes, str, str]:
        """返回 (status, content_bytes, content_type, filename)。"""
        if kind in ("live-ledger", "paper-ledger"):
            fname = "arb-live-ledger.jsonl" if kind == "live-ledger" else "arb-paper-ledger.jsonl"
            fpath = os.path.join(self.engine_dir, fname)
            if not os.path.isfile(fpath):
                return 200, b"", "application/x-ndjson; charset=utf-8", fname
            with open(fpath, "rb") as f:
                return 200, f.read(), "application/x-ndjson; charset=utf-8", fname
        if kind in ("trades-live.csv", "trades-paper.csv"):
            mode = "live" if "live" in kind else "paper"
            buf = io.StringIO()
            buf.write("\ufeff")
            writer = csv.writer(buf)
            writer.writerow(
                [
                    "仓位ID",
                    "合约",
                    "状态",
                    "做多平台",
                    "做空平台",
                    "开仓时间(北京)",
                    "平仓时间(北京)",
                    "名义金额(USDT)",
                    "价格盈亏(USDT)",
                    "手续费(USDT)",
                    "资金费(USDT)",
                    "净盈亏(USDT)",
                    "备注",
                ]
            )
            page = 1
            while page <= 50:
                st, data = await self.proxy_get(
                    "/api/positions",
                    {"mode": mode, "closed_page": page, "closed_per_page": 100, "show_dismissed": "true"},
                    timeout_sec=15.0,
                )
                if st != 200 or not isinstance(data, dict):
                    break
                rows = data.get("closed") or []
                if not rows:
                    break
                for r in rows:
                    bd = r.get("breakdown") or {}
                    long_leg = r.get("long") or {}
                    short_leg = r.get("short") or {}
                    notional = long_leg.get("notional_usdt") or short_leg.get("notional_usdt") or ""
                    price_pnl = r.get("realized_pnl_usdt")
                    fee = bd.get("total_fee_usdt") if isinstance(bd, dict) else r.get("fees_usdt")
                    funding_obj = r.get("funding") or {}
                    funding = funding_obj.get("total_usdt") if isinstance(funding_obj, dict) else ""
                    net = ""
                    try:
                        if price_pnl is not None:
                            net_val = float(price_pnl) - float(fee or 0) + float(funding or 0)
                            net = f"{net_val:.6f}"
                    except (TypeError, ValueError):
                        net = ""
                    writer.writerow(
                        [
                            r.get("id", ""),
                            r.get("symbol", ""),
                            r.get("status", ""),
                            long_leg.get("venue", "") or bd.get("long_venue", ""),
                            short_leg.get("venue", "") or bd.get("short_venue", ""),
                            _fmt_bj(r.get("opened_at")),
                            _fmt_bj(r.get("closed_at")),
                            notional,
                            "" if price_pnl is None else price_pnl,
                            "" if fee is None else fee,
                            "" if funding is None else funding,
                            net,
                            r.get("note") or "",
                        ]
                    )
                total = int(data.get("closed_total") or 0)
                if page * 100 >= total:
                    break
                page += 1
            return 200, buf.getvalue().encode("utf-8"), "text/csv; charset=utf-8", kind
        return 404, b'{"error":"not found"}', "application/json", "error.json"
