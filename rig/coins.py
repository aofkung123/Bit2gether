"""เหรียญที่เลือกรับได้

ทุกเหรียญขุดด้วย CPU อัลกอริทึม RandomX เหมือนกัน ต่างกันที่ pool:
- XMR  → MoneroOcean (ได้ Monero ตรง ๆ ไม่หักค่าธรรมเนียม pool)
- อื่น ๆ → unMineable (pool ขุด RandomX แล้วจ่ายเป็นเหรียญที่เลือก หักค่าธรรมเนียม ~1%)
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (helloBit rig)"}
UNMINEABLE_API = "https://api.unminable.com/v4"

# code: (ชื่อ, เครือข่ายที่ใช้รับ, CoinGecko id, สี, ทศนิยมที่แสดง)
COINS: dict[str, dict] = {
    "XMR":  {"name": "Monero",       "network": "Monero",            "cg": "monero",                  "color": "#ff7a1a", "dp": 6, "via": "moneroocean"},
    "USDT": {"name": "Tether USDT",  "network": "TRC20 (Tron)",       "cg": "tether",                  "color": "#26a17b", "dp": 4, "via": "unmineable"},
    "BTC":  {"name": "Bitcoin",      "network": "Bitcoin",            "cg": "bitcoin",                 "color": "#f7931a", "dp": 8, "via": "unmineable"},
    "ETH":  {"name": "Ethereum",     "network": "Ethereum (ERC20)",   "cg": "ethereum",                "color": "#8c8cf0", "dp": 6, "via": "unmineable"},
    "DOGE": {"name": "Dogecoin",     "network": "Dogecoin",           "cg": "dogecoin",                "color": "#c2a633", "dp": 2, "via": "unmineable"},
    "TRX":  {"name": "TRON",         "network": "Tron",               "cg": "tron",                    "color": "#ff2a3a", "dp": 2, "via": "unmineable"},
    "LTC":  {"name": "Litecoin",     "network": "Litecoin",           "cg": "litecoin",                "color": "#a6b8d4", "dp": 6, "via": "unmineable"},
    "SOL":  {"name": "Solana",       "network": "Solana",             "cg": "solana",                  "color": "#9945ff", "dp": 5, "via": "unmineable"},
    "BNB":  {"name": "BNB",          "network": "BNB Smart Chain",    "cg": "binancecoin",             "color": "#f3ba2f", "dp": 5, "via": "unmineable"},
    "ADA":  {"name": "Cardano",      "network": "Cardano",            "cg": "cardano",                 "color": "#3c6fe0", "dp": 2, "via": "unmineable"},
    "SHIB": {"name": "Shiba Inu",    "network": "Ethereum (ERC20)",   "cg": "shiba-inu",               "color": "#f2a900", "dp": 0, "via": "unmineable"},
    "BCH":  {"name": "Bitcoin Cash", "network": "Bitcoin Cash",       "cg": "bitcoin-cash",            "color": "#8dc351", "dp": 6, "via": "unmineable"},
    "POL":  {"name": "POL (Polygon)", "network": "Polygon",           "cg": "polygon-ecosystem-token", "color": "#8247e5", "dp": 3, "via": "unmineable"},
}

# รูปแบบ address สำรอง (ใช้ถ้าดึงจาก unMineable ไม่ได้)
FALLBACK_REGEX = {
    "XMR": r"^[48][1-9A-HJ-NP-Za-km-z]{94}$",
    "USDT": r"^T[1-9A-HJ-NP-Za-km-z]{33}$",
    "TRX": r"^T[1-9A-HJ-NP-Za-km-z]{33}$",
    "BTC": r"^([13][a-km-zA-HJ-NP-Z1-9]{25,34}|bc1[02-9ac-hj-np-z]{11,71})$",
    "ETH": r"^0x[0-9A-Fa-f]{40}$", "BNB": r"^0x[0-9A-Fa-f]{40}$", "SHIB": r"^0x[0-9A-Fa-f]{40}$", "POL": r"^0x[0-9A-Fa-f]{40}$",
    "DOGE": r"^(D|A|9)[a-km-zA-HJ-NP-Z1-9]{33,34}$",
    "LTC": r"^((L|M|3)[A-Za-z0-9]{33}|ltc1[0-9A-Za-z]{39,59})$",
    "SOL": r"^[1-9A-HJ-NP-Za-km-z]{32,44}$",
    "ADA": r"^addr1[0-9a-z]{53,}$",
    "BCH": r"^([13][a-km-zA-HJ-NP-Z1-9]{25,34}|(bitcoincash:)?[qp][0-9a-z]{41})$",
}

_lock = threading.Lock()
_info: dict[str, tuple[float, dict]] = {}


def _get_json(url: str, timeout: float = 15):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return json.loads(r.read().decode())


def info(code: str) -> dict:
    """รายละเอียดเหรียญจาก unMineable (ยอดถอนขั้นต่ำ, รูปแบบ address) เก็บไว้ 1 ชั่วโมง"""
    code = code.upper()
    base = dict(COINS.get(code, {}), code=code)
    if code == "XMR":
        return dict(base, threshold=None, fee=0.0, regex=FALLBACK_REGEX["XMR"])
    with _lock:
        hit = _info.get(code)
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
    out = dict(base, threshold=None, fee=0.01, regex=FALLBACK_REGEX.get(code))
    try:
        d = _get_json(f"{UNMINEABLE_API}/coin/{code}")["data"]
        chain = next((c for c in d.get("chains", []) if c.get("is_default")), None) or {}
        out["threshold"] = float(chain.get("payment_threshold") or d.get("payment_threshold") or 0) or None
        out["regex"] = chain.get("regex") or d.get("regex") or out["regex"]
        out["enabled"] = bool(d.get("payment_enabled", True))
    except Exception:
        pass
    with _lock:
        _info[code] = (time.time(), out)
    return out


def validate_address(code: str, address: str) -> str | None:
    """คืนข้อความผิดพลาด หรือ None ถ้า address ใช้ได้"""
    code = (code or "").upper()
    if code not in COINS:
        return f"ไม่รองรับเหรียญ {code}"
    address = (address or "").strip()
    if not address:
        return "กรุณาใส่ address"
    rx = info(code).get("regex") or FALLBACK_REGEX.get(code)
    try:
        ok = re.search(rx, address) is not None
    except re.error:
        ok = re.search(FALLBACK_REGEX.get(code, r".+"), address) is not None
    if not ok:
        return f"address ไม่ตรงรูปแบบของ {code} ({COINS[code]['network']})"
    return None


def catalog() -> list[dict]:
    """รายการเหรียญสำหรับหน้าเว็บ"""
    return [{"code": c, **{k: v for k, v in m.items()}} for c, m in COINS.items()]
