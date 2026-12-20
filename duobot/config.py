"""网关持久化配置与 AES-256-GCM 加密多账号凭据管理。"""
from __future__ import annotations

import os
import secrets
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from .config_io import load_json, save_json
from .vault import load_encrypted_json, save_encrypted_json
from .venues import (
    DEFAULT_CRED_VALUES,
    DEFAULT_SELECTED_VENUES,
    PUBLIC_CRED_FIELDS,
    SECRET_FIELDS,
    canonical_pair_id,
    normalize_selected_venues,
)

ALL_CRED_FIELDS = set(SECRET_FIELDS) | set(PUBLIC_CRED_FIELDS)


class ConfigError(Exception):
    """配置或参数不合法。"""


@dataclass
class GatewaySettings:
    selected_venues: List[str] = field(default_factory=lambda: list(DEFAULT_SELECTED_VENUES))
    disabled_pairs: List[str] = field(default_factory=list)
    allow_bitget_mexc: bool = False
    live_enabled: bool = False
    market_slippage_pct: float = 0.5
    min_warmup_minutes: int = 15
    hl_book_mode: str = "bbo"
    hl_ws_orders: bool = True
    max_daily_loss_usdt: float = 100.0
    live_watch_sec: int = 15
    paper_watch_sec: int = 15
    scan_interval_sec: int = 180
    alert_net_pct: float = 0.05
    equities_only: bool = False

    def validate(self) -> None:
        self.selected_venues = normalize_selected_venues(self.selected_venues)
        if len(self.selected_venues) < 2:
            raise ConfigError("至少需要勾选 2 个对冲平台")
        clean_disabled: List[str] = []
        seen = set()
        for raw in self.disabled_pairs or []:
            if ":" in str(raw):
                a, b = str(raw).strip().lower().split(":", 1)
                if a != b:
                    pid = canonical_pair_id(a, b)
                    if pid not in seen:
                        seen.add(pid)
                        clean_disabled.append(pid)
        self.disabled_pairs = clean_disabled
        self.allow_bitget_mexc = bool(self.allow_bitget_mexc)
        self.live_enabled = bool(self.live_enabled)
        try:
            self.market_slippage_pct = float(self.market_slippage_pct)
        except (TypeError, ValueError) as exc:
            raise ConfigError("平仓滑点保护必须是数字") from exc
        if not (0.01 <= self.market_slippage_pct <= 5.0):
            raise ConfigError("平仓滑点保护 (%) 必须在 0.01 ~ 5.0 之间")
        try:
            self.min_warmup_minutes = int(self.min_warmup_minutes)
        except (TypeError, ValueError) as exc:
            raise ConfigError("基差预热分钟数必须是整数") from exc
        if not (1 <= self.min_warmup_minutes <= 1440):
            raise ConfigError("基差预热分钟数必须在 1 ~ 1440 之间")
        if self.hl_book_mode not in ("bbo", "l2"):
            self.hl_book_mode = "bbo"
        self.hl_ws_orders = bool(self.hl_ws_orders)
        try:
            self.max_daily_loss_usdt = float(self.max_daily_loss_usdt)
        except (TypeError, ValueError) as exc:
            raise ConfigError("每日最大亏损熔断必须是数字") from exc
        if not (1.0 <= self.max_daily_loss_usdt <= 1_000_000.0):
            raise ConfigError("每日最大亏损熔断 (USDT) 必须在 1 ~ 1,000,000 之间")
        try:
            self.live_watch_sec = int(self.live_watch_sec)
        except (TypeError, ValueError):
            self.live_watch_sec = 15
        self.live_watch_sec = max(5, min(300, self.live_watch_sec))
        try:
            self.paper_watch_sec = int(self.paper_watch_sec)
        except (TypeError, ValueError):
            self.paper_watch_sec = 15
        self.paper_watch_sec = max(5, min(300, self.paper_watch_sec))
        try:
            self.scan_interval_sec = int(self.scan_interval_sec)
        except (TypeError, ValueError):
            self.scan_interval_sec = 180
        self.scan_interval_sec = max(60, min(600, self.scan_interval_sec))
        try:
            self.alert_net_pct = float(self.alert_net_pct)
        except (TypeError, ValueError):
            self.alert_net_pct = 0.05
        self.alert_net_pct = max(0.001, min(5.0, self.alert_net_pct))
        self.equities_only = bool(self.equities_only)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def load(cls, path: str) -> "GatewaySettings":
        raw = load_json(path)
        valid_keys = {f for f in cls.__dataclass_fields__}
        kwargs = {k: v for k, v in raw.items() if k in valid_keys}
        obj = cls(**kwargs)
        try:
            obj.validate()
        except ConfigError:
            obj = cls()
        return obj

    def save(self, path: str) -> None:
        self.validate()
        save_json(path, self.to_dict())


