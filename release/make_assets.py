"""สร้างไฟล์ภาพของแอปจากต้นฉบับที่ผู้ใช้ให้มา (รันครั้งเดียวตอนอัปเดตภาพ)

    python release/make_assets.py <logo.webp> <sprite-sheet.webp>

- logo  → rig/static/assets/logo.png (ครอปขอบใส) และ favicon.png
- sprite sheet 30 เฟรม (6×5 พร้อมกรอบและป้าย "Frame XX") → rig/static/assets/miner.png
  ตัดทีละเฟรม ลบป้าย ลบพื้นหลังเทาและเส้นกรอบฟ้าให้โปร่งใส แล้วเรียงเป็นแถบแนวนอน
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "rig" / "static" / "assets"

# ตำแหน่งด้านในกรอบของแต่ละเฟรม (วัดจากเส้นกรอบสีฟ้าในภาพต้นฉบับ 1376×768)
COLS = [(43, 233), (264, 453), (483, 673), (703, 893), (921, 1112), (1141, 1332)]
ROWS = [(109, 210), (240, 342), (371, 473), (503, 604), (634, 736)]
HEADROOM = 26          # เผื่อด้านบนให้ปลายจอบที่ยื่นพ้นกรอบ
LABEL_BAND = (0, 22)   # แถบด้านบนของแต่ละเฟรมที่มีป้าย "Frame XX" ของแถวก่อน
LABEL_HALF_W = 36


def make_logo(src: Path) -> None:
    im = Image.open(src).convert("RGBA")
    bbox = im.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    im = im.crop(bbox)
    im.thumbnail((640, 640), Image.LANCZOS)
    im.save(OUT / "logo.webp", quality=90, method=6)
    fav = im.copy()
    fav.thumbnail((128, 128), Image.LANCZOS)
    fav.save(OUT / "favicon.png", optimize=True)
    print("logo", im.size)


def key_out(cell: Image.Image, bg: tuple[int, int, int]) -> Image.Image:
    """พื้นหลังเทาและเส้นฟ้า → โปร่งใส (ขอบนุ่ม)"""
    cell = cell.convert("RGBA")
    px = cell.load()
    w, h = cell.size
    for y in range(h):
        for x in range(w):
            r, g, b, _ = px[x, y]
            d = ((r - bg[0]) ** 2 + (g - bg[1]) ** 2 + (b - bg[2]) ** 2) ** 0.5
            is_cyan = b > r + 22 and g > r + 12 and b > 165 and r < 190
            if is_cyan or d < 20:
                px[x, y] = (r, g, b, 0)
            elif d < 42:
                px[x, y] = (r, g, b, int(255 * (d - 20) / 22))
    return cell


def make_sprite(src: Path) -> None:
    im = Image.open(src).convert("RGB")
    bg = im.getpixel((20, 20))
    frames = []
    for row, (top, bottom) in enumerate(ROWS):
        for left, right in COLS:
            cell = im.crop((left, top - HEADROOM, right, bottom - 1)).copy()   # ไม่เอาเส้นกรอบล่าง
            cx = (right - left) // 2
            # ล้างขอบบน: 4 px แรกมีเส้นกรอบล่างของแถวก่อน แถวแรกล้าง 12 px (เศษตัวหนังสือหัวภาพ) โดยไม่โดนหมวก
            for y in range(12 if row == 0 else 4):
                for x in range(cell.width):
                    cell.putpixel((x, y), bg)
            # ลบป้าย "Frame XX" ของแถวก่อนหน้าที่ติดมาด้านบน
            for y in range(*LABEL_BAND):
                for x in range(max(0, cx - LABEL_HALF_W), min(cell.width, cx + LABEL_HALF_W)):
                    cell.putpixel((x, y), bg)
            frame = key_out(cell, bg)
            # เส้นกรอบบนของเฟรมเอง (อยู่ในส่วนที่เผื่อไว้): ลบเฉพาะพิกเซลเทาฟ้าอ่อน ไม่แตะหมวกเหลือง/ด้ามจอบ
            fp = frame.load()
            for y in range(HEADROOM - 5, min(frame.height, HEADROOM + 2)):
                for x in range(frame.width):
                    r, g, b_, a_ = fp[x, y]
                    if a_ and r > 135 and b_ >= r - 8:
                        fp[x, y] = (r, g, b_, 0)
            frames.append(frame)
    fw = max(f.width for f in frames)
    fh = max(f.height for f in frames)
    strip = Image.new("RGBA", (fw * len(frames), fh), (0, 0, 0, 0))
    for i, f in enumerate(frames):
        strip.paste(f, (i * fw, fh - f.height), f)
    strip.save(OUT / "miner.webp", quality=88, method=6)
    (OUT / "miner.json").write_text(f'{{"frames": {len(frames)}, "w": {fw}, "h": {fh}}}\n', encoding="utf-8")
    print("sprite", len(frames), "frames", fw, "x", fh)


def main() -> None:
    """python release/make_assets.py [--logo logo.webp] [--sheet sheet.webp] [--gifs a.gif b.gif ...]"""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--logo"); ap.add_argument("--sheet"); ap.add_argument("--gifs", nargs="*")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if a.logo:
        make_logo(Path(a.logo))
    if a.sheet:
        make_sprite(Path(a.sheet))
    if a.gifs:
        make_gif_strips([Path(g) for g in a.gifs])


def defringe(frame: Image.Image, passes: int = 2) -> Image.Image:
    """ลบพิกเซลขาว/เทาอ่อนที่ติดขอบ (ขอบขาวจากภาพที่เคยอยู่บนพื้นขาว)"""
    frame = frame.convert("RGBA")
    px = frame.load()
    w, h = frame.size
    for _ in range(passes):
        kill = []
        for y in range(h):
            for x in range(w):
                r, g, b, a = px[x, y]
                if a == 0 or min(r, g, b) < 190 or max(r, g, b) - min(r, g, b) > 35:
                    continue
                edge = any(px[nx, ny][3] == 0 for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))
                           if 0 <= nx < w and 0 <= ny < h)
                if edge:
                    kill.append((x, y))
        for x, y in kill:
            r, g, b, _ = px[x, y]
            px[x, y] = (r, g, b, 0)
    return frame


def make_gif_strips(gifs: list[Path]) -> None:
    """GIF แอนิเมชันคนงานหลายแบบ → แถบภาพ miner1..N.webp + miners.json (ขนาดเฟรมเท่ากันทุกแบบ ชิดล่าง)"""
    from PIL import ImageSequence
    import json
    variants = []
    for g in gifs:
        im = Image.open(g)
        frames, durs = [], []
        for f in ImageSequence.Iterator(im):
            durs.append(f.info.get("duration") or 100)
            frames.append(defringe(f.convert("RGBA")))
        variants.append((frames, int(sum(durs) / len(durs))))
    fw = max(f.width for fr, _ in variants for f in fr)
    fh = max(f.height for fr, _ in variants for f in fr)
    meta = []
    for i, (frames, ms) in enumerate(variants, 1):
        strip = Image.new("RGBA", (fw * len(frames), fh), (0, 0, 0, 0))
        for k, f in enumerate(frames):
            strip.paste(f, (k * fw + (fw - f.width) // 2, fh - f.height), f)
        name = f"miner{i}.webp"
        strip.save(OUT / name, quality=90, method=6)
        meta.append({"file": f"assets/{name}", "frames": len(frames), "ms": ms})
    (OUT / "miners.json").write_text(json.dumps({"w": fw, "h": fh, "variants": meta}, indent=1), encoding="utf-8")
    print("gif variants", len(meta), "frame", fw, "x", fh, [m["ms"] for m in meta])


if __name__ == "__main__":
    main()
