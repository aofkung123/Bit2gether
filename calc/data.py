"""ดึงข้อมูลสดของแต่ละเหรียญ

- ข้อมูลเครือข่าย (hashrate รวม, difficulty, เวลาต่อบล็อก, รางวัลต่อบล็อก) จาก WhatToMine
- ราคาเป็นบาทและดอลลาร์จาก CoinGecko
ข้อมูลถูกเก็บไว้ 5 นาที เพื่อไม่ยิง API ถี่เกินไป
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (helloBit profit calculator)"}
CACHE_SECONDS = 300

# tag: (ชื่อ, WhatToMine id, CoinGecko id)
COINS = {
    "BTC": ("Bitcoin", 1, "bitcoin"),
    "BCH": ("Bitcoin Cash", 193, "bitcoin-cash"),
    "XMR": ("Monero", 101, "monero"),
    "ERG": ("Ergo", 340, "ergo"),
    "RVN": ("Ravencoin", 234, "ravencoin"),
    "ETC": ("Ethereum Classic", 162, "ethereum-classic"),
}

_lock = threading.Lock()
_cache: dict | None = None
_cache_time = 0.0


def _get_json(url: str, timeout: float = 20) -> dict:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def fetch_all() -> dict:
    coins, errors = {}, []

    try:
        ids = ",".join(c[2] for c in COINS.values())
        prices = _get_json(f"https://api.coingecko.com/api/v3/simple/price?ids={ids}&vs_currencies=thb,usd")
    except Exception as e:  # ราคาดึงไม่ได้ ยังแสดงข้อมูลเครือข่ายได้
        prices = {}
        errors.append(f"ดึงราคาจาก CoinGecko ไม่ได้: {e}")

    for tag, (name, wtm_id, cg_id) in COINS.items():
        try:
            d = _get_json(f"https://whattomine.com/coins/{wtm_id}.json")
        except Exception as e:
            errors.append(f"ดึงข้อมูล {tag} จาก WhatToMine ไม่ได้: {e}")
            continue
        p = prices.get(cg_id, {})
        coins[tag] = {
            "tag": tag,
            "name": name,
            "algorithm": d.get("algorithm"),
            "block_time": float(d["block_time"]),
            "block_reward": float(d.get("block_reward24") or d["block_reward"]),
            "nethash": float(d["nethash"]),
            "difficulty": float(d["difficulty"]),
            "price_thb": p.get("thb"),
            "price_usd": p.get("usd"),
        }

    return {"coins": coins, "errors": errors, "updated": int(time.time())}


def get_stats(force: bool = False) -> dict:
    global _cache, _cache_time
    with _lock:
        if force or _cache is None or time.time() - _cache_time > CACHE_SECONDS:
            fresh = fetch_all()
            if fresh["coins"] or _cache is None:
                _cache, _cache_time = fresh, time.time()
        return _cache
