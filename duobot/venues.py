"""11 大可选对冲平台元数据、打勾配对生成器、凭据校验与日志脱敏。"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Tuple

# 与 Rust `crates/web/src/rh_spread/pairs.rs` 中的 ORDER 严格保持一致（定死左右顺序，保证历史基差符号不变）
VENUE_ORDER: List[str] = [
    "arcus",
    "hyperliquid",
    "hyperliquid-xyz",
    "hyperliquid-io",
    "lighter-rh",
    "binance",
    "lighter",
    "gate",
    "bitget",
    "mexc",
    "aster",
]

VENUE_ORDER_INDEX: Dict[str, int] = {v: i for i, v in enumerate(VENUE_ORDER)}

# 默认勾选的两个对冲平台
DEFAULT_SELECTED_VENUES: List[str] = ["lighter-rh", "hyperliquid-io"]

# 凭据分组：hyperliquid / hyperliquid-xyz / hyperliquid-io 共用一组 HL 钱包凭据
VENUES_META: List[Dict[str, Any]] = [
    {
        "id": "lighter-rh",
        "name": "Lighter RH",
        "short": "Lighter RH",
        "group": "main",
        "badge": "0 手续费",
        "desc": "Robinhood Chain 部署，USDG 保证金，0 费率 + 27ms 成交推送",
        "cred_group": "lighter-rh",
        "default_checked": True,
    },
    {
        "id": "hyperliquid-io",
        "name": "Entropy (HL-io)",
        "short": "Entropy",
        "group": "main",
        "badge": "1折 Growth + 返佣",
        "desc": "美股 / Pre-IPO 永续，支持 bbo 极速盘口与 WS 下单",
        "cred_group": "hyperliquid",
        "default_checked": True,
    },
    {
        "id": "hyperliquid-xyz",
        "name": "trade.xyz (HL-xyz)",
        "short": "HL-xyz",
        "group": "main",
        "badge": "美股 1折 · 共用 HL 密钥",
        "desc": "HL HIP-3 主力美股/商品/外汇子所，与 Entropy 共用钱包私钥",
        "cred_group": "hyperliquid",
        "default_checked": False,
    },
    {
        "id": "lighter",
        "name": "Lighter 主网",
        "short": "Lighter",
        "group": "main",
        "badge": "0 手续费",
        "desc": "Lighter 主网永续（chain 304），USDC 保证金，0 费率极速推送",
        "cred_group": "lighter",
        "default_checked": False,
    },
    {
        "id": "arcus",
        "name": "Arcus",
        "short": "Arcus",
        "group": "main",
        "badge": "RH 链 USDG",
        "desc": "Robinhood Chain 订单簿永续 DEX，吃单 0.0225%，需白名单",
        "cred_group": "arcus",
        "default_checked": False,
    },
    {
        "id": "binance",
        "name": "Binance（币安）",
        "short": "币安",
        "group": "main",
        "badge": "TradFi 美股 · 可挂单",
        "desc": "U 本位 TradFi 美股/商品永续，吃单 0.04% / Post-Only 挂单 0%",
        "cred_group": "binance",
        "default_checked": False,
    },
    {
        "id": "bitget",
        "name": "Bitget",
        "short": "Bitget",
        "group": "main",
        "badge": "含美股合约",
        "desc": "支持 UTA 统一账户或经典合约，美股休市自动停开平",
        "cred_group": "bitget",
        "default_checked": False,
    },
    {
        "id": "mexc",
        "name": "MEXC（抹茶）",
        "short": "MEXC",
        "group": "main",
        "badge": "含 TradFi 美股",
        "desc": "美股板块自动映射（如 NVIDIA_USDT → NVDA），周末也可交易",
        "cred_group": "mexc",
        "default_checked": False,
    },
    {
        "id": "hyperliquid",
        "name": "Hyperliquid 主站",
        "short": "HL 主站",
        "group": "extra",
        "badge": "共用 HL 密钥 · 费率较高",
        "desc": "主网加密永续（吃单 0.045%），默认费率偏高，按需手动勾选",
        "cred_group": "hyperliquid",
        "default_checked": False,
    },
    {
        "id": "gate",
        "name": "Gate.io",
        "short": "Gate",
        "group": "extra",
        "badge": "扩展平台",
        "desc": "永续合约，按需显式勾选启用（张数自动按乘数换算）",
        "cred_group": "gate",
        "default_checked": False,
    },
    {
        "id": "aster",
        "name": "Aster DEX",
        "short": "Aster",
        "group": "extra",
        "badge": "扩展平台",
        "desc": "链上永续 DEX，按需显式勾选启用",
        "cred_group": "aster",
        "default_checked": False,
    },
]

VENUE_BY_ID: Dict[str, Dict[str, Any]] = {v["id"]: v for v in VENUES_META}

# 全部支持存储的凭据字段（含公开字段与敏感字段）
SECRET_FIELDS: List[str] = [
    "hl_private_key",
    "lighter_rh_private_key",
    "lighter_private_key",
    "arcus_private_key",
    "binance_api_key",
    "binance_api_secret",
    "bitget_api_key",
    "bitget_api_secret",
    "bitget_passphrase",
    "mexc_api_key",
    "mexc_api_secret",
    "gate_api_key",
    "gate_api_secret",
    "aster_private_key",
    "telegram_bot_token",
]

PUBLIC_CRED_FIELDS: List[str] = [
    "hl_account_address",
    "entropy_rebate_pct",
    "lighter_rh_account_index",
    "lighter_rh_api_key_index",
    "lighter_account_index",
    "lighter_api_key_index",
    "arcus_address",
    "arcus_account_index",
    "binance_account",
    "bitget_account",
    "aster_user",
    "aster_signer",
    "telegram_chat_id",
]

CRED_GROUP_FIELDS: Dict[str, Dict[str, List[str]]] = {
    "hyperliquid": {
        "secret": ["hl_private_key"],
        "public": ["hl_account_address", "entropy_rebate_pct"],
    },
    "lighter-rh": {
        "secret": ["lighter_rh_private_key"],
        "public": ["lighter_rh_account_index", "lighter_rh_api_key_index"],
    },
    "lighter": {
        "secret": ["lighter_private_key"],
        "public": ["lighter_account_index", "lighter_api_key_index"],
    },
    "arcus": {
        "secret": ["arcus_private_key"],
        "public": ["arcus_address", "arcus_account_index"],
    },
    "binance": {
        "secret": ["binance_api_key", "binance_api_secret"],
        "public": ["binance_account"],
    },
    "bitget": {
        "secret": ["bitget_api_key", "bitget_api_secret", "bitget_passphrase"],
        "public": ["bitget_account"],
    },
    "mexc": {
        "secret": ["mexc_api_key", "mexc_api_secret"],
        "public": [],
    },
    "gate": {
        "secret": ["gate_api_key", "gate_api_secret"],
        "public": [],
    },
    "aster": {
        "secret": ["aster_private_key"],
        "public": ["aster_user", "aster_signer"],
    },
    "telegram": {
        "secret": ["telegram_bot_token"],
        "public": ["telegram_chat_id"],
    },
}

DEFAULT_CRED_VALUES: Dict[str, str] = {
    "entropy_rebate_pct": "0",
    "arcus_account_index": "0",
    "binance_account": "futures",
    "bitget_account": "uta",
}

_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")
_LONG_HEX_RE = re.compile(r"(?:0x)?[0-9a-fA-F]{48,}")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)


def is_hex(value: str, byte_len: int) -> bool:
    raw = str(value or "").strip()
    if raw.lower().startswith("0x"):
        raw = raw[2:]
    return len(raw) == byte_len * 2 and bool(_HEX_RE.match(raw))


def is_nonempty_hex(value: str, min_bytes: int = 16) -> bool:
    raw = str(value or "").strip()
    if raw.lower().startswith("0x"):
        raw = raw[2:]
    return len(raw) >= min_bytes * 2 and len(raw) % 2 == 0 and bool(_HEX_RE.match(raw))


def parse_entropy_rebate_env(pct_raw: Any) -> str:
    """将用户直观填写的 Entropy 总手续费返还百分比（0~100%）换算为 ARB_ENTROPY_SELF_REBATE（0~2）。"""
    text = str(pct_raw if pct_raw is not None else "0").strip()
    if not text:
        return "0"
    try:
        pct = float(text)
    except ValueError:
        return "0"
    val = min(2.0, max(0.0, pct * 2.0 / 100.0))
    if val == 0.0:
        return "0"
    return f"{val:.4f}".rstrip("0").rstrip(".")


def normalize_selected_venues(selected: List[str]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for raw in selected or []:
        vid = str(raw).strip().lower()
        if vid in VENUE_BY_ID and vid not in seen:
            seen.add(vid)
            ordered.append(vid)
    ordered.sort(key=lambda v: VENUE_ORDER_INDEX[v])
    return ordered


def canonical_pair_id(a: str, b: str) -> str:
    if VENUE_ORDER_INDEX.get(a, 999) <= VENUE_ORDER_INDEX.get(b, 999):
        return f"{a}:{b}"
    return f"{b}:{a}"


def compute_pairs(
    selected_venues: List[str],
    disabled_pairs: Optional[List[str]] = None,
    allow_bitget_mexc: bool = False,
) -> Dict[str, Any]:
    """根据勾选的平台列表生成两两候选配对与最终激活配对。"""
    venues = normalize_selected_venues(selected_venues)
    disabled_norm = set()
    for raw in disabled_pairs or []:
        if ":" in str(raw):
            pa, pb = str(raw).strip().lower().split(":", 1)
            if pa in VENUE_BY_ID and pb in VENUE_BY_ID and pa != pb:
                disabled_norm.add(canonical_pair_id(pa, pb))

    candidate_pairs: List[Dict[str, Any]] = []
    active_pairs: List[str] = []
    active_venue_set = set()

    for i, va in enumerate(venues):
        for vb in venues[i + 1 :]:
            pid = f"{va}:{vb}"
            is_bitget_mexc = (va, vb) == ("bitget", "mexc") or (va, vb) == ("mexc", "bitget")
            # bitget:mexc 默认不自动开启，避免 Bitget 订阅过多合约断连；显式勾选 allow_bitget_mexc 或未禁用时按规则处理
            if is_bitget_mexc and not allow_bitget_mexc:
                enabled = False
                note = "费率偏高且重合币种极多（默认关闭，可手动开启）"
            else:
                enabled = pid not in disabled_norm
                note = ""
            candidate_pairs.append(
                {
                    "id": pid,
                    "a": va,
                    "b": vb,
                    "label": f"{VENUE_BY_ID[va]['short']} ↔ {VENUE_BY_ID[vb]['short']}",
                    "enabled": enabled,
                    "recommended": not is_bitget_mexc,
                    "note": note,
                }
            )
            if enabled:
                active_pairs.append(pid)
                active_venue_set.add(va)
                active_venue_set.add(vb)

    active_venues = sorted(active_venue_set, key=lambda v: VENUE_ORDER_INDEX[v])
    return {
        "selected_venues": venues,
        "candidate_pairs": candidate_pairs,
        "active_pairs": active_pairs,
        "active_venues": active_venues,
    }


def _parse_int(raw: Any) -> Optional[int]:
    text = str(raw if raw is not None else "").strip()
    if not text:
        return None
    try:
        return int(text, 10)
    except ValueError:
        return None


def required_cred_groups(venues: List[str]) -> List[str]:
    groups: List[str] = []
    seen = set()
    for vid in normalize_selected_venues(venues):
        meta = VENUE_BY_ID.get(vid)
        if not meta:
            continue
        cg = meta["cred_group"]
        if cg not in seen:
            seen.add(cg)
            groups.append(cg)
    return groups


def _val(creds: Dict[str, Any], key: str) -> str:
    v = creds.get(key)
    if v is None:
        return DEFAULT_CRED_VALUES.get(key, "")
    return str(v).strip()


def validate_cred_group(group: str, creds: Dict[str, Any], signer_lib_path: str = "") -> List[str]:
    """校验单个凭据组的离线格式，绝不在报错中输出私钥或密钥本身。"""
    errs: List[str] = []
    if group == "hyperliquid":
        addr = _val(creds, "hl_account_address")
        pk = _val(creds, "hl_private_key")
        if not is_hex(addr, 20):
            errs.append("Hyperliquid / Entropy 钱包地址应为 0x 开头的 40 位十六进制地址")
        if not is_hex(pk, 32):
            errs.append("Hyperliquid / Entropy API 私钥应为 64 位十六进制私钥")
        rebate_raw = _val(creds, "entropy_rebate_pct")
        try:
            r = float(rebate_raw) if rebate_raw else 0.0
            if not (0.0 <= r <= 100.0):
                errs.append("Entropy 总手续费返还比例必须在 0 ~ 100 之间")
        except ValueError:
            errs.append("Entropy 总手续费返还比例必须是数字")
    elif group == "lighter-rh":
        acc = _parse_int(_val(creds, "lighter_rh_account_index"))
        key_idx = _parse_int(_val(creds, "lighter_rh_api_key_index"))
        pk = _val(creds, "lighter_rh_private_key")
        if acc is None or acc < 1:
            errs.append("Lighter RH Account Index 应为正整数（≥ 1）")
        if key_idx is None or not (0 <= key_idx <= 254):
            errs.append("Lighter RH API Key Index 应为 0 ~ 254 的整数（建议 4 ~ 156）")
        if not is_nonempty_hex(pk, 16):
            errs.append("Lighter RH API 私钥应为有效的十六进制私钥")
        if signer_lib_path and not os.path.isfile(signer_lib_path):
            errs.append("Lighter 官方签名库文件不存在（请检查 lib/lighter-signer-linux-amd64.so）")
    elif group == "lighter":
        acc = _parse_int(_val(creds, "lighter_account_index"))
        key_idx = _parse_int(_val(creds, "lighter_api_key_index"))
        pk = _val(creds, "lighter_private_key")
        if acc is None or acc < 1:
            errs.append("Lighter 主网 Account Index 应为正整数（≥ 1）")
        if key_idx is None or not (0 <= key_idx <= 254):
            errs.append("Lighter 主网 API Key Index 应为 0 ~ 254 的整数（建议 4 ~ 156）")
        if not is_nonempty_hex(pk, 16):
            errs.append("Lighter 主网 API 私钥应为有效的十六进制私钥")
        if signer_lib_path and not os.path.isfile(signer_lib_path):
            errs.append("Lighter 官方签名库文件不存在（请检查 lib/lighter-signer-linux-amd64.so）")
    elif group == "arcus":
        addr = _val(creds, "arcus_address")
        acc = _parse_int(_val(creds, "arcus_account_index"))
        pk = _val(creds, "arcus_private_key")
        if not is_hex(addr, 20):
            errs.append("Arcus 钱包地址应为 0x 开头的 40 位十六进制地址")
        if acc is None or not (0 <= acc <= 9):
            errs.append("Arcus Account Index 应为 0 ~ 9 的整数")
        if not is_hex(pk, 32):
            errs.append("Arcus API Signing Key 应为 64 位十六进制私钥")
    elif group == "binance":
        if not _val(creds, "binance_api_key"):
            errs.append("缺少 Binance API Key")
        if not _val(creds, "binance_api_secret"):
            errs.append("缺少 Binance API Secret")
        if _val(creds, "binance_account") not in ("futures", "unified"):
            errs.append("Binance 账户类型只能是 futures 或 unified")
    elif group == "bitget":
        if not _val(creds, "bitget_api_key"):
            errs.append("缺少 Bitget API Key")
        if not _val(creds, "bitget_api_secret"):
            errs.append("缺少 Bitget API Secret")
        if not _val(creds, "bitget_passphrase"):
            errs.append("缺少 Bitget Passphrase")
        if _val(creds, "bitget_account") not in ("uta", "classic"):
            errs.append("Bitget 账户类型只能是 uta 或 classic")
    elif group == "mexc":
        if not _val(creds, "mexc_api_key"):
            errs.append("缺少 MEXC API Key")
        if not _val(creds, "mexc_api_secret"):
            errs.append("缺少 MEXC API Secret")
    elif group == "gate":
        if not _val(creds, "gate_api_key"):
            errs.append("缺少 Gate API Key")
        if not _val(creds, "gate_api_secret"):
            errs.append("缺少 Gate API Secret")
    elif group == "aster":
        if not _val(creds, "aster_user"):
            errs.append("缺少 Aster User 地址")
        if not _val(creds, "aster_signer"):
            errs.append("缺少 Aster Signer 地址")
        if not is_hex(_val(creds, "aster_private_key"), 32):
            errs.append("Aster Signer 私钥应为 64 位十六进制私钥")
    return errs


def validate_venue_credentials(
    venues: List[str],
    creds: Dict[str, Any],
    signer_lib_path: str = "",
) -> Tuple[bool, Dict[str, List[str]]]:
    """校验给定平台集合所需的全部凭据，包含 Lighter 主网/RH 全局签名表冲突检查。"""
    groups = required_cred_groups(venues)
    issues: Dict[str, List[str]] = {}
    for g in groups:
        g_errs = validate_cred_group(g, creds, signer_lib_path=signer_lib_path)
        if g_errs:
            issues[g] = g_errs

    # lighter-go v1.0.10 C 库注册表按 (account_index, api_key_index) 索引而非按链隔离
    if "lighter-rh" in groups and "lighter" in groups:
        rh_acc = _parse_int(_val(creds, "lighter_rh_account_index"))
        rh_key = _parse_int(_val(creds, "lighter_rh_api_key_index"))
        mn_acc = _parse_int(_val(creds, "lighter_account_index"))
        mn_key = _parse_int(_val(creds, "lighter_api_key_index"))
        if (
            rh_acc is not None
            and rh_key is not None
            and mn_acc is not None
            and mn_key is not None
            and (rh_acc, rh_key) == (mn_acc, mn_key)
        ):
            msg = (
                "Lighter 主网与 Lighter RH 同时勾选时，不能使用完全相同的 "
                "(Account Index, API Key Index)，否则签名库会冲突；请把其中一边的 API Key Index 改成不同的数字"
            )
            issues.setdefault("lighter", []).append(msg)
            issues.setdefault("lighter-rh", []).append(msg)

    return (len(issues) == 0, issues)


def build_venue_env(
    active_venues: List[str],
    creds: Dict[str, Any],
    signer_lib_path: str,
    live_enabled: bool,
) -> Dict[str, str]:
    """构造仅存在于内存中的子进程环境变量（磁盘绝不落明文 .env）。"""
    env: Dict[str, str] = {}
    # Entropy 返佣比例在监控（纸面/实盘）模式下都生效，确保价差表与触发门槛准确扣减返佣
    rebate_str = parse_entropy_rebate_env(_val(creds, "entropy_rebate_pct"))
    env["ARB_ENTROPY_SELF_REBATE"] = rebate_str

    if not live_enabled:
        return env

    groups = required_cred_groups(active_venues)
    if "hyperliquid" in groups:
        env["ARB_HL_PRIVATE_KEY"] = _val(creds, "hl_private_key")
        env["ARB_HL_ACCOUNT_ADDRESS"] = _val(creds, "hl_account_address")
    if "lighter-rh" in groups:
        env["ARB_LIGHTER_RH_ACCOUNT_INDEX"] = _val(creds, "lighter_rh_account_index")
        env["ARB_LIGHTER_RH_API_KEY_INDEX"] = _val(creds, "lighter_rh_api_key_index")
        env["ARB_LIGHTER_RH_API_PRIVATE_KEY"] = _val(creds, "lighter_rh_private_key")
        env["ARB_LIGHTER_SIGNER_LIB"] = signer_lib_path
    if "lighter" in groups:
        env["ARB_LIGHTER_ACCOUNT_INDEX"] = _val(creds, "lighter_account_index")
        env["ARB_LIGHTER_API_KEY_INDEX"] = _val(creds, "lighter_api_key_index")
        env["ARB_LIGHTER_API_PRIVATE_KEY"] = _val(creds, "lighter_private_key")
        env["ARB_LIGHTER_SIGNER_LIB"] = signer_lib_path
    if "arcus" in groups:
        env["ARB_ARCUS_ADDRESS"] = _val(creds, "arcus_address")
        env["ARB_ARCUS_ACCOUNT_INDEX"] = _val(creds, "arcus_account_index")
        env["ARB_ARCUS_API_PRIVATE_KEY"] = _val(creds, "arcus_private_key")
    if "binance" in groups:
        env["ARB_BINANCE_API_KEY"] = _val(creds, "binance_api_key")
        env["ARB_BINANCE_API_SECRET"] = _val(creds, "binance_api_secret")
        env["ARB_BINANCE_ACCOUNT"] = _val(creds, "binance_account") or "futures"
    if "bitget" in groups:
        env["ARB_BITGET_API_KEY"] = _val(creds, "bitget_api_key")
        env["ARB_BITGET_API_SECRET"] = _val(creds, "bitget_api_secret")
        env["ARB_BITGET_PASSPHRASE"] = _val(creds, "bitget_passphrase")
        env["ARB_BITGET_ACCOUNT"] = _val(creds, "bitget_account") or "uta"
    if "mexc" in groups:
        env["ARB_MEXC_API_KEY"] = _val(creds, "mexc_api_key")
        env["ARB_MEXC_API_SECRET"] = _val(creds, "mexc_api_secret")
    if "gate" in groups:
        env["ARB_GATE_API_KEY"] = _val(creds, "gate_api_key")
        env["ARB_GATE_API_SECRET"] = _val(creds, "gate_api_secret")
    if "aster" in groups:
        env["ARB_ASTER_USER"] = _val(creds, "aster_user")
        env["ARB_ASTER_SIGNER"] = _val(creds, "aster_signer")
        env["ARB_ASTER_SIGNER_PRIVATE_KEY"] = _val(creds, "aster_private_key")

    tg_token = _val(creds, "telegram_bot_token")
    tg_chat = _val(creds, "telegram_chat_id")
    if tg_token and tg_chat:
        env["ARB_ALERT_TELEGRAM_TOKEN"] = tg_token
        env["ARB_ALERT_TELEGRAM_CHAT"] = tg_chat

    return env


def _mask_addr(addr: str) -> str:
    raw = str(addr or "").strip()
    if len(raw) <= 10:
        return raw
    return f"{raw[:6]}…{raw[-4:]}"


def masked_credentials_summary(creds: Dict[str, Any], signer_lib_path: str = "") -> Dict[str, Any]:
    """返回给前端的脱敏凭据状态：不含任何私钥、API Secret 或 Passphrase 字符及长度。"""
    groups: Dict[str, Dict[str, Any]] = {}
    for cg, spec in CRED_GROUP_FIELDS.items():
        secret_set = {f: bool(_val(creds, f)) for f in spec["secret"]}
        public_vals: Dict[str, str] = {}
        for f in spec["public"]:
            v = _val(creds, f)
            if f in ("hl_account_address", "arcus_address", "aster_user", "aster_signer") and v:
                public_vals[f] = v
                public_vals[f"{f}_masked"] = _mask_addr(v)
            else:
                public_vals[f] = v
        errs = validate_cred_group(cg, creds, signer_lib_path=signer_lib_path) if cg != "telegram" else []
        ready = (len(errs) == 0) if cg != "telegram" else (
            bool(_val(creds, "telegram_bot_token")) and bool(_val(creds, "telegram_chat_id"))
        )
        groups[cg] = {
            "ready": ready,
            "configured": any(secret_set.values()),
            "secrets_set": secret_set,
            "public": public_vals,
            "issues": errs if any(secret_set.values()) or any(_val(creds, f) for f in spec["public"] if f not in DEFAULT_CRED_VALUES) else [],
        }

    # Lighter 双边冲突提示
    if groups.get("lighter-rh", {}).get("ready") and groups.get("lighter", {}).get("ready"):
        rh_acc = _parse_int(_val(creds, "lighter_rh_account_index"))
        rh_key = _parse_int(_val(creds, "lighter_rh_api_key_index"))
        mn_acc = _parse_int(_val(creds, "lighter_account_index"))
        mn_key = _parse_int(_val(creds, "lighter_api_key_index"))
        if (rh_acc, rh_key) == (mn_acc, mn_key):
            msg = "Lighter 主网与 Lighter RH 不能共用相同的 (Account Index, API Key Index)"
            groups["lighter-rh"]["ready"] = False
            groups["lighter-rh"]["issues"].append(msg)
            groups["lighter"]["ready"] = False
            groups["lighter"]["issues"].append(msg)

    return groups


def redact(text: str, extra_secrets: Optional[List[str]] = None) -> str:
    """脱敏日志或异常文本中的敏感字符串、Bearer 令牌与长十六进制串。"""
    out = str(text or "")
    for s in extra_secrets or []:
        sv = str(s or "").strip()
        if len(sv) >= 6:
            out = out.replace(sv, "[已脱敏]")
    out = _BEARER_RE.sub(r"\1[已脱敏]", out)
    out = _LONG_HEX_RE.sub("[已脱敏HEX]", out)
    return out
