"""ตัวขุดจริง: วน nonce แล้ว hash ใช้ทุกคอร์ของ CPU ด้วย multiprocessing

เทคนิคเร่งความเร็ว (midstate): header ยาว 80 ไบต์ SHA-256 กินทีละ 64 ไบต์
64 ไบต์แรกไม่เปลี่ยนตาม nonce จึงคำนวณครั้งเดียวแล้ว copy() มาใช้
ทุกรอบเหลือ hash แค่ 16 ไบต์ท้าย + hash รอบสอง
"""

from __future__ import annotations

import hashlib
import multiprocessing as mp
import queue
import struct
from dataclasses import dataclass

from .work import Job, hash_to_hex

MAX_NONCE = 1 << 32
CHUNK = 20_000  # เช็กงานใหม่ทุก ๆ เท่านี้ hash


@dataclass(frozen=True)
class Work:
    """สิ่งที่ส่งให้ worker: งาน + ข้อมูลที่ได้จาก pool"""

    job: Job
    extranonce1: str
    extranonce2_size: int
    share_target: int
    block_target: int


@dataclass(frozen=True)
class Found:
    worker_id: int
    job_id: str
    extranonce2: str
    ntime: str
    nonce_hex: str
    hash_hex: str
    is_block: bool


def scan(prefix76: bytes, start: int, end: int, target: int) -> list[tuple[int, bytes]]:
    """ลอง nonce ตั้งแต่ start ถึง end-1 คืนรายการ nonce ที่ hash ต่ำกว่า target"""
    mid = hashlib.sha256(prefix76[:64])
    tail = prefix76[64:76]
    pack = struct.Struct("<I").pack
    sha256 = hashlib.sha256
    from_bytes = int.from_bytes
    # ถ้าเป้าต่ำกว่า 2^248 แปลว่าไบต์บนสุดของ hash ต้องเป็น 0 เช็กไบต์เดียวก่อนเร็วกว่ามาก
    quick = target < (1 << 248)
    found = []
    for nonce in range(start, end):
        h = mid.copy()
        h.update(tail + pack(nonce))
        d = sha256(h.digest()).digest()
        if quick and d[31]:
            continue
        if from_bytes(d, "little") <= target:
            found.append((nonce, d))
    return found


def _latest(work_q: mp.Queue, current: Work | None, block: bool) -> Work | None:
    """ดึงงานล่าสุดจากคิว (ทิ้งงานเก่าที่ค้าง)"""
    try:
        item = work_q.get(block=block, timeout=1 if block else None)
    except queue.Empty:
        return current
    while True:
        try:
            item = work_q.get_nowait()
        except queue.Empty:
            return item


def worker_main(worker_id: int, n_workers: int, work_q: mp.Queue, found_q: mp.Queue, hash_count, stop) -> None:
    work: Work | None = None
    while not stop.is_set():
        if work is None:
            work = _latest(work_q, None, block=True)
            continue
        current = work
        job = current.job
        # แต่ละ worker ใช้ extranonce2 คนละค่า จะได้ไม่ขุดซ้ำกัน
        en2_counter = worker_id
        restart = False
        while not restart and not stop.is_set():
            en2 = en2_counter.to_bytes(current.extranonce2_size, "big").hex()
            prefix = job.header_prefix(current.extranonce1, en2)
            nonce = 0
            while nonce < MAX_NONCE:
                end = min(nonce + CHUNK, MAX_NONCE)
                for n, d in scan(prefix, nonce, end, current.share_target):
                    found_q.put(
                        Found(
                            worker_id=worker_id,
                            job_id=job.job_id,
                            extranonce2=en2,
                            ntime=job.ntime,
                            nonce_hex=f"{n:08x}",
                            hash_hex=hash_to_hex(d),
                            is_block=int.from_bytes(d, "little") <= current.block_target,
                        )
                    )
                with hash_count.get_lock():
                    hash_count.value += end - nonce
                nonce = end
                newer = _latest(work_q, current, block=False)
                if newer is not current or stop.is_set():
                    work = newer
                    restart = True
                    break
            else:
                # ลองครบ 4 พันล้าน nonce แล้ว เปลี่ยน extranonce2 แล้วเริ่มใหม่
                en2_counter += n_workers


class MinerPool:
    """จัดการ worker หลายโปรเซส"""

    def __init__(self, n_workers: int):
        self.n_workers = n_workers
        self.found_q: mp.Queue = mp.Queue()
        self.stop = mp.Event()
        self.counters = [mp.Value("Q", 0) for _ in range(n_workers)]
        self.queues = [mp.Queue() for _ in range(n_workers)]
        self.procs = [
            mp.Process(
                target=worker_main,
                args=(i, n_workers, self.queues[i], self.found_q, self.counters[i], self.stop),
                daemon=True,
            )
            for i in range(n_workers)
        ]

    def start(self) -> None:
        for p in self.procs:
            p.start()

    def set_work(self, work: Work) -> None:
        for q in self.queues:
            q.put(work)

    def total_hashes(self) -> int:
        return sum(c.value for c in self.counters)

    def shutdown(self) -> None:
        self.stop.set()
        for p in self.procs:
            p.join(timeout=3)
            if p.is_alive():
                p.terminate()
