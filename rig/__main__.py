"""Bit2gether — ขุดเหรียญด้วย CPU (XMRig) พร้อมแดชบอร์ด ใช้ได้ทั้ง Windows, Linux, macOS

    python -m rig                 เปิดแดชบอร์ดที่ http://127.0.0.1:8790
    python -m rig --start         เปิดแล้วเริ่มขุดทันที
    python -m rig --lan           ให้มือถือในวง Wi-Fi เดียวกันเปิดดูได้ (ดูอย่างเดียว สั่งเริ่ม/หยุดไม่ได้)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import re
import socket
import sys
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, coins, machine, pool, settings, updater, xmrig
from .tracker import History, today

STATIC = Path(__file__).resolve().parent / "static"
LOCAL = {"127.0.0.1", "::1"}


class Rig:
    """ใช้แนวคิด "อยากขุด" (wanted) แยกจาก "กำลังขุด" (running)
    ผู้ใช้กดเริ่ม = อยากขุด · ตัวเฝ้าดูจะพักการขุดเองเมื่อมีเหตุ (เปิดเกม / ถอดปลั๊ก) แล้วขุดต่อเมื่อเหตุหมดไป
    ครบโควตาหรือผู้ใช้กดหยุด = ไม่อยากขุดแล้ว"""

    def __init__(self):
        self.proc = xmrig.Process()
        self.history = History()
        self.install_msg = ""
        self.installing = False
        self.wanted = False
        self.pause_reason = ""         # เหตุที่พักอยู่ (ว่าง = ไม่ได้พัก)
        self.auto_started_date = ""    # วันที่เริ่มอัตโนมัติไปแล้ว
        self.last_summary: dict | None = None
        self.power_msg = ""
        self.hp_msg = ""
        self.games: list[str] = []
        self.ac: bool | None = None
        self.defender = {"ids": [], "allowed": [], "msg": "", "busy": False, "checked": 0.0}
        self.blocked_launch = False   # ครั้งล่าสุดเปิด XMRig แล้วเจอ WinError 225
        self.update = {"busy": False, "msg": "", "latest": None, "notes": "", "available": False, "checked": 0.0, "info": None}
        self._last_env_check = 0.0
        self._boot_restore = machine.restore()   # ถ้าครั้งก่อนปิดกะทันหัน คืนแผนพลังงานให้ก่อนอ่านค่า
        self.scheme = machine.active_scheme()
        self.lock_priv = machine.has_lock_memory_privilege()
        self.lock = threading.RLock()   # กันตัวเฝ้าดูกับปุ่มกดสั่งงานชนกัน
        if self._boot_restore:
            self.proc.log.append(f"[rig] {self._boot_restore} (ค้างจากครั้งก่อน)")

    # ---------- คำสั่ง ----------
    def check_ready(self, s: dict) -> str | None:
        if not s["address"]:
            return "ยังไม่ได้ใส่ Monero address ในการตั้งค่า"
        if not xmrig.find(s["xmrig_path"]):
            return "ยังไม่ได้ติดตั้ง XMRig — กดปุ่ม 'ติดตั้ง XMRig' ก่อน"
        if self.quota_reached(s):
            return f"วันนี้ขุดครบ {s['hours_per_day']:g} ชั่วโมงแล้ว (ปรับได้ในการตั้งค่า)"
        return None

    def start(self) -> tuple[bool, str]:
        with self.lock:
            return self._start()

    def _start(self) -> tuple[bool, str]:
        s = settings.load()
        self.check_defender(force=True)
        if self.defender_blocked():
            return False, "Windows Defender บล็อก XMRig อยู่ — กดปุ่ม 'อนุญาต XMRig ใน Defender' ก่อน"
        err = self.check_ready(s)
        if err:
            return False, err
        self.wanted = True
        blocker = self._blocker(s, force_check=True)
        if blocker:
            self.pause_reason = blocker
            return True, f"รอขุด: {blocker} — จะเริ่มเองเมื่อพร้อม"
        return self._launch(s)

    def stop(self, reason: str = "") -> None:
        """ผู้ใช้กดหยุด / ครบโควตา / ปิดโปรแกรม"""
        with self.lock:
            self.wanted = False
            self.pause_reason = ""
            self._halt(reason)

    def restart(self, reason: str) -> tuple[bool, str]:
        with self.lock:
            self.stop(reason)
            return self._start()

    def _launch(self, s: dict) -> tuple[bool, str]:
        exe = xmrig.find(s["xmrig_path"])
        if not exe:
            return False, "ไม่พบ XMRig (แอนตี้ไวรัสอาจกักไฟล์ไว้)"
        now = time.time()
        self._launches = [t for t in getattr(self, "_launches", []) if now - t < 120] + [now]
        if len(self._launches) > 4:
            self._launches = []
            return False, "XMRig ปิดตัวเองซ้ำหลายครั้งใน 2 นาที — หยุดไว้ก่อน ดูข้อความด้านล่าง"
        if s["tune_power"]:
            try:
                self.power_msg = machine.apply_mining(bool(s["turbo_off"]))
                self.proc.log.append(f"[rig] {self.power_msg}")
            except Exception as e:
                self.power_msg = f"ปรับแผนพลังงานไม่สำเร็จ: {e}"
                self.proc.log.append(f"[rig] {self.power_msg}")
        try:
            self.proc.start(exe, s)
        except OSError as e:
            self._restore_power()
            if getattr(e, "winerror", None) == 225:
                self.blocked_launch = True
                self.check_defender(force=True)
                return False, "Windows Defender บล็อก XMRig — กดปุ่ม 'อนุญาต XMRig ใน Defender' บนแดชบอร์ด"
            return False, f"เปิด XMRig ไม่ได้: {e}"
        self.pause_reason = ""
        self.scheme = machine.active_scheme()
        return True, "เริ่มขุดแล้ว"

    def _halt(self, reason: str) -> None:
        self.proc.stop(reason)
        self._restore_power()
        self.scheme = machine.active_scheme()

    def _restore_power(self) -> None:
        try:
            msg = machine.restore()
            if msg:
                self.power_msg = msg
                self.proc.log.append(f"[rig] {msg}")
        except Exception as e:
            self.proc.log.append(f"[rig] คืนแผนพลังงานไม่สำเร็จ: {e}")

    def _blocker(self, s: dict, force_check: bool = False) -> str:
        """เหตุที่ควรพักการขุดตอนนี้ (ว่าง = ขุดได้) เช็กเกม/ปลั๊กทุก ~10 วินาที"""
        if force_check or time.time() - self._last_env_check > 10:
            self._last_env_check = time.time()
            self.ac = machine.on_ac_power()
            self.games = machine.running_games(s["game_processes"]) if s["pause_for_games"] else []
            self.scheme = machine.active_scheme()
        if s["pause_for_games"] and self.games:
            return f"กำลังเล่นเกม ({', '.join(self.games)})"
        if s["pause_on_battery"] and self.ac is False:
            return "ใช้แบตเตอรี่อยู่ (ถอดปลั๊ก)"
        return ""

    def install(self) -> None:
        if self.installing:
            return

        def run():
            self.installing = True
            try:
                xmrig.install(lambda m: setattr(self, "install_msg", m))
            except Exception as e:
                self.install_msg = f"ติดตั้งไม่สำเร็จ: {e}"
                self.check_defender(force=True)
            finally:
                self.installing = False

        threading.Thread(target=run, daemon=True).start()

    def enable_huge_pages(self) -> None:
        s = settings.load()
        exe = xmrig.find(s["xmrig_path"])
        if not exe:
            self.hp_msg = "ติดตั้ง XMRig ก่อน"
            return

        if self.defender_blocked():
            self.hp_msg = "Defender บล็อก XMRig อยู่ — กด 'อนุญาต XMRig ใน Defender' ก่อน"
            return

        def run():
            self.hp_msg = "รอคุณกดยืนยันในหน้าต่าง 'อนุญาตให้แอปนี้ทำการเปลี่ยนแปลง' …"
            try:
                machine.request_huge_pages(exe, xmrig.write_config(s))
                self.hp_msg = "ขอสิทธิ์แล้ว — รีสตาร์ทเครื่อง (หรือออกจากระบบแล้วเข้าใหม่) huge pages ถึงจะเริ่มทำงาน"
            except Exception as e:
                self.hp_msg = f"ไม่สำเร็จ: {e}"

        threading.Thread(target=run, daemon=True).start()

    def _xmrig_folders(self, s: dict) -> list[Path]:
        folders = [settings.DATA / "xmrig", settings.ROOT / "tools"]
        if s.get("xmrig_path"):
            folders.append(Path(s["xmrig_path"]).parent)
        return folders

    def check_defender(self, force: bool = False) -> None:
        """อ่านว่า Defender เคยกัก XMRig ของโปรแกรมนี้ไหม และอนุญาตไว้หรือยัง (ทุก ~60 วิ)"""
        if not machine.IS_WINDOWS or (not force and time.time() - self.defender["checked"] < 60):
            return
        s = settings.load()
        dets = machine.xmrig_detections(self._xmrig_folders(s))
        self.defender["ids"] = sorted({d["id"] for d in dets})
        self.defender["latest"] = {}            # ไฟล์ → เวลาที่โดนตรวจจับล่าสุด
        for d in dets:
            f = d["file"].lower()
            self.defender["latest"][f] = max(self.defender["latest"].get(f, ""), d.get("time") or "")
        self.defender["allowed"] = sorted(machine.allowed_threat_ids() & set(self.defender["ids"]))
        self.defender["checked"] = time.time()

    def defender_blocked(self) -> bool:
        d = self.defender
        # มีการตรวจจับ xmrig.exe ของโปรแกรมนี้ที่ยังไม่ได้อนุญาต และ (ไฟล์หายไป หรือ XMRig ถูกปิดทันทีตอนรัน / WinError 225)
        unallowed = bool(set(d["ids"]) - set(d["allowed"]))
        exe = xmrig.find(settings.load()["xmrig_path"])
        hit_current = False
        if exe:  # Defender เคยจับไฟล์ตัวนี้หลังจากที่มันถูกติดตั้ง (= ไฟล์ปัจจุบันยังโดนบล็อก)
            seen = d.get("latest", {}).get(str(exe).lower(), "")
            hit_current = bool(seen) and seen >= time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(exe.stat().st_mtime))
        failing = self.blocked_launch or self.proc.died_fast > 0 or not exe or hit_current
        return unallowed and failing

    def allow_defender(self) -> None:
        if self.defender["busy"]:
            return

        def run():
            self.defender["busy"] = True
            try:
                self.check_defender(force=True)
                self.defender["msg"] = "รอคุณกด 'ใช่' ในหน้าต่างขอสิทธิ์ admin …"
                machine.allow_threat_ids(self.defender["ids"])
                self.check_defender(force=True)
                self.blocked_launch = False
                self.proc.died_fast = 0
                self.defender["msg"] = "อนุญาตแล้ว — กำลังติดตั้ง XMRig ใหม่…"
                if not xmrig.find(settings.load()["xmrig_path"]):
                    xmrig.install(lambda m: self.defender.__setitem__("msg", m))
                self.defender["msg"] = "เรียบร้อย XMRig พร้อมใช้แล้ว"
            except Exception as e:
                self.defender["msg"] = f"ไม่สำเร็จ: {e}"
            finally:
                self.defender["busy"] = False

        threading.Thread(target=run, daemon=True).start()

    # ---------- อัปเดตโปรแกรม ----------
    def check_update(self, force: bool = False) -> None:
        s = settings.load()
        if not s.get("update_url") or (not force and time.time() - self.update["checked"] < 6 * 3600):
            return
        self.update["checked"] = time.time()
        try:
            info = updater.check(s["update_url"])
            self.update.update(info=info, latest=info["version"], notes=info.get("notes", ""),
                               available=updater.newer(info["version"], __version__))
            if force:
                self.update["msg"] = (f"มีรุ่นใหม่ {info['version']}" if self.update["available"]
                                      else f"ใช้รุ่นล่าสุดอยู่แล้ว ({__version__})")
        except Exception as e:
            if force:
                self.update["msg"] = f"เช็กอัปเดตไม่ได้: {e}"

    def _finish_update(self, ver: str) -> None:
        self.update["msg"] = f"ติดตั้งรุ่น {ver} แล้ว — กำลังเปิดใหม่…"
        print(self.update["msg"])
        updater.restart(start_mining=self.wanted)

    def apply_online_update(self) -> None:
        if self.update["busy"]:
            return

        def run():
            self.update["busy"] = True
            try:
                self.update["msg"] = "กำลังดาวน์โหลดและตรวจ SHA256…"
                self.check_update(force=True)
                if not self.update["available"]:
                    return
                self._finish_update(updater.download_and_install(self.update["info"]))
            except Exception as e:
                self.update["msg"] = f"อัปเดตไม่สำเร็จ: {e}"
            finally:
                self.update["busy"] = False

        threading.Thread(target=run, daemon=True).start()

    def apply_zip_update(self, data: bytes) -> tuple[bool, str]:
        if self.update["busy"]:
            return False, "กำลังอัปเดตอยู่"
        self.update["busy"] = True
        try:
            ver = updater.install_zip(data)
            threading.Thread(target=self._finish_update, args=(ver,), daemon=True).start()
            return True, f"ติดตั้งรุ่น {ver} แล้ว — กำลังเปิดใหม่…"
        except Exception as e:
            self.update["msg"] = f"อัปเดตไม่สำเร็จ: {e}"
            return False, self.update["msg"]
        finally:
            self.update["busy"] = False

    def quota_reached(self, s: dict) -> bool:
        limit = float(s["hours_per_day"] or 0)
        return limit > 0 and self.history.day()["seconds"] >= limit * 3600

    # ---------- เฝ้าดูทุก 3 วินาที ----------
    def supervise(self) -> None:
        while True:
            try:
                s = settings.load()
                pool.market()                    # อุ่นข้อมูลไว้ก่อน หน้าเว็บจะได้ไม่ต้องรอ
                self.pool_for(s)
                pool.prices()
                summ = xmrig.summary() if self.proc.running else None
                self.last_summary = summ
                hashes = (summ or {}).get("results", {}).get("hashes_total")
                self.history.tick(self.proc.running, hashes)

                self._blocker(s)                 # อัปเดตแผนพลังงาน/ปลั๊ก/เกม ทุก ~10 วินาที เพื่อแสดงผล
                self.check_defender()           # ทุก ~60 วินาที
                self.check_update()             # ทุก ~6 ชั่วโมง ถ้าตั้งที่อยู่อัปเดตไว้
                self.lock.acquire()
                if self.wanted and self.quota_reached(s):
                    self.stop(f"ครบโควตา {s['hours_per_day']:g} ชั่วโมงของวันนี้")

                if self.wanted:
                    blocker = self._blocker(s)
                    if blocker and self.proc.running:
                        self.pause_reason = blocker
                        self._halt(f"พักไว้ก่อน: {blocker}")
                    elif blocker:
                        self.pause_reason = blocker
                    elif not self.proc.running and self.defender_blocked():
                        self.wanted = False
                        self.proc.log.append("[rig] Windows Defender บล็อก XMRig — กด 'อนุญาต XMRig ใน Defender' บนแดชบอร์ดก่อน")
                    elif not self.proc.running:
                        self.proc.log.append(
                            f"[rig] ขุดต่อ ({self.pause_reason} หมดแล้ว)" if self.pause_reason
                            else "[rig] XMRig หยุดไปเอง — เริ่มใหม่")
                        ok, msg = self._launch(s)
                        if not ok:
                            self.wanted = False
                            self.proc.log.append(f"[rig] {msg}")
                elif self.proc.running:   # ไม่อยากขุดแต่ยังรันอยู่ (ไม่ควรเกิด)
                    self._halt("")
                self.lock.release()

                if s["auto_start"] and not self.wanted and self.auto_started_date != today():
                    if dt.datetime.now().strftime("%H:%M") >= s["auto_start"] and not self.quota_reached(s):
                        ok, msg = self.start()
                        self.proc.log.append(f"[rig] เริ่มอัตโนมัติตามเวลา {s['auto_start']}: {msg}")
                        self.auto_started_date = today()
            except Exception as e:  # ห้ามให้ตัวเฝ้าดูตาย
                self.proc.log.append(f"[rig] ข้อผิดพลาด: {e}")
                try:
                    self.lock.release()
                except RuntimeError:
                    pass
            time.sleep(3)

    def pool_for(self, s: dict) -> dict:
        """สถิติจาก pool ของเหรียญที่เลือก (MoneroOcean สำหรับ XMR, unMineable สำหรับเหรียญอื่น)"""
        if not s["address"]:
            return {}
        if s["coin"] == "XMR":
            return pool.pool_stats(s["address"])
        return pool.unmineable_stats(s["coin"], s["address"])

    def _threads_from_log(self) -> int | None:
        for line in reversed(self.proc.log):
            m = re.search(r"READY threads (\d+)/", line)
            if m:
                return int(m.group(1))
        return None

    # ---------- สถานะรวมสำหรับหน้าเว็บ ----------
    def status(self) -> dict:
        s = settings.load()
        exe = xmrig.find(s["xmrig_path"])
        summ = self.last_summary if self.proc.running else None
        m = pool.market()
        p = self.pool_for(s)
        day, tot = self.history.day(), self.history.totals()
        price = m.get("price_thb") if isinstance(m, dict) else None   # ราคา XMR
        ci = coins.info(s["coin"])
        pr = pool.prices()
        cprice = (pr.get(s["coin"]) or {}).get("thb") if isinstance(pr, dict) else None
        fee = 0.0 if s["coin"] == "XMR" else (float(p.get("fee_pct", 1)) / 100 if isinstance(p, dict) and p.get("fee_pct") else ci.get("fee", 0.01))

        def to_coin(xmr_amt: float) -> float | None:
            """XMR ที่ควรได้ → จำนวนเหรียญที่เลือก (หักค่าธรรมเนียม pool แล้ว)"""
            if s["coin"] == "XMR":
                return xmr_amt
            if not (price and cprice):
                return None
            return xmr_amt * price * (1 - fee) / cprice

        live = {}
        if summ:
            hr = summ.get("hashrate", {}).get("total", [None, None, None])
            res, conn, cpu = summ.get("results", {}), summ.get("connection", {}), summ.get("cpu", {})
            live = {
                "hashrate_10s": hr[0], "hashrate_60s": hr[1], "hashrate_15m": hr[2],
                "shares_good": res.get("shares_good", 0), "shares_total": res.get("shares_total", 0),
                "diff": res.get("diff_current"), "hashes_total": res.get("hashes_total", 0),
                "pool": conn.get("pool"), "ping": conn.get("ping"), "conn_uptime": conn.get("uptime"),
                "uptime": summ.get("uptime"), "hugepages": summ.get("hugepages"),
                "cpu": cpu.get("brand"), "threads": self._threads_from_log(),
                "version": summ.get("version"),
            }

        # ความเร็วที่ใช้คาดการณ์: ความเร็วสด ถ้าไม่ได้ขุดอยู่ใช้ค่าเฉลี่ยจากประวัติ
        rate_hs = live.get("hashrate_15m") or live.get("hashrate_60s") or live.get("hashrate_10s")
        if not rate_hs and tot["seconds"] > 300:
            rate_hs = tot["hashes"] / tot["seconds"]
        hours = float(s["hours_per_day"] or 0) or 24.0
        xmr_per_hour = pool.xmr_from_hashes((rate_hs or 0) * 3600, m)

        progress = {}
        coin_per_day = to_coin(xmr_per_hour * hours)
        if p and p.get("provider") == "unmineable" and p.get("threshold"):
            remaining = max(p["threshold"] - p["due"], 0)
            progress = {"threshold": p["threshold"], "due": p["due"], "paid": p["paid"], "estimated": p["due"],
                        "eta_days": remaining / coin_per_day if coin_per_day else None}
        elif p and "due_xmr" in p:
            est_pool = pool.xmr_from_hashes(p["total_hashes"], m)
            confirmed = p["due_xmr"]
            remaining = max(p["threshold_xmr"] - max(confirmed, est_pool - p["paid_xmr"]), 0)
            per_day = xmr_per_hour * hours
            progress = {
                "threshold": p["threshold_xmr"], "due": confirmed, "paid": p["paid_xmr"],
                "estimated": max(est_pool - p["paid_xmr"], 0),
                "eta_days": remaining / per_day if per_day > 0 else None,
            }

        def money(seconds: float, hashes: float) -> dict:
            xmr = pool.xmr_from_hashes(hashes, m)
            power = seconds / 3600 * float(s["watts"]) / 1000 * float(s["rate"])
            rev = xmr * price * (1 - fee) if price else None
            return {"hours": seconds / 3600, "xmr": xmr, "coin_amt": to_coin(xmr), "revenue": rev, "power": power,
                    "net": (rev - power) if rev is not None else None}

        return {
            "version": __version__,
            "machine": {"host": socket.gethostname(), "os": f"{platform.system()} {platform.release()}",
                        "python": platform.python_version()},
            "settings": s,
            "defender": {"blocked": self.defender_blocked(), "ids": self.defender["ids"],
                         "allowed": self.defender["allowed"], "msg": self.defender["msg"], "busy": self.defender["busy"]},
            "xmrig": {"found": bool(exe), "path": str(exe) if exe else None,
                      "installing": self.installing, "install_msg": self.install_msg},
            "running": self.proc.running,
            "wanted": self.wanted,
            "pause_reason": self.pause_reason,
            "tune": {
                "windows": machine.IS_WINDOWS,
                "scheme": self.scheme[1] if self.scheme else "",
                "mining_scheme_active": bool(self.scheme and self.scheme[0] == machine.MINING_GUID),
                "power_msg": self.power_msg,
                "ac": self.ac,
                "games": self.games,
                "lock_priv": self.lock_priv,
                "hp_msg": self.hp_msg,
            },
            "quota": {"limit_hours": float(s["hours_per_day"] or 0), "today_hours": day["seconds"] / 3600,
                      "reached": self.quota_reached(s)},
            "live": live,
            "market": m, "pool": p, "progress": progress,
            "coin": {**{k: ci.get(k) for k in ("code", "name", "network", "via", "color", "dp")},
                     "fee": fee, "price_thb": cprice, "price_usd": (pr.get(s["coin"]) or {}).get("usd") if isinstance(pr, dict) else None,
                     "pool": xmrig.pool_label(s)},
            "coins": coins.catalog(),
            "update": {k: self.update[k] for k in ("busy", "msg", "latest", "notes", "available")},
            "coin_per_day": coin_per_day,
            "rate_hs": rate_hs, "xmr_per_day": xmr_per_hour * hours, "hours_per_day_used": hours,
            "today": money(day["seconds"], day["hashes"]),
            "total": {**money(tot["seconds"], tot["hashes"]), "days_mined": tot["days_mined"]},
            "history": self.history.recent(),
            "log": list(self.proc.log)[-40:],
            "now": int(time.time()),
        }


RIG: Rig


class Handler(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".webp": "image/webp", ".svg": "image/svg+xml",
                      ".ico": "image/x-icon", ".json": "application/json"}

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(STATIC), **kw)

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/coin?"):
            from urllib.parse import parse_qs, urlparse
            code = (parse_qs(urlparse(self.path).query).get("code") or ["XMR"])[0].upper()
            if code not in coins.COINS:
                return self._json({"ok": False}, 404)
            info = coins.info(code)
            pr = pool.prices()
            return self._json({"ok": True, **{k: info.get(k) for k in ("code", "name", "network", "via", "threshold", "fee", "dp")},
                               "price_thb": (pr.get(code) or {}).get("thb") if isinstance(pr, dict) else None})
        if self.path.startswith("/api/status"):
            st = RIG.status()
            st["can_control"] = self.client_address[0] in LOCAL
            return self._json(st)
        return super().do_GET()

    def do_POST(self):
        if self.client_address[0] not in LOCAL:
            return self._json({"ok": False, "msg": "สั่งงานได้จากเครื่องที่ขุดเท่านั้น"}, 403)
        length = int(self.headers.get("Content-Length") or 0)
        if self.path == "/api/update/upload":
            if not 0 < length <= updater.MAX_ZIP:
                return self._json({"ok": False, "msg": "ขนาดไฟล์ไม่ถูกต้อง"}, 400)
            ok, msg = RIG.apply_zip_update(self.rfile.read(length))
            return self._json({"ok": ok, "msg": msg}, 200 if ok else 400)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            body = {}
        if self.path == "/api/start":
            ok, msg = RIG.start()
            return self._json({"ok": ok, "msg": msg})
        if self.path == "/api/stop":
            RIG.stop("กดหยุดจากแดชบอร์ด")
            return self._json({"ok": True, "msg": "หยุดแล้ว"})
        if self.path == "/api/wallet":
            act = body.get("action")
            if act == "add":
                new, err = settings.add_wallet(body.get("coin", ""), body.get("address", ""), body.get("label", ""))
            elif act == "use":
                new, err = settings.use_wallet(body.get("id", ""))
            elif act == "remove":
                new, err = settings.remove_wallet(body.get("id", ""))
            else:
                return self._json({"ok": False, "msg": "ไม่รู้จักคำสั่ง"}, 400)
            if err:
                return self._json({"ok": False, "msg": err}, 400)
            if act in ("add", "use") and body.get("first_run"):   # ครั้งแรก: ตั้งค่าเริ่มต้นตามชนิดเครื่อง
                extra, _ = settings.validate({k: body[k] for k in ("threads_hint", "watts") if k in body})
                settings.save(extra)
            msg = {"add": "เพิ่มกระเป๋าแล้ว", "use": "เปลี่ยนกระเป๋าแล้ว", "remove": "ลบกระเป๋าแล้ว"}[act]
            if RIG.wanted and act != "remove" or (act == "remove" and RIG.wanted):
                ok, m2 = RIG.restart("เปลี่ยนกระเป๋า")
                msg += " · เริ่มขุดใหม่ด้วยกระเป๋านี้" if ok else f" · {m2}"
            return self._json({"ok": True, "msg": msg, "active": new["active_wallet"]})
        if self.path == "/api/update/check":
            RIG.check_update(force=True)
            return self._json({"ok": True, "msg": RIG.update["msg"] or "เช็กแล้ว"})
        if self.path == "/api/update/apply":
            RIG.apply_online_update()
            return self._json({"ok": True, "msg": "เริ่มอัปเดต…"})
        if self.path == "/api/quit":
            quit_later()
            return self._json({"ok": True, "msg": "กำลังปิดโปรแกรม…"})
        if self.path == "/api/shortcut":
            try:
                where = machine.create_shortcut()
                return self._json({"ok": True, "msg": f"สร้างทางลัดแล้ว: {where}"})
            except Exception as e:
                return self._json({"ok": False, "msg": f"สร้างทางลัดไม่สำเร็จ: {e}"}, 500)
        if self.path == "/api/defender-allow":
            RIG.allow_defender()
            return self._json({"ok": True, "msg": "กำลังขอสิทธิ์ — กด 'ใช่' ในหน้าต่างที่เด้งขึ้นมา"})
        if self.path == "/api/hugepages":
            RIG.enable_huge_pages()
            return self._json({"ok": True, "msg": "กำลังขอสิทธิ์ — กดยืนยันในหน้าต่างที่เด้งขึ้นมา"})
        if self.path == "/api/install":
            RIG.install()
            return self._json({"ok": True, "msg": "เริ่มติดตั้ง"})
        if self.path == "/api/settings":
            new, errors = settings.validate(body)
            if errors:
                return self._json({"ok": False, "msg": " · ".join(errors)}, 400)
            settings.save(new)
            restart = RIG.wanted
            if restart:  # ใช้ค่าใหม่ทันที
                RIG.restart("เปลี่ยนการตั้งค่า")
            return self._json({"ok": True, "msg": "บันทึกแล้ว" + (" และเริ่มขุดใหม่ด้วยค่าใหม่" if restart else "")})
        return self._json({"ok": False, "msg": "ไม่รู้จักคำสั่ง"}, 404)


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"  # Windows: ห้ามสองโปรแกรมเปิดพอร์ตเดียวกันซ้อนกัน
    daemon_threads = True


def running_version(port: int) -> str | None:
    """เวอร์ชันของโปรแกรมที่เปิดอยู่ที่พอร์ตนี้ ("?" = รุ่นเก่าที่ไม่บอกเวอร์ชัน, None = ไม่มี)"""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=3) as r:
            d = json.loads(r.read())
            return str(d.get("version") or "?") if "settings" in d else None
    except Exception:
        return None


def replace_old_instance(port: int) -> bool:
    """สั่งตัวรุ่นอื่นที่เปิดค้างอยู่ให้ปิด (หยุดขุดและคืนแผนพลังงานเอง) แล้วรอจนพอร์ตว่าง"""
    import urllib.request
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).read()
    except Exception:
        return False
    for _ in range(40):
        time.sleep(0.5)
        if running_version(port) is None:
            time.sleep(1.0)   # ให้ XMRig ของตัวเก่าปิดสนิท
            return True
    return False


def disable_quick_edit() -> None:
    """Windows: ปิดโหมดคลิกเลือกข้อความในหน้าต่างดำ (คลิกแล้วโปรแกรมจะค้างจนกด Esc)"""
    if os.name != "nt":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if k32.GetConsoleMode(h, ctypes.byref(mode)):
            k32.SetConsoleMode(h, (mode.value & ~0x0040) | 0x0080)  # ปิด QUICK_EDIT, เปิด EXTENDED_FLAGS
    except Exception:
        pass


WINDOWLESS = sys.stdout is None  # เปิดด้วย pythonw (ไม่มีหน้าต่างดำ)
SERVER = None


def setup_windowless_log() -> None:
    """ไม่มีหน้าต่างดำ: เก็บข้อความของโปรแกรมไว้ใน rig_data/rig.log แทน"""
    if not WINDOWLESS:
        return
    try:
        settings.DATA.mkdir(parents=True, exist_ok=True)
        log = settings.DATA / "rig.log"
        if log.exists() and log.stat().st_size > 1_000_000:
            log.unlink()
        f = open(log, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = f
        print(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} เปิดโปรแกรม =====")
    except OSError:
        pass


def message_box(text: str) -> None:
    """แจ้งเตือนเป็นหน้าต่าง (ใช้ตอนไม่มีหน้าต่างดำให้เห็นข้อความ)"""
    print(text)
    if WINDOWLESS and os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, "Bit2gether", 0x40)
        except Exception:
            pass


def quit_later() -> None:
    """ปิดโปรแกรมทั้งหมด (หยุดขุด, คืนแผนพลังงาน) หลังตอบหน้าเว็บแล้ว"""
    def run():
        time.sleep(0.5)
        RIG.stop("ปิดโปรแกรมจากแดชบอร์ด")
        RIG.history.save()
        if SERVER:
            SERVER.shutdown()
    threading.Thread(target=run, daemon=True).start()


def open_app_window(url: str) -> None:
    """เปิดแดชบอร์ดเป็นหน้าต่างแอป (ไม่มีแถบเบราว์เซอร์) ด้วย Edge/Chrome ถ้ามี ไม่มีก็เปิดในเบราว์เซอร์ปกติ"""
    import shutil
    import subprocess
    candidates = [shutil.which("msedge"), shutil.which("chrome"), shutil.which("google-chrome"),
                  shutil.which("chromium"), shutil.which("chromium-browser")]
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                candidates += [os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                               os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")]
    elif sys.platform == "darwin":
        candidates += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                       "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    for exe in candidates:
        if exe and os.path.isfile(exe):
            try:
                subprocess.Popen([exe, f"--app={url}", "--window-size=1400,900"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except OSError:
                continue
    webbrowser.open(url)


def main() -> None:
    global RIG, SERVER
    ap = argparse.ArgumentParser(prog="python -m rig", description="Bit2gether — ขุดเหรียญด้วย CPU + แดชบอร์ด")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT") or 8790))
    ap.add_argument("--lan", action="store_true", help="ให้เครื่องอื่นในวง Wi-Fi เปิดดูได้ (ดูอย่างเดียว)")
    ap.add_argument("--start", action="store_true", help="เริ่มขุดทันที")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--browser", action="store_true", help="เปิดในแท็บเบราว์เซอร์แทนหน้าต่างแอป")
    args = ap.parse_args()
    setup_windowless_log()
    if hasattr(sys.stdout, "reconfigure") and not WINDOWLESS:
        sys.stdout.reconfigure(encoding="utf-8")
    disable_quick_edit()

    url = f"http://127.0.0.1:{args.port}"
    other = running_version(args.port)
    if other == __version__:
        print(f"Bit2gether เปิดอยู่แล้ว — เปิดหน้าเดิมให้ที่ {url} (ไม่เปิดซ้อนอีกตัว)")
        if not args.no_browser:
            webbrowser.open(url) if args.browser else open_app_window(url)
        return
    if other is not None:
        print(f"เจอตัวรุ่น {other} เปิดค้างอยู่ — ปิดตัวเก่าแล้วเปิดรุ่น {__version__} แทน")
        if not replace_old_instance(args.port):
            message_box(f"ปิด Bit2gether/helloBit Rig รุ่น {other} ที่เปิดค้างอยู่ไม่สำเร็จ — กดปุ่มปิดโปรแกรมในตัวเก่าก่อน แล้วเปิดใหม่")
            return
    try:
        server = Server(("0.0.0.0" if args.lan else "127.0.0.1", args.port), Handler)
    except OSError:
        message_box(f"พอร์ต {args.port} ถูกโปรแกรมอื่นใช้อยู่ ลองปิด Bit2gether ตัวเก่า หรือรีสตาร์ทเครื่อง")
        return
    SERVER = server

    RIG = Rig()
    threading.Thread(target=RIG.supervise, daemon=True).start()
    print(f"Bit2gether เปิดที่ {url}" + ("" if WINDOWLESS else "  (กด Ctrl+C เพื่อปิดและหยุดขุด)"))
    if args.lan:
        try:
            ip = socket.gethostbyname(socket.gethostname())
            print(f"มือถือในวง Wi-Fi เดียวกันเปิดดูได้ที่ http://{ip}:{args.port} (ดูอย่างเดียว)")
        except OSError:
            pass
    if args.start:
        print(RIG.start()[1])
    if not args.no_browser:
        webbrowser.open(url) if args.browser else open_app_window(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        RIG.stop("ปิดโปรแกรม")
        RIG.history.save()


if __name__ == "__main__":
    main()