def _empty_creds() -> Dict[str, str]:
    out = {k: "" for k in ALL_CRED_FIELDS}
    out.update(DEFAULT_CRED_VALUES)
    return out


class ProfileBook:
    """AES-256-GCM 静态加密的多账号凭据保险库。"""

    def __init__(self, path: str):
        self.path = path
        self.active_id: str = "default"
        self.profiles: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        data = load_encrypted_json(self.path)
        raw_profiles = data.get("profiles")
        if isinstance(raw_profiles, dict) and raw_profiles:
            for pid, info in raw_profiles.items():
                if not isinstance(info, dict):
                    continue
                creds = _empty_creds()
                raw_c = info.get("credentials") if isinstance(info.get("credentials"), dict) else {}
                for k, v in raw_c.items():
                    if k in ALL_CRED_FIELDS and v is not None:
                        creds[k] = str(v).strip()
                self.profiles[str(pid)] = {
                    "id": str(pid),
                    "name": str(info.get("name") or pid).strip()[:40],
                    "credentials": creds,
                }
        if not self.profiles:
            self.profiles["default"] = {
                "id": "default",
                "name": "主账号",
                "credentials": _empty_creds(),
            }
        aid = str(data.get("active_id") or "")
        self.active_id = aid if aid in self.profiles else next(iter(self.profiles))
        if not os.path.isfile(self.path):
            self.save()

    def save(self) -> None:
        save_encrypted_json(
            self.path,
            {
                "active_id": self.active_id,
                "profiles": self.profiles,
            },
        )

    @property
    def active_profile(self) -> Dict[str, Any]:
        return self.profiles[self.active_id]

    @property
    def active_credentials(self) -> Dict[str, str]:
        return self.active_profile["credentials"]

    def all_secret_values(self) -> List[str]:
        vals: List[str] = []
        for p in self.profiles.values():
            creds = p.get("credentials") or {}
            for f in SECRET_FIELDS:
                v = str(creds.get(f) or "").strip()
                if len(v) >= 6:
                    vals.append(v)
        return vals

    def list_public(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for pid, p in self.profiles.items():
            creds = p.get("credentials") or {}
            has_any = any(bool(str(creds.get(f) or "").strip()) for f in SECRET_FIELDS)
            out.append(
                {
                    "id": pid,
                    "name": p["name"],
                    "active": pid == self.active_id,
                    "has_credentials": has_any,
                }
            )
        return out

    def create(self, name: str) -> Dict[str, Any]:
        clean = str(name or "").strip()[:40]
        if not clean:
            raise ConfigError("账号名称不能为空")
        if len(self.profiles) >= 20:
            raise ConfigError("最多保存 20 套账号配置")
        pid = "acc_" + secrets.token_hex(4)
        self.profiles[pid] = {
            "id": pid,
            "name": clean,
            "credentials": _empty_creds(),
        }
        self.save()
        return {"id": pid, "name": clean}

    def rename(self, pid: str, name: str) -> None:
        if pid not in self.profiles:
            raise ConfigError("找不到这个账号配置")
        clean = str(name or "").strip()[:40]
        if not clean:
            raise ConfigError("账号名称不能为空")
        self.profiles[pid]["name"] = clean
        self.save()

    def switch(self, pid: str) -> None:
        if pid not in self.profiles:
            raise ConfigError("找不到这个账号配置")
        self.active_id = pid
        self.save()

    def delete(self, pid: str) -> None:
        if pid not in self.profiles:
            raise ConfigError("找不到这个账号配置")
        if pid == self.active_id:
            raise ConfigError("不能删除当前正在使用的账号，请先切换到其他账号")
        if len(self.profiles) <= 1:
            raise ConfigError("至少保留一套账号配置")
        del self.profiles[pid]
        self.save()

    def update_credentials(self, updates: Dict[str, Any], clear_fields: Optional[List[str]] = None) -> None:
        """只更新显式传入非空的敏感字段（避免空输入框误覆盖已存私钥）；要清除需显式放在 clear_fields。"""
        creds = self.active_credentials
        for field_name in clear_fields or []:
            if field_name in ALL_CRED_FIELDS:
                creds[field_name] = DEFAULT_CRED_VALUES.get(field_name, "")
        for key, value in (updates or {}).items():
            if key not in ALL_CRED_FIELDS:
                continue
            text = "" if value is None else str(value).strip()
            if key in SECRET_FIELDS:
                if text:
                    creds[key] = text
            else:
                if key in DEFAULT_CRED_VALUES and not text:
                    creds[key] = DEFAULT_CRED_VALUES[key]
                else:
                    creds[key] = text
        self.save()
