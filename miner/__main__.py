"""helloBit miner — เครื่องขุด Bitcoin แบบเขียนเองทั้งหมด (CPU)

ใช้งาน
    python -m miner --bench                 วัดความเร็ว ไม่ต่อเน็ต
    python -m miner --address bc1q...       ขุดจริงกับ pool
    python -m miner                         อ่านค่าจาก config.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import queue
import sys
import time
from pathlib import Path

from .address import address_to_script
from .stratum import StratumClient, StratumError
from .work import Job, bits_to_target, difficulty_to_target, target_to_difficulty
from .worker import MinerPool, Work

log = logging.getLogger("miner")
ROOT = Path(__file__).resolve().parent.parent

DEFAULTS = {
    "pool": "public-pool.io:21496",
    "address": "",
    "worker": "helloBit",
    "password": "x",
    "threads": 0,  # 0 = ครึ่งหนึ่งของเธรด (โน้ตบุ๊กใช้ทุกเธรดแล้วร้อนจนช้าลง)
    "difficulty": 0.001,
    "verify_payout": True,
}



def human_rate(h: float) -> str:
    for unit in ("H/s", "KH/s", "MH/s", "GH/s", "TH/s"):
        if h < 1000:
            return f"{h:.1f} {unit}"
        h /= 1000
    return f"{h:.1f} PH/s"


def load_config(args: argparse.Namespace) -> dict:
    cfg = dict(DEFAULTS)
    path = Path(args.config) if args.config else ROOT / "config.json"
    if path.exists():
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    for key in DEFAULTS:
        val = getattr(args, key, None)
        if val not in (None, ""):
            cfg[key] = val
    if not cfg["threads"]:
        cfg["threads"] = max(1, (os.cpu_count() or 2) // 2)
    return cfg


# ---------------------------------------------------------------- bench

def bench(threads: int, seconds: float) -> None:
    """วัดความเร็วด้วยงานปลอม (เป้ายากมาก จะไม่เจออะไร แค่นับ hash)"""
    job = Job("bench", "00" * 32, "01" * 40, "02" * 40, (), "20000000", "1703a30c", "65000000", True)
    pool = MinerPool(threads)
    pool.start()
    pool.set_work(Work(job, "00000000", 4, share_target=1, block_target=1))
    print(f"วัดความเร็ว {threads} คอร์ เป็นเวลา {seconds:.0f} วินาที ...")
    time.sleep(4)  # รอให้ทุกโปรเซสเริ่ม (Windows เปิดโปรเซสช้า)
    h0, t0 = pool.total_hashes(), time.time()
    last_h, last_t = h0, t0
    while time.time() - t0 < seconds:
        time.sleep(min(5, max(0.1, seconds - (time.time() - t0))))
        h, t = pool.total_hashes(), time.time()
        print(f"  {t - t0:5.0f}s  {human_rate((h - last_h) / (t - last_t))}")
        last_h, last_t = h, t
    rate = (pool.total_hashes() - h0) / (time.time() - t0)
    pool.shutdown()
    print(f"ความเร็ว: {human_rate(rate)}  ({human_rate(rate / threads)} ต่อคอร์)")
    diff1_seconds = (1 << 32) / rate
    print(f"เวลาเฉลี่ยต่อ share ที่ difficulty 1: {diff1_seconds / 60:.0f} นาที")


# ---------------------------------------------------------------- mining

class Miner:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        host, port = cfg["pool"].rsplit(":", 1)
        self.host, self.port = host, int(port)
        self.username = f"{cfg['address']}.{cfg['worker']}" if cfg["worker"] else cfg["address"]
        self.pool = MinerPool(int(cfg["threads"]))
        self.client: StratumClient | None = None
        self.job: Job | None = None
        self.accepted = 0
        self.rejected = 0
        self.blocks = 0
        self.best_diff = 0.0
        self.payout_script = address_to_script(cfg["address"])
        self.payout_verified = False
        self.done = asyncio.Event()

    def _push_work(self) -> None:
        if not (self.client and self.job):
            return
        c = self.client
        self.pool.set_work(
            Work(
                job=self.job,
                extranonce1=c.extranonce1,
                extranonce2_size=c.extranonce2_size,
                share_target=difficulty_to_target(c.difficulty),
                block_target=bits_to_target(self.job.nbits),
            )
        )

    def _on_notify(self, params: list) -> None:
        job = Job.from_notify(params)
        pays_us = self.payout_script.hex() in (job.coinb1 + job.coinb2).lower()
        if self.cfg.get("verify_payout", True) and not pays_us:
            log.error(
                "งาน #%s ไม่ได้จ่ายรางวัลเข้า address ของคุณ! ไม่ขุดงานนี้ "
                "(ถ้าตั้งใจใช้ pool แบบแบ่งรางวัล ให้ตั้ง verify_payout เป็น false)", job.job_id,
            )
            return
        if pays_us and not self.payout_verified:
            log.info("ตรวจแล้ว: coinbase ของ pool จ่ายรางวัลเข้า %s ✔", self.cfg["address"])
            self.payout_verified = True
        self.job = job
        log.info("งานใหม่ #%s%s", job.job_id, " (บล็อกใหม่)" if job.clean_jobs else "")
        self._push_work()

    def _on_difficulty(self, _diff: float) -> None:
        self._push_work()

    async def _submit_loop(self) -> None:
        while True:
            try:
                found = self.pool.found_q.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.05)
                continue
            if self.client is None or self.job is None:
                continue
            diff = target_to_difficulty(int(found.hash_hex, 16))
            self.best_diff = max(self.best_diff, diff)
            if found.is_block:
                log.warning("!!! เจอบล็อก !!! hash=%s", found.hash_hex)
            try:
                ok = await self.client.submit(found.job_id, found.extranonce2, found.ntime, found.nonce_hex)
            except (StratumError, asyncio.TimeoutError, ConnectionError) as e:
                ok = False
                log.warning("share ถูกปฏิเสธ: %s", e)
            if ok:
                self.accepted += 1
                self.blocks += found.is_block
                log.info("share ผ่าน ✔ (diff %.4g) hash=%s…", diff, found.hash_hex[:20])
                if self.cfg.get("max_shares") and self.accepted >= self.cfg["max_shares"]:
                    self.done.set()
            else:
                self.rejected += 1

    async def _stats_loop(self, every: float = 15) -> None:
        last_h, last_t = self.pool.total_hashes(), time.time()
        while True:
            await asyncio.sleep(every)
            h, t = self.pool.total_hashes(), time.time()
            rate = (h - last_h) / (t - last_t)
            last_h, last_t = h, t
            diff = self.client.difficulty if self.client else 0
            log.info(
                "ความเร็ว %s | share ผ่าน %d ไม่ผ่าน %d | diff %.4g | ดีที่สุด %.4g",
                human_rate(rate), self.accepted, self.rejected, diff, self.best_diff,
            )

    async def run(self) -> None:
        self.pool.start()
        tasks = [asyncio.create_task(self._submit_loop()), asyncio.create_task(self._stats_loop())]
        backoff = 5
        try:
            while True:
                client = StratumClient(
                    self.host, self.port, self.username, self.cfg["password"],
                    suggest_difficulty=float(self.cfg["difficulty"]) or None,
                )
                client.on_notify = self._on_notify
                client.on_difficulty = self._on_difficulty
                self.client = client
                try:
                    await client.connect()
                    backoff = 5
                    self._push_work()
                    closed = asyncio.create_task(client.wait_closed())
                    stop = asyncio.create_task(self.done.wait())
                    await asyncio.wait({closed, stop}, return_when=asyncio.FIRST_COMPLETED)
                    if self.done.is_set():
                        closed.cancel()
                        return
                    stop.cancel()
                except (OSError, StratumError, asyncio.TimeoutError, ValueError, TypeError, IndexError) as e:
                    log.error("เชื่อมต่อไม่ได้: %s", e)
                finally:
                    await client.close()
                    self.client = None
                log.info("ลองเชื่อมต่อใหม่ใน %d วินาที", backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 120)
        finally:
            for t in tasks:
                t.cancel()
            self.pool.shutdown()


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m miner", description="helloBit — CPU Bitcoin miner")
    p.add_argument("--address", help="BTC address ของคุณ (รับรางวัล)")
    p.add_argument("--pool", help="host:port (ค่าเริ่มต้น public-pool.io:21496)")
    p.add_argument("--worker", help="ชื่อเครื่อง")
    p.add_argument("--password")
    p.add_argument("--threads", type=int, help="จำนวนคอร์ที่ใช้")
    p.add_argument("--difficulty", type=float, help="difficulty ที่ขอจาก pool")
    p.add_argument("--config", help="ไฟล์ config (ค่าเริ่มต้น config.json)")
    p.add_argument("--bench", nargs="?", const=10, type=float, metavar="SEC", help="วัดความเร็ว")
    p.add_argument("--max-shares", type=int, metavar="N", help="หยุดเมื่อ share ผ่านครบ N ครั้ง (ไว้ทดสอบ)")
    p.add_argument("--duration", type=float, metavar="SEC", help="ขุดแค่กี่วินาทีแล้วหยุด (ไว้ทดสอบ)")
    p.add_argument("-v", "--verbose", action="store_true", help="แสดงข้อความ Stratum ทั้งหมด")
    args = p.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )

    cfg = load_config(args)
    if args.bench:
        bench(int(cfg["threads"]), args.bench)
        return
    if not cfg["address"]:
        p.error("ต้องใส่ BTC address: --address bc1q... หรือใส่ใน config.json")
    try:
        address_to_script(cfg["address"])
    except (ValueError, IndexError) as e:
        p.error(f"BTC address ไม่ถูกต้อง ({e}): {cfg['address']}")

    log.info("pool %s | %d คอร์ | address %s", cfg["pool"], cfg["threads"], cfg["address"])
    if args.max_shares:
        cfg["max_shares"] = args.max_shares
    miner = Miner(cfg)
    try:
        asyncio.run(asyncio.wait_for(miner.run(), args.duration) if args.duration else miner.run())
    except (KeyboardInterrupt, asyncio.TimeoutError):
        pass
    log.info("หยุดขุด | share ผ่าน %d ไม่ผ่าน %d | ดีที่สุด diff %.4g", miner.accepted, miner.rejected, miner.best_diff)


if __name__ == "__main__":
    main()
