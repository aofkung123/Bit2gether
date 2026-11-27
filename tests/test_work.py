"""เทสกับบล็อกจริงบน blockchain: ถ้าโค้ดสร้าง header ถูก hash ต้องตรงกับที่ explorer แสดง"""

import unittest

from miner.work import (
    DIFF1_TARGET,
    Job,
    bits_to_target,
    build_header,
    build_header_prefix,
    difficulty_to_target,
    hash_to_hex,
    hash_to_int,
    merkle_root,
    prevhash_to_stratum,
    sha256d,
)
from miner.worker import scan

# บล็อก 0 (genesis) และบล็อก 125552 — ค่าจริงจาก blockchain
BLOCKS = [
    dict(
        height=0,
        version="00000001",
        prev="0000000000000000000000000000000000000000000000000000000000000000",
        merkle="4a5e1e4baab89f3a32518a88c31bc87f618f76673e2cc77ab2127b7afdeda33b",
        ntime=1231006505,
        nbits="1d00ffff",
        nonce=2083236893,
        hash="000000000019d6689c085ae165831e934ff763ae46a2a6c172b3f1b60a8ce26f",
    ),
    dict(
        height=125552,
        version="00000001",
        prev="00000000000008a3a41b85b8b29ad444def299fee21793cd8b9e567eab02cd81",
        merkle="2b12fcf1b09288fcaff797d71e950e71ae42b91e8bdb2304758dfcffc2b620e3",
        ntime=1305998791,
        nbits="1a44b9f2",
        nonce=2504433986,
        hash="00000000000000001e8d6829a8a21adc5d38d0a473b144b6765798e61f98bd1d",
    ),
]


def prefix_for(b):
    root = bytes.fromhex(b["merkle"])[::-1]  # explorer แสดงกลับด้าน
    return build_header_prefix(b["version"], prevhash_to_stratum(b["prev"]), root, f"{b['ntime']:08x}", b["nbits"])


class RealBlocks(unittest.TestCase):
    def test_header_hash_matches_chain(self):
        for b in BLOCKS:
            with self.subTest(height=b["height"]):
                header = build_header(prefix_for(b), b["nonce"])
                self.assertEqual(len(header), 80)
                self.assertEqual(hash_to_hex(sha256d(header)), b["hash"])

    def test_hash_meets_block_target(self):
        for b in BLOCKS:
            with self.subTest(height=b["height"]):
                h = sha256d(build_header(prefix_for(b), b["nonce"]))
                self.assertLessEqual(hash_to_int(h), bits_to_target(b["nbits"]))

    def test_scan_finds_real_nonce(self):
        """ให้ตัวขุดจริงสแกนรอบ ๆ nonce ของบล็อก 125552 ต้องเจอ nonce นั้นพอดี"""
        b = BLOCKS[1]
        found = scan(prefix_for(b), b["nonce"] - 500, b["nonce"] + 500, bits_to_target(b["nbits"]))
        self.assertEqual([n for n, _ in found], [b["nonce"]])
        self.assertEqual(hash_to_hex(found[0][1]), b["hash"])


class Targets(unittest.TestCase):
    def test_genesis_bits_is_diff1(self):
        self.assertEqual(bits_to_target("1d00ffff"), DIFF1_TARGET)

    def test_difficulty_target(self):
        self.assertEqual(difficulty_to_target(1), DIFF1_TARGET)
        self.assertEqual(difficulty_to_target(2), DIFF1_TARGET // 2)
        self.assertGreater(difficulty_to_target(0.0001), DIFF1_TARGET)


class StratumJob(unittest.TestCase):
    def test_job_assembles_coinbase_and_merkle(self):
        branch = [sha256d(b"tx1").hex(), sha256d(b"tx2").hex()]
        job = Job.from_notify(
            ["j1", "00" * 32, "aa" * 10, "bb" * 10, branch, "20000000", "1703a30c", "65000000", True]
        )
        coinbase = bytes.fromhex("aa" * 10 + "11223344" + "00000001" + "bb" * 10)
        self.assertEqual(job.coinbase("11223344", "00000001"), coinbase)
        expected_root = sha256d(sha256d(sha256d(coinbase) + sha256d(b"tx1")) + sha256d(b"tx2"))
        self.assertEqual(merkle_root(sha256d(coinbase), branch), expected_root)
        prefix = job.header_prefix("11223344", "00000001")
        self.assertEqual(len(prefix), 76)
        self.assertEqual(prefix[36:68], expected_root)
        self.assertEqual(prefix[:4], bytes.fromhex("00000020"))


class RealBlockAsStratumJob(unittest.TestCase):
    """จำลองว่า pool ส่งบล็อก 125552 มาเป็นงาน Stratum แล้วให้โค้ดประกอบเองทั้งหมด
    (coinbase -> txid -> merkle root -> header) ต้องได้ hash ของบล็อกจริง"""

    COINBASE = (
        "01000000010000000000000000000000000000000000000000000000000000000000000000ffffffff"
        "0804f2b9441a022a01ffffffff014034152a01000000434104d879d5ef8b70cf0a33925101b64429ad"
        "7eb370da8ad0b05c9cd60922c363a1eada85bcc2843b7378e226735048786c790b30b28438d22acfad"
        "e24ef047b5f865ac00000000"
    )
    TXIDS = [  # แบบที่ explorer แสดง (กลับด้าน)
        "51d37bdd871c9e1f4d5541be67a6ab625e32028744d7d4609d0c37747b40cd2d",
        "60c25dda8d41f8d3d7d5c6249e2ea1b05a25bf7ae2ad6d904b512b31f997e1a1",
        "01f314cdd8566d3e5dbdd97de2d9fbfbfd6873e916a00d48758282cbb81a45b9",
        "b519286a1040da6ad83c783eb2872659eaf57b1bec088e614776ffe7dc8f6d01",
    ]

    def test_pool_style_job_rebuilds_real_block(self):
        b = BLOCKS[1]
        # แบ่ง coinbase แบบที่ pool ทำ: coinb1 | extranonce1 | extranonce2 | coinb2
        cut1 = self.COINBASE.index("0804f2b9441a") + 4
        en1, en2 = "f2b9441a", "022a"
        coinb1 = self.COINBASE[:cut1]
        coinb2 = self.COINBASE[cut1 + len(en1) + len(en2):]
        self.assertEqual(coinb1 + en1 + en2 + coinb2, self.COINBASE)

        internal = [bytes.fromhex(t)[::-1] for t in self.TXIDS]
        self.assertEqual(sha256d(bytes.fromhex(self.COINBASE)), internal[0])  # txid ของ coinbase ถูก
        branch = [internal[1].hex(), sha256d(internal[2] + internal[3]).hex()]

        job = Job.from_notify([
            "125552", prevhash_to_stratum(b["prev"]), coinb1, coinb2, branch,
            b["version"], b["nbits"], f"{b['ntime']:08x}", True,
        ])
        self.assertEqual(job.header_prefix(en1, en2)[36:68][::-1].hex(), b["merkle"])
        header = build_header(job.header_prefix(en1, en2), b["nonce"])
        self.assertEqual(hash_to_hex(sha256d(header)), b["hash"])


if __name__ == "__main__":
    unittest.main()
