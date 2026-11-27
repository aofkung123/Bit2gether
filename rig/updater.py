"""อัปเดตโปรแกรม Bit2gether

สองทาง:
1. จากไฟล์ zip (ผู้ใช้เลือกไฟล์ในแอป) — ไม่ต้องมีเซิร์ฟเวอร์
2. ออนไลน์ — settings["update_url"] ชี้ไปที่ไฟล์ข้อมูลรุ่นล่าสุด (latest.json) หรือ GitHub Releases API
   ดาวน์โหลดผ่าน HTTPS และตรวจ SHA256 ก่อนติดตั้งทุกครั้ง

การติดตั้ง: แตกไฟล์ทับเฉพาะ rig/, Bit2gether.cmd, bit2gether.sh, README.md (ไม่แตะ rig_data)
แล้วเปิดตัวใหม่ — ตัวใหม่จะเห็นว่ารุ่นที่เปิดอยู่ต่างกัน จึงสั่งตัวเก่าปิดเองแล้วทำงานต่อ
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import PurePosixPath

from . import __version__
from .settings import ROOT

UA = {"User-Agent": "Bit2gether-updater"}
TOP = "Bit2gether/"
ALLOWED = ("rig/", "Bit2gether.cmd", "bit2gether.sh", "README.md")
MAX_ZIP = 50 * 1024 * 1024


def vtuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "0")[:3]) or (0,)


def newer(a: str, b: str) -> bool:
    """a ใหม่กว่า b ไหม"""
    return vtuple(a) > vtuple(b)


def zip_version(data: bytes) -> str:
    """อ่านเวอร์ชันจากไฟล์ zip ของ Bit2gether (และตรวจว่าเป็นแพ็กเกจของโปรแกรมนี้จริง)"""
    if len(data) > MAX_ZIP:
        raise ValueError("ไฟล์ใหญ่เกินไป")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("ไม่ใช่ไฟล์ zip")
    names = z.namelist()
    if f"{TOP}rig/__init__.py" not in names or f"{TOP}rig/__main__.py" not in names:
        raise ValueError("ไม่ใช่ไฟล์อัปเดตของ Bit2gether (ต้องเป็น zip ที่มีโฟลเดอร์ Bit2gether/rig)")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', z.read(f"{TOP}rig/__init__.py").decode("utf-8", "replace"))
    if not m:
        raise ValueError("อ่านเวอร์ชันในไฟล์ไม่ได้")
    return m.group(1)


def install_zip(data: bytes, allow_same: bool = False) -> str:
    """แตกไฟล์อัปเดตทับโปรแกรม คืนเวอร์ชันที่ติดตั้ง"""
    ver = zip_version(data)
    if not newer(ver, __version__) and not (allow_same and ver == __version__):
        raise ValueError(f"ไฟล์นี้เป็นรุ่น {ver} ไม่ใหม่กว่ารุ่นที่ใช้อยู่ ({__version__})")
    z = zipfile.ZipFile(io.BytesIO(data))
    root = ROOT.resolve()
    written = 0
    for info in z.infolist():
        if info.is_dir() or not info.filename.startswith(TOP):
            continue
        rel = info.filename[len(TOP):]
        if not rel.startswith(ALLOWED):
            continue  # ไม่แตะ rig_data หรือไฟล์อื่น
        parts = PurePosixPath(rel).parts
        if any(p in ("..", "") for p in parts) or PurePosixPath(rel).is_absolute():
            continue
        target = (root / rel).resolve()
        if root not in target.parents:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(z.read(info))
        written += 1
    cache = root / "rig" / "__pycache__"
    if cache.exists():
        for f in cache.iterdir():
            try:
                f.unlink()
            except OSError:
                pass
    if not written:
        raise ValueError("ไม่มีไฟล์โปรแกรมในไฟล์ zip")
    return ver


def _get(url: str, timeout: float = 30, limit: int = MAX_ZIP) -> bytes:
    if not url.lower().startswith("https://"):
        raise ValueError("ที่อยู่อัปเดตต้องเป็น https://")
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("ไฟล์ใหญ่เกินไป")
    return data


def check(update_url: str) -> dict:
    """ดูรุ่นล่าสุดจาก latest.json หรือ GitHub Releases API → {version, url, sha256, notes}"""
    if not update_url:
        raise ValueError("ยังไม่ได้ตั้งที่อยู่สำหรับเช็กอัปเดต (หน้าตั้งค่า)")
    d = json.loads(_get(update_url, limit=2_000_000))
    if "tag_name" in d:  # GitHub Releases: ต้องมีไฟล์ Bit2gether-x.zip และ .sha256 แนบไว้
        assets = {a["name"]: a["browser_download_url"] for a in d.get("assets", [])}
        zname = next((n for n in assets if n.startswith("Bit2gether-") and n.endswith(".zip")), None)
        if not zname:
            raise ValueError("ใน release ไม่มีไฟล์ Bit2gether-x.y.z.zip")
        sha = None
        if zname + ".sha256" in assets:
            sha = _get(assets[zname + ".sha256"], limit=10_000).decode().split()[0]
        return {"version": d["tag_name"].lstrip("v"), "url": assets[zname], "sha256": sha, "notes": d.get("body") or ""}
    for k in ("version", "url", "sha256"):
        if not d.get(k):
            raise ValueError(f"ไฟล์ข้อมูลอัปเดตไม่มี {k}")
    return {"version": str(d["version"]), "url": d["url"], "sha256": d["sha256"], "notes": d.get("notes", "")}


def download_and_install(info: dict) -> str:
    if not info.get("sha256"):
        raise ValueError("ไม่มีค่า SHA256 ให้ตรวจ — ไม่ติดตั้ง")
    data = _get(info["url"])
    actual = hashlib.sha256(data).hexdigest()
    if actual.lower() != info["sha256"].lower():
        raise ValueError(f"SHA256 ไม่ตรง! ไม่ติดตั้ง (คาด {info['sha256'][:12]}… ได้ {actual[:12]}…)")
    return install_zip(data)


def restart(start_mining: bool) -> None:
    """เปิดตัวใหม่ (pythonw ไม่มีหน้าต่างดำ) — ตัวใหม่จะสั่งตัวนี้ปิดเอง"""
    exe = sys.executable
    if os.name == "nt":
        pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(pyw):
            exe = pyw
    args = [exe, "-m", "rig", "--no-browser"] + (["--start"] if start_mining else [])
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(args, cwd=str(ROOT), creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=(os.name != "nt"))
    time.sleep(0.2)
