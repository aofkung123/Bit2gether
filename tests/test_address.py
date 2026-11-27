import unittest

from miner.address import address_to_script


class AddressScript(unittest.TestCase):
    def test_bech32_p2wpkh(self):  # ตัวอย่างจาก BIP173
        self.assertEqual(
            address_to_script("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4").hex(),
            "0014751e76e8199196d454941c45d1b3a323f1433bd6",
        )

    def test_p2pkh_genesis_address(self):
        self.assertEqual(
            address_to_script("1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa").hex(),
            "76a91462e907b15cbf27d5425399ebf6f0fb50ebb88f1888ac",
        )

    def test_bad_checksum_rejected(self):
        with self.assertRaises(ValueError):
            address_to_script("bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t5")
        with self.assertRaises(ValueError):
            address_to_script("1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNb")

    def test_testnet_rejected(self):
        with self.assertRaises(ValueError):
            address_to_script("tb1qw508d6qejxtdg4y5r3zarvary0c5xw7kxpjzsx")


if __name__ == "__main__":
    unittest.main()
