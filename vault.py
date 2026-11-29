"""Password-based encryption for what the app publishes on GitHub Pages.

AES-256-GCM with a key from PBKDF2-SHA256 (310,000 rounds, random salt per file). The phone page
decrypts the same format with the browser's built-in WebCrypto, so the password never leaves the
phone and nothing readable is stored on GitHub.
"""
from __future__ import annotations

import base64
import json
import os

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

# The encrypted files are public, so the only thing between them and a password-guessing attacker is the
# password plus this key-stretching cost. 600,000 rounds of PBKDF2-SHA256 is OWASP's 2023 guidance (it was
# 310,000 until 2026-11-29). The round count is stored in every file and every reader (this module, the
# browser, the Android app) takes it from there, so older files keep opening.
ROUNDS = 600_000
MIN_ROUNDS, MAX_ROUNDS = 100_000, 5_000_000      # refuse files outside this (corrupt, or made to stall a reader)


def _key(password: str, salt: bytes, rounds: int) -> bytes:
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=rounds).derive(password.encode())


def encrypt(data: bytes, password: str) -> str:
    rounds = ROUNDS                                  # the same value is used and written into the file
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(password, salt, rounds)).encrypt(iv, data, None)
    b64 = lambda b: base64.b64encode(b).decode()
    return json.dumps({"v": 1, "kdf": "pbkdf2-sha256", "rounds": rounds, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)})


def decrypt(blob: str, password: str) -> bytes:
    d = json.loads(blob)
    if d.get("v") != 1 or d.get("kdf") != "pbkdf2-sha256":
        raise ValueError("unsupported encrypted file format")
    rounds = d.get("rounds")
    if not isinstance(rounds, int) or not MIN_ROUNDS <= rounds <= MAX_ROUNDS:
        raise ValueError("unsupported key-stretching setting")
    b = lambda k: base64.b64decode(d[k], validate=True)
    return AESGCM(_key(password, b("salt"), rounds)).decrypt(b("iv"), b("ct"), None)
