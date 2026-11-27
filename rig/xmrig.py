"""จัดการ XMRig: หา/ติดตั้ง (ตรวจ SHA256), เขียน config, เริ่ม/หยุด, อ่านสถิติจาก API ของ XMRig"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import platform
import subprocess
import tarfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from .settings import DATA, ROOT

API_PORT = 18089  # คนละพอร์ตกับ mine-xmr.cmd (18088) จะได้ไม่ชนกัน
UA = {"User-Agent": "Bit2gether"}
EXE = "xmrig.exe" if os.name == "nt" else "xmrig"


# ---------------------------------------------------------------- หา / ติดตั้ง

def asset_suffix() -> str | None:
    """ชื่อท้ายไฟล์ release ของ XMRig ที่ตรงกับเครื่องนี้"""
    system, machine = platform.system(), platform.machine().lower()
    arm = machine in ("arm64", "aarch64")
    if system == "Windows":
        return "windows-arm64.zip" if arm else "windows-x64.zip"
    if system == "Darwin":
        return "macos-arm64.tar.gz" if arm else "macos-x64.tar.gz"
    if system == "Linux" and not arm:
        return "linux-static-x64.tar.gz"
    return None  # Linux ARM ฯลฯ ต้องคอมไพล์เอง


def find(custom: str = "") -> Path | None:
    candidates = []
    if custom:
        candidates.append(Path(custom))
    candidates += sorted((DATA / "xmrig").glob(f"*/{EXE}"), reverse=True)
    candidates.append(ROOT / "tools" / "xmrig" / EXE)
    for c in candidates:
        if c.is_file():
            return c
    return None


def version(path: Path) -> str:
    try:
        out = subprocess.run([str(path), "--version"], capture_output=True, text=True, timeout=15,
                             creationflags=_no_window()).stdout
        return out.splitlines()[0].strip() if out else "?"
    except (OSError, subprocess.SubprocessError):
        return "รันไม่ได้"


def _get(url: str, timeout: float = 60) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def install(progress=lambda msg: None) -> Path:
    """ดาวน์โหลด XMRig ตัวล่าสุดจาก GitHub ทางการ ตรวจ SHA256 แล้วแตกไฟล์ไว้ใน rig_data/xmrig"""
    suffix = asset_suffix()
    if not suffix:
        raise RuntimeError(f"ยังไม่มี XMRig สำเร็จรูปสำหรับ {platform.system()} {platform.machine()}")
    progress("กำลังดูเวอร์ชันล่าสุดจาก GitHub…")
    rel = json.loads(_get("https://api.github.com/repos/xmrig/xmrig/releases/latest"))
    tag = rel["tag_name"]
    assets = {a["name"]: a["browser_download_url"] for a in rel["assets"]}
    name = next((n for n in assets if n.endswith(suffix)), None)
    if not name or "SHA256SUMS" not in assets:
        raise RuntimeError(f"ไม่พบไฟล์ {suffix} ใน release {tag}")

    sums = _get(assets["SHA256SUMS"]).decode()
    expected = next((ln.split()[0].lower() for ln in sums.splitlines() if ln.strip().endswith(name)), None)
    if not expected:
        raise RuntimeError("ไม่พบ checksum ของไฟล์ใน SHA256SUMS")

    progress(f"กำลังดาวน์โหลด {name}…")
    blob = _get(assets[name], timeout=300)
    actual = hashlib.sha256(blob).hexdigest()
    if actual != expected:
        raise RuntimeError(f"SHA256 ไม่ตรง! ไม่ติดตั้ง (คาด {expected[:16]}… ได้ {actual[:16]}…)")
    progress("SHA256 ตรงกับที่ทีม XMRig ประกาศ ✔ กำลังแตกไฟล์…")

    dest = DATA / "xmrig" / tag.lstrip("v")
    dest.mkdir(parents=True, exist_ok=True)
    archive = DATA / "xmrig" / name
    archive.write_bytes(blob)
    if name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for m in z.infolist():
                target = (dest / Path(m.filename).name)
                if m.is_dir() or not Path(m.filename).name:
                    continue
                target.write_bytes(z.read(m))  # แตกแบบแบน ป้องกัน path แปลก ๆ ใน zip
    else:
        with tarfile.open(archive) as t:
            for m in t.getmembers():
                if not m.isfile():
                    continue
                f = t.extractfile(m)
                target = dest / Path(m.name).name
                target.write_bytes(f.read())
                if Path(m.name).name == EXE:
                    target.chmod(0o755)
    archive.unlink()

    exe = dest / EXE
    time.sleep(2)  # ให้แอนตี้ไวรัสสแกนก่อน
    if not exe.is_file():
        raise RuntimeError("Windows Defender กักไฟล์ XMRig ไว้ — กดปุ่ม 'อนุญาต XMRig ใน Defender' บนแดชบอร์ด")
    progress(f"ติดตั้ง XMRig {tag} เรียบร้อย")
    return exe


# ---------------------------------------------------------------- config / process

UNMINEABLE_POOL = "rx.unmineable.com:443"   # TLS


def pool_entry(s: dict) -> dict:
    """XMR → MoneroOcean (address ตรง ๆ) · เหรียญอื่น → unMineable (user = COIN:ADDRESS.WORKER)"""
    coin = (s.get("coin") or "XMR").upper()
    if coin == "XMR":
        return {"algo": "rx/0", "url": s["pool"], "user": s["address"], "pass": s["worker"],
                "keepalive": True, "tls": bool(s["tls"]), "enabled": True}
    return {"algo": "rx/0", "url": UNMINEABLE_POOL, "user": f"{coin}:{s['address']}.{s['worker']}", "pass": "x",
            "keepalive": True, "tls": True, "enabled": True}


def pool_label(s: dict) -> str:
    return s["pool"] if (s.get("coin") or "XMR").upper() == "XMR" else UNMINEABLE_POOL


def write_config(s: dict) -> Path:
    cfg = {
        "autosave": False,
        "colors": False,
        "title": False,
        "http": {"enabled": True, "host": "127.0.0.1", "port": API_PORT, "access-token": None, "restricted": True},
        "randomx": {"init": -1, "mode": "auto", "1gb-pages": False, "rdmsr": False, "wrmsr": False, "numa": True},
        "cpu": {"enabled": True, "huge-pages": True, "huge-pages-jit": False, "priority": 1, "yield": True,
                "max-threads-hint": int(s["threads_hint"]), "asm": True},
        "opencl": {"enabled": False},
        "cuda": {"enabled": False},
        "donate-level": 1,
        "pools": [pool_entry(s)],
        "print-time": 60,
        "retries": 5,
        "retry-pause": 5,
    }
    DATA.mkdir(exist_ok=True)
    path = DATA / "xmrig-rig.json"
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return path


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


# ให้ XMRig ปิดตามเสมอเมื่อโปรแกรมนี้ปิด (แม้ถูกปิดกะทันหัน) จะได้ไม่มีตัวขุดค้างอยู่เบื้องหลัง
_job_handle = None


def _bind_to_parent(proc: subprocess.Popen) -> None:
    global _job_handle
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in
                    ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                     "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.OpenProcess.restype = wintypes.HANDLE
    if _job_handle is None:
        job = k32.CreateJobObjectW(None, None)
        info = EXTENDED()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
        _job_handle = job
    handle = k32.OpenProcess(0x0101, False, proc.pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
    if handle:
        k32.AssignProcessToJobObject(wintypes.HANDLE(_job_handle), wintypes.HANDLE(handle))
        k32.CloseHandle(wintypes.HANDLE(handle))


def _linux_pdeathsig():
    """Linux: ส่ง SIGTERM ให้ XMRig เมื่อโปรเซสแม่ตาย"""
    try:
        import ctypes, signal
        ctypes.CDLL("libc.so.6").prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except Exception:
        pass


class Process:
    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.started_at: float | None = None
        self.log = collections.deque(maxlen=300)
        self.died_fast = 0  # XMRig ถูกปิดทันทีหลังเปิด (ไม่มีข้อความเลย) ติดกันกี่ครั้ง — มักเป็นแอนตี้ไวรัส
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, exe: Path, s: dict) -> None:
        with self._lock:
            if self.running:
                return
            cfg = write_config(s)
            self.log.append(f"[rig] เริ่ม {exe.name} → {pool_label(s)} · รับเป็น {s.get('coin', 'XMR')} (worker {s['worker']})")
            self.proc = subprocess.Popen(
                [str(exe), f"--config={cfg}", "--no-color"],
                cwd=str(exe.parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=_no_window(),
                preexec_fn=_linux_pdeathsig if platform.system() == "Linux" else None,
            )
            try:
                _bind_to_parent(self.proc)
            except Exception as e:
                self.log.append(f"[rig] คำเตือน: ผูก XMRig กับโปรแกรมไม่สำเร็จ ({e}) ถ้าปิดโปรแกรมกะทันหันให้เช็กว่า XMRig ปิดแล้ว")
            self.started_at = time.time()
            threading.Thread(target=self._pump, args=(self.proc,), daemon=True).start()

    def _pump(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        t0, lines = time.time(), 0
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                lines += 1
                self.log.append(line)
        code = proc.wait()
        if lines == 0 and time.time() - t0 < 15:
            self.died_fast += 1
        elif lines:
            self.died_fast = 0
        self.log.append(f"[rig] XMRig หยุดทำงาน (exit {code})")

    def stop(self, reason: str = "") -> None:
        with self._lock:
            if not self.running:
                return
            self.log.append(f"[rig] หยุดขุด{(' — ' + reason) if reason else ''}")
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.started_at = None


def summary() -> dict | None:
    """อ่านสถิติสดจาก API ของ XMRig (เฉพาะ 127.0.0.1)"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{API_PORT}/2/summary", timeout=2) as r:
            return json.loads(r.read())
    except (OSError, ValueError):
        return None
