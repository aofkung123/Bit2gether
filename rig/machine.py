"""ปรับเครื่องให้เหมาะกับการขุด แล้วคืนค่าเดิมเมื่อเลิกขุด (Windows; ระบบอื่นข้ามไปเฉย ๆ)

ตอนขุด: สลับไปใช้แผนพลังงาน "helloBit Mining"
  - ปิด Turbo Boost → CPU ทำงานที่ความถี่ฐาน ได้ hash ต่อวัตต์ดีขึ้นมาก เครื่องเย็นลง
  - ไม่ให้เครื่องหลับ/hibernate ระหว่างขุด
  - ปิดหน้าจอเมื่อไม่ได้ใช้ 5 นาที
ตอนหยุด / เปิดเกม / ปิดโปรแกรม: คืนแผนพลังงานเดิม (เช่น "ประสิทธิภาพสูง" ที่ใช้เล่นเกม)
"""

from __future__ import annotations

import csv
import ctypes
import io
import json
import os
import re
import subprocess
from pathlib import Path

from .settings import DATA

IS_WINDOWS = os.name == "nt"
MINING_GUID = "f0b17c0e-4865-4c6c-8b17-6d696e696e67"
MINING_NAME = "Bit2gether Mining"
BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
STATE = DATA / "power_state.json"

SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
PERFBOOSTMODE = "be337238-0d82-4146-a960-4f3749d470c7"   # 0 = ปิด Turbo Boost
PROCTHROTTLEMAX = "bc5038f7-23e0-4960-96da-33abaf5935ec"  # 99% = กัน Turbo อีกชั้น
PROCTHROTTLEMIN = "893dee8e-2bef-41e0-89c6-b55d0929964c"
SUB_SLEEP = "238c9fa8-0aad-41ed-83f4-97be242c8f20"
STANDBYIDLE = "29f6c1db-86da-48c5-9fdb-f2b67b1f44da"
HIBERNATEIDLE = "9d7815a6-7ee4-497e-8888-515a05f02364"
SUB_VIDEO = "7516b95f-f776-4464-8c53-06167f40cc99"
VIDEOIDLE = "3c0bc021-c8a8-4e07-a973-6b14cbcb2b7e"

DEFAULT_GAMES = (
    "RobloxPlayerBeta.exe, RobloxStudioBeta.exe, VALORANT-Win64-Shipping.exe, cs2.exe, "
    "FortniteClient-Win64-Shipping.exe, GenshinImpact.exe, League of Legends.exe, r5apex.exe, "
    "GTA5.exe, eldenring.exe, ZenlessZoneZero.exe, StarRail.exe, PUBG-Win64-Shipping.exe"
)


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0


def _powercfg(*args: str) -> str:
    r = subprocess.run(["powercfg", *args], capture_output=True, timeout=20, creationflags=_no_window())
    out = _decode(r.stdout)
    if r.returncode != 0:
        raise RuntimeError(f"powercfg {' '.join(args)} ล้มเหลว: {out.strip() or r.returncode}")
    return out


def _guid(text: str) -> str | None:
    m = re.search(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", text)
    return m.group(0).lower() if m else None


def active_scheme() -> tuple[str | None, str]:
    """(GUID, ชื่อ) ของแผนพลังงานที่ใช้อยู่"""
    if not IS_WINDOWS:
        return None, ""
    raw = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, timeout=20,
                         creationflags=_no_window()).stdout
    text = _decode(raw)
    name = re.search(r"\((.*)\)", text)
    return _guid(text), (name.group(1) if name else "")


def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "mbcs", "cp874"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1")


def ensure_mining_scheme(turbo_off: bool) -> None:
    """สร้าง (ถ้ายังไม่มี) และตั้งค่าแผน helloBit Mining"""
    listing = _decode(subprocess.run(["powercfg", "/list"], capture_output=True, timeout=20,
                                     creationflags=_no_window()).stdout)
    if MINING_GUID not in listing.lower():
        _powercfg("/duplicatescheme", BALANCED, MINING_GUID)
    if MINING_NAME not in listing:   # สร้างใหม่ หรือเปลี่ยนชื่อจากรุ่นเก่า (helloBit Mining)
        _powercfg("/changename", MINING_GUID, MINING_NAME, "แผนพลังงานสำหรับขุด (สร้างโดย Bit2gether)")
    values = [
        (SUB_PROCESSOR, PERFBOOSTMODE, 0 if turbo_off else 1),
        (SUB_PROCESSOR, PROCTHROTTLEMAX, 99 if turbo_off else 100),
        (SUB_PROCESSOR, PROCTHROTTLEMIN, 5),
        (SUB_SLEEP, STANDBYIDLE, 0),
        (SUB_SLEEP, HIBERNATEIDLE, 0),
        (SUB_VIDEO, VIDEOIDLE, 300),
    ]
    for sub, setting, val in values:
        for mode in ("/setacvalueindex", "/setdcvalueindex"):
            _powercfg(mode, MINING_GUID, sub, setting, str(val))


