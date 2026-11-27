"""จดเวลาที่ขุดและจำนวน hash ของแต่ละวัน (rig_data/history.json) และคุมโควตาชั่วโมงต่อวัน"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time

from .settings import DATA

_lock = threading.Lock()


def today() -> str:
    return dt.date.today().isoformat()


class History:
    def __init__(self):
        self.path = DATA / "history.json"
        self.data = {"days": {}}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
        self.data.setdefault("days", {})
        self._last_tick: float | None = None
        self._last_hashes: int | None = None
        self._last_save = 0.0

    def day(self, key: str | None = None) -> dict:
        return self.data["days"].setdefault(key or today(), {"seconds": 0.0, "hashes": 0})

    def tick(self, running: bool, hashes_total: int | None) -> None:
        """เรียกทุก ๆ ไม่กี่วินาที: บวกเวลาขุดและ hash ที่เพิ่มขึ้นเข้าวันนี้"""
        now = time.time()
        with _lock:
            if running and self._last_tick is not None:
                self.day()["seconds"] += min(now - self._last_tick, 30)  # กันกรณีเครื่องหลับ
            if running and hashes_total is not None:
                if self._last_hashes is not None and hashes_total >= self._last_hashes:
                    self.day()["hashes"] += hashes_total - self._last_hashes
                self._last_hashes = hashes_total
            if not running:
                self._last_hashes = None
            self._last_tick = now if running else None
            if now - self._last_save > 30:
                self.save()

    def save(self) -> None:
        DATA.mkdir(exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        self._last_save = time.time()

    def totals(self) -> dict:
        days = self.data["days"]
        return {
            "seconds": sum(d["seconds"] for d in days.values()),
            "hashes": sum(d["hashes"] for d in days.values()),
            "days_mined": sum(1 for d in days.values() if d["seconds"] > 60),
        }

    def recent(self, n: int = 14) -> list[dict]:
        keys = sorted(self.data["days"])[-n:]
        return [{"date": k, **self.data["days"][k]} for k in keys]
