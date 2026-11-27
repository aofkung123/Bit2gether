"""ข้อมูลจากภายนอก: สถิติของ address ที่ MoneroOcean และราคา/ข้อมูลเครือข่ายของ Monero

ทุกอย่างเก็บไว้ชั่วคราว (pool 60 วินาที, ราคา 5 นาที) เพื่อไม่ยิง API ถี่เกินไป
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (helloBit rig)"}
ATOMIC = 1e12  # 1 XMR = 10^12 piconero
POOL_API = "https://api.moneroocean.stream"

_cache: dict[str, tuple[float, object]] = {}
_lock = threading.Lock()


def _get_json(url: str, timeout: float = 15):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return json.loads(r.read().decode())


def _cached(key: str, ttl: float, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    try:
        val = fn()
    except Exception as e:  # ใช้ค่าเก่าถ้ามี
        if hit:
            return hit[1]
        return {"error": str(e)}
    with _lock:
        _cache[key] = (time.time(), val)
    return val


def pool_stats(address: str) -> dict:
    """ยอดค้างจ่าย, ยอดที่จ่ายแล้ว, ยอดถอนขั้นต่ำ, สถิติแยกตามเครื่อง"""
    if not address:
        return {}

    def fetch():
        st = _get_json(f"{POOL_API}/miner/{address}/stats")
        workers = _get_json(f"{POOL_API}/miner/{address}/stats/allWorkers")
        user = _get_json(f"{POOL_API}/user/{address}")
        return {
            "hashrate": st.get("hash", 0),
            "total_hashes": st.get("totalHashes", 0),
            "valid_shares": st.get("validShares", 0),
            "invalid_shares": st.get("invalidShares", 0),
            "due_xmr": st.get("amtDue", 0) / ATOMIC,
            "paid_xmr": st.get("amtPaid", 0) / ATOMIC,
            "threshold_xmr": user.get("payout_threshold", 0.3 * ATOMIC) / ATOMIC,
            "provider": "moneroocean",
            "workers": [
                {"name": k, "hashrate": w.get("hash", 0), "total_hashes": w.get("totalHash", 0),
                 "valid_shares": w.get("validShares", 0), "invalid_shares": w.get("invalidShares", 0),
                 "last_share": w.get("lts", 0)}
                for k, w in workers.items() if k != "global"
            ],
            "fetched": int(time.time()),
        }

    return _cached(f"pool:{address}", 60, fetch)


def market() -> dict:
    """ราคา XMR (บาท/ดอลลาร์) และ difficulty/รางวัลต่อบล็อกของเครือข่าย"""

    def fetch():
        price = _get_json("https://api.coingecko.com/api/v3/simple/price?ids=monero&vs_currencies=thb,usd")["monero"]
        net = _get_json("https://whattomine.com/coins/101.json")
        return {
            "price_thb": price.get("thb"),
            "price_usd": price.get("usd"),
            "difficulty": float(net["difficulty"]),           # hash ที่ต้องใช้เฉลี่ยต่อ 1 บล็อก
            "block_reward": float(net.get("block_reward24") or net["block_reward"]),
            "block_time": float(net["block_time"]),
            "fetched": int(time.time()),
        }

    return _cached("market", 300, fetch)


def xmr_from_hashes(hashes: float, m: dict) -> float:
    """hash ที่ส่งให้ pool แล้ว แปลงเป็น XMR ที่ควรได้ (ค่าเฉลี่ยระยะยาว ก่อนหัก fee)"""
    if not m or "difficulty" not in m:
        return 0.0
    return hashes / m["difficulty"] * m["block_reward"]


def prices() -> dict:
    """ราคา (บาท/ดอลลาร์) ของทุกเหรียญที่เลือกรับได้ เก็บไว้ 5 นาที"""
    from .coins import COINS

    def fetch():
        ids = ",".join(sorted({c["cg"] for c in COINS.values()}))
        data = _get_json(f"https://api.coingecko.com/api/v3/simple/price?ids={ids}&vs_currencies=thb,usd")
        return {code: data.get(c["cg"], {}) for code, c in COINS.items()}

    return _cached("prices", 300, fetch)


def unmineable_stats(coin: str, address: str) -> dict:
    """ยอดสะสม/ยอดถอนขั้นต่ำ/เครื่องที่ขุดอยู่ จาก unMineable (เก็บไว้ 60 วินาที)"""
    if not address:
        return {}
    base = "https://api.unminable.com/v4"

    def fetch():
        a = _get_json(f"{base}/address/{address}?coin={coin}")["data"]
        uuid = a.get("uuid")
        out = {
            "provider": "unmineable",
            "due": float(a.get("balance") or 0), "paid": 0.0,
            "threshold": float(a.get("payment_threshold") or 0) or None,
            "fee_pct": float(a.get("mining_fee") or 1),
            "workers": [], "uuid": uuid, "fetched": int(time.time()),
        }
        if uuid:
            try:
                st = _get_json(f"{base}/account/{uuid}/stats")["data"]
                out["paid"] = float(st.get("paid") or 0)
                out["due"] = float(st.get("balance") or out["due"])
            except Exception:
                pass
            try:
                wk = _get_json(f"{base}/account/{uuid}/workers")["data"].get("randomx", {}).get("workers", [])
                for w in wk:
                    last = w.get("last") or 0
                    last = last / 1000 if last > 1e11 else last
                    out["workers"].append({"name": w.get("name") or "?", "hashrate": float(w.get("chr") or w.get("rhr") or 0),
                                           "total_hashes": None, "valid_shares": None, "invalid_shares": None,
                                           "last_share": last, "online": bool(w.get("online"))})
            except Exception:
                pass
        return out

    return _cached(f"um:{coin}:{address}", 60, fetch)