def apply_mining(turbo_off: bool) -> str:
    """สลับไปแผนขุด จำแผนเดิมไว้คืนทีหลัง คืนข้อความสำหรับ log"""
    if not IS_WINDOWS:
        return "ข้ามการปรับแผนพลังงาน (ไม่ใช่ Windows)"
    prev, prev_name = active_scheme()
    ensure_mining_scheme(turbo_off)
    if prev and prev != MINING_GUID:
        DATA.mkdir(exist_ok=True)
        STATE.write_text(json.dumps({"previous": prev, "name": prev_name}, ensure_ascii=False), encoding="utf-8")
    _powercfg("/setactive", MINING_GUID)
    return f"สลับแผนพลังงาน: {prev_name or prev} → {MINING_NAME} (Turbo {'ปิด' if turbo_off else 'เปิด'})"


def restore() -> str | None:
    """คืนแผนพลังงานเดิม (ถ้าเราเคยสลับไว้)"""
    if not IS_WINDOWS or not STATE.exists():
        return None
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        STATE.unlink(missing_ok=True)
        return None
    cur, _ = active_scheme()
    msg = None
    if cur == MINING_GUID:  # ถ้าผู้ใช้เปลี่ยนไปแผนอื่นเองแล้ว ไม่ไปยุ่ง
        _powercfg("/setactive", st["previous"])
        msg = f"คืนแผนพลังงานเดิม: {st.get('name') or st['previous']}"
    STATE.unlink(missing_ok=True)
    return msg


def remove_mining_scheme() -> None:
    if IS_WINDOWS:
        restore()
        try:
            _powercfg("/delete", MINING_GUID)
        except RuntimeError:
            pass


# ---------------------------------------------------------------- ไฟ / เกม / huge pages

def on_ac_power() -> bool | None:
    """True = เสียบปลั๊ก, False = ใช้แบต, None = ไม่รู้ (เช่น คอมตั้งโต๊ะหรือระบบอื่น)"""
    if not IS_WINDOWS:
        return None

    class SPS(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                    ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                    ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

    s = SPS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return None
    return {0: False, 1: True}.get(s.ACLineStatus)


def running_games(names_csv: str) -> list[str]:
    """ชื่อโปรแกรมเกมจากรายการที่กำลังเปิดอยู่"""
    wanted = {n.strip().lower() for n in names_csv.split(",") if n.strip()}
    if not wanted:
        return []
    if IS_WINDOWS:
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, timeout=20,
                             creationflags=_no_window()).stdout
        names = {row[0].lower() for row in csv.reader(io.StringIO(_decode(out))) if row}
    else:
        out = subprocess.run(["ps", "-A", "-o", "comm="], capture_output=True, text=True, timeout=20).stdout
        names = {Path(line.strip()).name.lower() for line in out.splitlines() if line.strip()}
    return sorted(n for n in wanted if n in names)


def has_lock_memory_privilege() -> bool | None:
    """บัญชีนี้มีสิทธิ์ Lock pages in memory (ใช้ huge pages) แล้วหรือยัง"""
    if not IS_WINDOWS:
        return None
    out = _decode(subprocess.run(["whoami", "/priv"], capture_output=True, timeout=20,
                                 creationflags=_no_window()).stdout)
    return "SeLockMemoryPrivilege" in out


def request_huge_pages(exe: Path, config: Path) -> None:
    """รัน XMRig แบบ admin หนึ่งครั้ง (--dry-run) ให้มันขอสิทธิ์ huge pages เอง ผู้ใช้ต้องกดยืนยัน UAC
    หลังจากนั้นต้องรีสตาร์ทเครื่องหรือออกจากระบบแล้วเข้าใหม่"""
    ps = (f"Start-Process -FilePath '{exe}' -ArgumentList '--dry-run','--config=\"{config}\"' "
          f"-WorkingDirectory '{exe.parent}' -Verb RunAs -Wait")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=300, creationflags=_no_window())


