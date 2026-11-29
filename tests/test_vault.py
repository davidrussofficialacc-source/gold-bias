"""Encryption (vault.py): round trip, wrong password, tampering, malformed input, and the shared format the
browser and the Android app decrypt (the Android test fixture is checked here too)."""
import base64
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography.exceptions import InvalidTag  # noqa: E402

import vault  # noqa: E402

PW = "correct horse battery staple"
FIXTURE = Path(__file__).resolve().parents[1] / "android" / "app" / "src" / "test" / "resources" / "state.enc"


def flip(b64: str, i: int = 0) -> str:
    raw = bytearray(base64.b64decode(b64))
    raw[i] ^= 0x01
    return base64.b64encode(bytes(raw)).decode()


class Vault(unittest.TestCase):
    def setUp(self):
        self.blob = vault.encrypt(b'{"calls": {}}', PW)
        self.d = json.loads(self.blob)

    def test_round_trip_and_format(self):
        self.assertEqual(vault.decrypt(self.blob, PW), b'{"calls": {}}')
        self.assertEqual((self.d["v"], self.d["kdf"], self.d["rounds"]), (1, "pbkdf2-sha256", vault.ROUNDS))
        self.assertEqual(len(base64.b64decode(self.d["salt"])), 16)
        self.assertEqual(len(base64.b64decode(self.d["iv"])), 12)
        self.assertEqual(vault.decrypt(vault.encrypt(b"", PW), PW), b"")

    def test_fresh_salt_and_iv_every_time(self):
        other = json.loads(vault.encrypt(b'{"calls": {}}', PW))
        self.assertNotEqual(self.d["salt"], other["salt"])
        self.assertNotEqual(self.d["iv"], other["iv"])
        self.assertNotEqual(self.d["ct"], other["ct"])

    def test_wrong_password_fails(self):
        with self.assertRaises(InvalidTag):
            vault.decrypt(self.blob, PW + "x")

    def test_tampering_is_rejected(self):
        for field, i in (("ct", 0), ("ct", -1), ("iv", 0), ("salt", 0)):   # ct[-1] is inside the GCM tag
            bad = dict(self.d, **{field: flip(self.d[field], i)})
            with self.assertRaises(InvalidTag, msg=field):
                vault.decrypt(json.dumps(bad), PW)

    def test_malformed_input_raises_not_garbage(self):
        for bad in ("", "not json", json.dumps({"salt": self.d["salt"]}), json.dumps(dict(self.d, ct="!!"))):
            with self.assertRaises(Exception):
                vault.decrypt(bad, PW)

    def test_new_files_use_600k_and_old_310k_files_still_open(self):
        self.assertEqual(self.d["rounds"], 600_000)
        saved = vault.ROUNDS
        try:
            vault.ROUNDS = 310_000                                   # a file written before the change
            old = vault.encrypt(b"old data", PW)
        finally:
            vault.ROUNDS = saved
        self.assertEqual(json.loads(old)["rounds"], 310_000)
        self.assertEqual(vault.decrypt(old, PW), b"old data")        # read with the rounds stored in the file

    def test_unsupported_format_or_rounds_refused(self):
        for bad in (dict(self.d, v=2), dict(self.d, kdf="scrypt"), dict(self.d, rounds=1000),
                    dict(self.d, rounds=50_000_000), dict(self.d, rounds="600000")):
            with self.assertRaises(ValueError, msg=str({k: bad[k] for k in ("v", "kdf", "rounds")})):
                vault.decrypt(json.dumps(bad), PW)

    def test_android_fixture_is_the_same_format(self):
        # android/.../state.enc was written by vault.py with "test-password"; the phone decrypts it in VaultTest.
        state = json.loads(vault.decrypt(FIXTURE.read_text(), "test-password"))
        self.assertIn("calls", state)


if __name__ == "__main__":
    unittest.main()
