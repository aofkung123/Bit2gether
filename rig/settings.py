"""การตั้งค่าของแต่ละเครื่อง เก็บไว้ที่ rig_data/settings.json (เครื่องใครเครื่องมัน)"""

from __future__ import annotations

import json
import os
import platform
import re
import socket
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# ข้อมูลของแต่ละเครื่อง (ตั้ง RIG_DATA เพื่อใช้โฟลเดอร์อื่น เช่น ตอนทดสอบ)
DATA = Path(os.environ.get("RIG_DATA") or ROOT / "rig_data")

DEFAULTS = {
    "address": "",          # address ของกระเป๋าที่ใช้อยู่ (คำนวณจาก wallets ให้อัตโนมัติ)
    "coin": "XMR",          # เหรียญของกระเป๋าที่ใช้อยู่
    "wallets": [],          # [{"id","label","coin","address"}]
    "active_wallet": "",
    "pool": "gulf.moneroocean.stream:20004",
    "tls": True,
    "worker": "",
    "threads_hint": 50,     # % ของเธรด CPU
    "watts": 45,            # วัตต์ที่เพิ่มขึ้นตอนขุด (ไว้คำนวณค่าไฟ)
    "rate": 4.5,            # ค่าไฟ บาท/หน่วย
    "hours_per_day": 0,     # 0 = ไม่จำกัด
    "auto_start": "",       # "HH:MM" = เริ่มขุดเองทุกวันเวลานี้ (ว่าง = ไม่เริ่มเอง)
    "xmrig_path": "",       # ว่าง = หาเอง
    # ปรับเครื่องตอนขุด (Windows)
    "tune_power": True,      # สลับไปแผนพลังงาน helloBit Mining ตอนขุด แล้วคืนแผนเดิมตอนหยุด
    "turbo_off": True,       # ปิด Turbo Boost ตอนขุด (hash ต่อวัตต์ดีขึ้น เครื่องเย็นลง)
    "pause_on_battery": True,  # ถอดปลั๊กแล้วหยุดพัก เสียบกลับแล้วขุดต่อ
    "pause_for_games": True,   # เปิดเกมแล้วหยุดพัก ปิดเกมแล้วขุดต่อ
    "game_processes": "",      # ว่าง = ใช้รายการเริ่มต้น
    "update_url": "https://api.github.com/repos/aofkung123/Bit2gether/releases/latest",  # ว่าง = ไม่เช็กออนไลน์
}

XMR_ADDRESS = re.compile(r"^[48][1-9A-HJ-NP-Za-km-z]{94}$")
_lock = threading.Lock()


def default_worker() -> str:
    name = re.sub(r"[^A-Za-z0-9_-]", "", socket.gethostname())[:24]
    return name or platform.system() or "rig"


def load() -> dict:
    s = dict(DEFAULTS)
    path = DATA / "settings.json"
    if path.exists():
        try:
            s.update(json.loads(path.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            pass
    # ย้ายข้อมูลรุ่นเก่า (มีแต่ address ของ Monero) เข้าระบบหลายกระเป๋า
    if not s["wallets"] and s["address"]:
        s["wallets"] = [{"id": "w1", "label": "Monero", "coin": "XMR", "address": s["address"]}]
        s["active_wallet"] = "w1"
    active = next((w for w in s["wallets"] if w["id"] == s["active_wallet"]), None) or (s["wallets"][0] if s["wallets"] else None)
    s["active_wallet"] = active["id"] if active else ""
    s["address"] = active["address"] if active else ""
    s["coin"] = active["coin"] if active else "XMR"
    if not s["worker"]:
        s["worker"] = default_worker()
    if not s["game_processes"]:
        from .machine import DEFAULT_GAMES
        s["game_processes"] = DEFAULT_GAMES
    return s


def validate(new: dict) -> tuple[dict, list[str]]:
    """ตรวจและแปลงค่าที่ส่งมาจากหน้าเว็บ คืน (ค่าที่ใช้ได้, รายการข้อผิดพลาด)"""
    errors: list[str] = []
    s = load()
    for key in DEFAULTS:
        if key not in new or key in ("address", "coin", "wallets", "active_wallet"):
            continue  # กระเป๋าจัดการผ่าน add_wallet / use_wallet / remove_wallet
        val = new[key]
        if key in ("threads_hint", "watts", "rate", "hours_per_day"):
            try:
                val = float(val)
            except (TypeError, ValueError):
                errors.append(f"{key} ต้องเป็นตัวเลข")
                continue
            if val < 0:
                errors.append(f"{key} ต้องไม่ติดลบ")
                continue
            if key == "threads_hint":
                val = int(min(max(val, 1), 100))
            if key == "hours_per_day":
                val = min(val, 24)
        elif key in ("tls", "tune_power", "turbo_off", "pause_on_battery", "pause_for_games"):
            val = bool(val)
        else:
            val = str(val).strip()
        s[key] = val

    if s["auto_start"] and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", s["auto_start"]):
        errors.append("เวลาเริ่มอัตโนมัติต้องเป็นรูปแบบ HH:MM เช่น 22:00")
    if s.get("update_url") and not str(s["update_url"]).lower().startswith("https://"):
        errors.append("ที่อยู่สำหรับเช็กอัปเดตต้องขึ้นต้นด้วย https://")
    if not re.fullmatch(r"[A-Za-z0-9.-]+:\d{2,5}", s["pool"]):
        errors.append("pool ต้องเป็นรูปแบบ host:port")
    s["worker"] = re.sub(r"[^A-Za-z0-9_-]", "", s["worker"])[:24] or default_worker()
    return s, errors


def add_wallet(coin: str, address: str, label: str = "") -> tuple[dict, str | None]:
    """เพิ่มกระเป๋า (หรือใช้ตัวเดิมถ้ามีอยู่แล้ว) แล้วตั้งเป็นกระเป๋าที่ใช้อยู่"""
    from .coins import COINS, validate_address
    coin, address = (coin or "").upper().strip(), (address or "").strip()
    err = validate_address(coin, address)
    s = load()
    if err:
        return s, err
    for w in s["wallets"]:
        if w["coin"] == coin and w["address"] == address:
            s["active_wallet"] = w["id"]
            if label:
                w["label"] = label[:30]
            break
    else:
        wid = f"w{int(time.time() * 1000)}"
        s["wallets"].append({"id": wid, "label": (label or COINS[coin]["name"])[:30], "coin": coin, "address": address})
        s["active_wallet"] = wid
    save(s)
    return load(), None


def use_wallet(wid: str) -> tuple[dict, str | None]:
    s = load()
    if not any(w["id"] == wid for w in s["wallets"]):
        return s, "ไม่พบกระเป๋านี้"
    s["active_wallet"] = wid
    save(s)
    return load(), None


def remove_wallet(wid: str) -> tuple[dict, str | None]:
    s = load()
    s["wallets"] = [w for w in s["wallets"] if w["id"] != wid]
    if s["active_wallet"] == wid:
        s["active_wallet"] = s["wallets"][0]["id"] if s["wallets"] else ""
    save(s)
    return load(), None


def save(s: dict) -> None:
    with _lock:
        DATA.mkdir(exist_ok=True)
        (DATA / "settings.json").write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
