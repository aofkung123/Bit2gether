"""แกนหลักของการขุด: สร้าง block header จากงานที่ pool ส่งมา และเช็ก hash กับเป้า

ลำดับไบต์ (endianness) คือจุดที่พลาดง่ายที่สุดในการเขียนเครื่องขุด
- Stratum ส่ง version / nbits / ntime มาเป็น hex แบบ big-endian แต่ใน header ต้องเป็น little-endian
- prevhash ใน Stratum สลับไบต์ทีละ 4 ไบต์ (8 word) ต้องกลับทีละ word
- merkle branch และ hash ของ coinbase ใช้ลำดับภายใน (internal byte order) ต่อกันได้เลย
- hash ของ header ต้องอ่านเป็นเลข little-endian ก่อนเทียบกับเป้า
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass

# เป้าของ difficulty 1 (ค่ามาตรฐานของ pool) = 0xFFFF * 2^208
DIFF1_TARGET = 0xFFFF << 208


def sha256d(data: bytes) -> bytes:
    """SHA-256 สองรอบ ใช้ทั้งกับ header และ transaction ของ Bitcoin"""
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()


def hash_to_int(h: bytes) -> int:
    """แปลง hash เป็นตัวเลข (Bitcoin อ่าน hash แบบ little-endian)"""
    return int.from_bytes(h, "little")


def hash_to_hex(h: bytes) -> str:
    """แสดง hash แบบที่ block explorer แสดง (กลับลำดับไบต์)"""
    return h[::-1].hex()


def bits_to_target(nbits_hex: str) -> int:
    """แปลง nbits (รูปแบบย่อของเป้าบล็อก) เป็นตัวเลขเป้าเต็ม"""
    bits = int(nbits_hex, 16)
    exponent = bits >> 24
    mantissa = bits & 0x007FFFFF
    if exponent <= 3:
        return mantissa >> (8 * (3 - exponent))
    return mantissa << (8 * (exponent - 3))


def difficulty_to_target(difficulty: float) -> int:
    """difficulty ของ share -> เป้า (difficulty ยิ่งต่ำ เป้ายิ่งใหญ่ หาง่ายขึ้น)"""
    if difficulty <= 0:
        raise ValueError("difficulty ต้องมากกว่า 0")
    return min(int(DIFF1_TARGET / difficulty), (1 << 256) - 1)


def target_to_difficulty(target: int) -> float:
    return DIFF1_TARGET / target if target else float("inf")


def swap_words(b: bytes) -> bytes:
    """กลับลำดับไบต์ในแต่ละ word ขนาด 4 ไบต์ (ใช้กับ prevhash ของ Stratum)"""
    return b"".join(b[i : i + 4][::-1] for i in range(0, len(b), 4))


def merkle_root(coinbase_hash: bytes, branch: list[str]) -> bytes:
    """ไล่ hash coinbase ขึ้นไปตาม merkle branch ที่ pool ส่งมา จนได้ merkle root"""
    root = coinbase_hash
    for h in branch:
        root = sha256d(root + bytes.fromhex(h))
    return root


@dataclass(frozen=True)
class Job:
    """งานหนึ่งชิ้นจาก mining.notify"""

    job_id: str
    prevhash: str
    coinb1: str
    coinb2: str
    merkle_branch: tuple[str, ...]
    version: str
    nbits: str
    ntime: str
    clean_jobs: bool

    @classmethod
    def from_notify(cls, params: list) -> "Job":
        job_id, prevhash, coinb1, coinb2, branch, version, nbits, ntime, clean = params[:9]
        return cls(job_id, prevhash, coinb1, coinb2, tuple(branch), version, nbits, ntime, bool(clean))

    def coinbase(self, extranonce1: str, extranonce2: str) -> bytes:
        return bytes.fromhex(self.coinb1 + extranonce1 + extranonce2 + self.coinb2)

    def header_prefix(self, extranonce1: str, extranonce2: str) -> bytes:
        """76 ไบต์แรกของ header (ทุกอย่างยกเว้น nonce)"""
        root = merkle_root(sha256d(self.coinbase(extranonce1, extranonce2)), list(self.merkle_branch))
        return build_header_prefix(self.version, self.prevhash, root, self.ntime, self.nbits)


def build_header_prefix(version_hex: str, prevhash_stratum_hex: str, root: bytes, ntime_hex: str, nbits_hex: str) -> bytes:
    return (
        bytes.fromhex(version_hex)[::-1]
        + swap_words(bytes.fromhex(prevhash_stratum_hex))
        + root
        + bytes.fromhex(ntime_hex)[::-1]
        + bytes.fromhex(nbits_hex)[::-1]
    )


def build_header(prefix76: bytes, nonce: int) -> bytes:
    return prefix76 + struct.pack("<I", nonce)


def prevhash_to_stratum(prevhash_display_hex: str) -> str:
    """แปลง prevhash แบบที่ explorer แสดง ให้เป็นแบบที่ Stratum ส่งมา (ใช้ในเทส)"""
    internal = bytes.fromhex(prevhash_display_hex)[::-1]
    return swap_words(internal).hex()
