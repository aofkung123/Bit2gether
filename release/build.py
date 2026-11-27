"""สร้างไฟล์ zip สำหรับแจก helloBit Rig (ไม่มีข้อมูลส่วนตัวของเครื่องนี้ติดไป)

    python release/build.py   →   dist/helloBit-Rig-<เวอร์ชัน>.zip
"""

from __future__ import annotations

import re
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from rig import __version__  # noqa: E402

FOLDER = "Bit2gether"
INCLUDE = [
    ("rig", "rig"),
    ("start-rig.cmd", "Bit2gether.cmd"),
    ("start-rig.sh", "bit2gether.sh"),
    ("release/อ่านก่อนใช้.md", "README.md"),
]
SKIP_DIRS = {"__pycache__", "rig_data"}
# กันข้อมูลส่วนตัวหลุดไปกับไฟล์แจก: Monero/Bitcoin address และชื่อเครื่อง
PRIVATE = [re.compile(r"\b[48][1-9A-HJ-NP-Za-km-z]{94}\b"), re.compile(r"\bbc1[02-9ac-hj-np-z]{25,62}\b")]


def files():
    for src, dest in INCLUDE:
        p = ROOT / src
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and not (set(f.relative_to(ROOT).parts) & SKIP_DIRS) and f.suffix != ".pyc":
                    yield f, f"{dest}/{f.relative_to(p).as_posix()}"
        else:
            yield p, dest


def main() -> None:
    out = ROOT / "dist" / f"{FOLDER}-{__version__}.zip"
    out.parent.mkdir(exist_ok=True)
    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f, name in files():
            data = f.read_bytes()
            if f.suffix in {".py", ".html", ".md", ".cmd", ".sh", ".json"}:
                text = data.decode("utf-8")
                for pat in PRIVATE:
                    if pat.search(text):
                        raise SystemExit(f"หยุด! เจอ address ใน {f.relative_to(ROOT)} — ลบออกก่อนแจก")
                if f.suffix == ".cmd":   # cmd ของ Windows ต้องขึ้นบรรทัดแบบ CRLF
                    text = text.replace("\r\n", "\n").replace("\n", "\r\n")
                elif f.suffix == ".sh":
                    text = text.replace("\r\n", "\n")
                data = text.encode("utf-8")
            # ใส่วันเวลาจริงของไฟล์ (ไม่อย่างนั้นเป็น 1980 แล้ว Python อาจใช้ไฟล์ cache เก่าตอนอัปเกรดทับ)
            info = zipfile.ZipInfo(f"{FOLDER}/{name}", date_time=time.localtime(f.stat().st_mtime)[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if f.suffix == ".sh" else 0o644) << 16
            z.writestr(info, data)
            count += 1
    print(f"สร้าง {out.relative_to(ROOT)} ({count} ไฟล์, {out.stat().st_size / 1024:.0f} KB)")
    # ไฟล์สำหรับระบบอัปเดต: SHA256 และ latest.json (อัปโหลดคู่กับ zip)
    import hashlib, json
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    (out.parent / (out.name + ".sha256")).write_text(f"{sha}  {out.name}\n", encoding="utf-8")
    base = (sys.argv[sys.argv.index("--base-url") + 1].rstrip("/") + "/") if "--base-url" in sys.argv else ""
    notes = sys.argv[sys.argv.index("--notes") + 1] if "--notes" in sys.argv else ""
    (out.parent / "latest.json").write_text(json.dumps(
        {"version": __version__, "url": base + out.name, "sha256": sha, "notes": notes}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"SHA256 {sha[:16]}… · latest.json{' (ใส่ --base-url เพื่อให้ลิงก์ดาวน์โหลดครบ)' if not base else ''}")


if __name__ == "__main__":
    main()
