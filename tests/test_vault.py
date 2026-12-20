"""AES-256-GCM 静态加密保险库单元测试。"""
import json
import os
import tempfile
import unittest

from duobot.vault import is_encrypted_envelope, load_encrypted_json, save_encrypted_json


class TestVault(unittest.TestCase):
    def test_encrypt_roundtrip_no_plaintext(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "profiles.json")
            secret_pk = "0x" + "ab" * 32
            payload = {"active_id": "default", "profiles": {"default": {"credentials": {"hl_private_key": secret_pk}}}}
            save_encrypted_json(path, payload)

            with open(path, "r", encoding="utf-8") as f:
                raw_text = f.read()
            self.assertNotIn(secret_pk, raw_text)
            raw_obj = json.loads(raw_text)
            self.assertTrue(is_encrypted_envelope(raw_obj))

            loaded = load_encrypted_json(path)
            self.assertEqual(loaded, payload)

    def test_auto_migrate_plaintext(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "profiles.json")
            legacy = {"active_id": "default", "note": "legacy-secret"}
            with open(path, "w", encoding="utf-8") as f:
                json.dump(legacy, f)

            loaded = load_encrypted_json(path)
            self.assertEqual(loaded, legacy)
            with open(path, "r", encoding="utf-8") as f:
                migrated = json.load(f)
            self.assertTrue(is_encrypted_envelope(migrated))


if __name__ == "__main__":
    unittest.main()
