"""แปลง BTC address เป็น output script เพื่อตรวจว่า coinbase ที่ pool ส่งมาจ่ายเงินเข้า address เราจริง

pool แบบ solo ต้องใส่ address ของเราใน coinbase transaction ถ้า pool ไม่ซื่อสัตย์
อาจใส่ address ของตัวเองแทน แล้วถ้าเราเจอบล็อก รางวัลจะไปเข้า pool
เครื่องขุดจึงควรตรวจ coinb2 (ส่วนที่มี output) ทุกครั้ง
"""

from __future__ import annotations

import hashlib

BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
BASE58_CHARSET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
BECH32_CONST = 1
BECH32M_CONST = 0x2BC830A3


def _polymod(values: list[int]) -> int:
    gen = [0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3]
    chk = 1
    for v in values:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ v
        for i in range(5):
            chk ^= gen[i] if (top >> i) & 1 else 0
    return chk


def _hrp_expand(hrp: str) -> list[int]:
    return [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]


def _convertbits(data: list[int], frombits: int, tobits: int) -> bytes:
    acc = bits = 0
    out = []
    maxv = (1 << tobits) - 1
    for v in data:
        acc = (acc << frombits) | v
        bits += frombits
        while bits >= tobits:
            bits -= tobits
            out.append((acc >> bits) & maxv)
    if bits >= frombits or ((acc << (tobits - bits)) & maxv):
        raise ValueError("padding ผิด")
    return bytes(out)


def _segwit_script(addr: str) -> bytes:
    addr = addr.lower()
    hrp, _, data_part = addr.rpartition("1")
    if hrp != "bc":
        raise ValueError("ไม่ใช่ address ของ mainnet (ต้องขึ้นต้น bc1)")
    data = [BECH32_CHARSET.index(c) for c in data_part]
    const = _polymod(_hrp_expand(hrp) + data)
    version = data[0]
    if const != (BECH32_CONST if version == 0 else BECH32M_CONST):
        raise ValueError("checksum ของ address ไม่ถูกต้อง")
    program = _convertbits(data[1:-6], 5, 8)
    if not (2 <= len(program) <= 40) or (version == 0 and len(program) not in (20, 32)):
        raise ValueError("ความยาว address ไม่ถูกต้อง")
    op_version = 0 if version == 0 else 0x50 + version
    return bytes([op_version, len(program)]) + program


def _base58_script(addr: str) -> bytes:
    n = 0
    for c in addr:
        n = n * 58 + BASE58_CHARSET.index(c)
    raw = n.to_bytes(25, "big")
    payload, checksum = raw[:-4], raw[-4:]
    if hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4] != checksum:
        raise ValueError("checksum ของ address ไม่ถูกต้อง")
    version, h160 = payload[0], payload[1:]
    if version == 0x00:  # 1... (P2PKH)
        return b"\x76\xa9\x14" + h160 + b"\x88\xac"
    if version == 0x05:  # 3... (P2SH)
        return b"\xa9\x14" + h160 + b"\x87"
    raise ValueError("ไม่รู้จักชนิด address")


def address_to_script(addr: str) -> bytes:
    """BTC address -> scriptPubKey ที่จะปรากฏใน output ของ coinbase"""
    if addr.lower().startswith("bc1"):
        return _segwit_script(addr)
    return _base58_script(addr)