def create_shortcut(dest_dir: str | None = None) -> str:
    """Windows: สร้างทางลัด "helloBit Rig" (เปิดแบบไม่มีหน้าต่างดำ) ไว้บนเดสก์ท็อป"""
    if not IS_WINDOWS:
        raise RuntimeError("รองรับเฉพาะ Windows")
    import sys
    root = Path(__file__).resolve().parent.parent
    pyw = Path(sys.executable).with_name("pythonw.exe")
    if not pyw.exists():
        raise RuntimeError("ไม่พบ pythonw.exe")
    ico = root / "rig" / "static" / "assets" / "app.ico"
    icon = f"{ico},0" if ico.exists() else f"{pyw},0"
    dest = dest_dir or "[Environment]::GetFolderPath('Desktop')"
    dest_expr = dest if dest_dir is None else f"'{dest_dir}'"
    ps = (
        f"$d = {dest_expr}; $l = Join-Path $d 'Bit2gether.lnk'; "
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($l); "
        f"$s.TargetPath = '{pyw}'; $s.Arguments = '-m rig'; $s.WorkingDirectory = '{root}'; "
        f"$s.IconLocation = '{icon}'; $s.Description = 'Bit2gether - ขุดเหรียญด้วย CPU'; $s.Save(); $l"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=30,
                       creationflags=_no_window())
    out = _decode(r.stdout).strip()
    if r.returncode != 0 or not out:
        raise RuntimeError(_decode(r.stderr).strip()[:200] or "powershell ล้มเหลว")
    return out.splitlines()[-1]


# ---------------------------------------------------------------- Windows Defender

def xmrig_detections(folders: list[Path]) -> list[dict]:
    """การตรวจจับของ Defender ที่เกิดกับ xmrig.exe ในโฟลเดอร์ของโปรแกรมนี้เท่านั้น (อ่านได้โดยไม่ต้องเป็น admin)"""
    if not IS_WINDOWS:
        return []
    ps = ("Get-MpThreatDetection | ForEach-Object { [pscustomobject]@{ id = [string]$_.ThreatID; "
          "time = $_.InitialDetectionTime.ToString('s'); res = ($_.Resources -join '|') } } | ConvertTo-Json -Compress")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=30,
                           creationflags=_no_window())
        rows = json.loads(_decode(r.stdout) or "[]")
    except Exception:
        return []
    if isinstance(rows, dict):
        rows = [rows]
    roots = [str(f.resolve()).lower() for f in folders]
    out = []
    for row in rows:
        res = (row.get("res") or "").lower()
        files = [p.split("file:_", 1)[1] for p in res.split("|") if p.startswith("file:_")]
        if any(f.endswith("xmrig.exe") and any(f.startswith(r) for r in roots) for f in files):
            out.append({"id": row["id"], "time": row.get("time"), "file": files[0]})
    return out


def allow_threat_ids(ids: list[str]) -> None:
    """อนุญาตเฉพาะ threat ID ที่ระบุ (เหมือนกด Allow on device) ต้องให้ผู้ใช้กดยืนยัน UAC เอง"""
    ids = sorted({i for i in ids if i.isdigit()})
    if not ids:
        raise RuntimeError("ไม่พบการตรวจจับ XMRig ที่ต้องอนุญาต")
    cmd = (f"Add-MpPreference -ThreatIDDefaultAction_Ids {','.join(ids)} "
           f"-ThreatIDDefaultAction_Actions {','.join(['6'] * len(ids))}")  # 6 = Allow
    ps = (f"$p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden "
          f"-ArgumentList '-NoProfile','-Command','{cmd}'; exit $p.ExitCode")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=300,
                       creationflags=_no_window())
    if r.returncode != 0:
        err = _decode(r.stderr).strip()
        raise RuntimeError("ไม่ได้รับอนุญาต (กดยกเลิกที่หน้าต่างขอสิทธิ์?)" if "canceled" in err.lower() or not err else err[:200])


def allowed_threat_ids() -> set[str]:
    """threat ID ที่ตั้งเป็น Allow ไว้แล้ว (ถ้าอ่านไม่ได้จะได้เซตว่าง)"""
    if not IS_WINDOWS:
        return set()
    ps = ("$p = Get-MpPreference; $i = @($p.ThreatIDDefaultAction_Ids); $a = @($p.ThreatIDDefaultAction_Actions); "
          "for ($k = 0; $k -lt $i.Count; $k++) { if ($a[$k] -eq 6) { $i[$k] } }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=30,
                           creationflags=_no_window())
        return {ln.strip() for ln in _decode(r.stdout).splitlines() if ln.strip().isdigit()}
    except Exception:
        return set()
