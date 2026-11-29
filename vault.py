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

ROUNDS = 310_000


def _key(password: str, salt: bytes) -> bytes:
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=ROUNDS).derive(password.encode())


def encrypt(data: bytes, password: str) -> str:
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(password, salt)).encrypt(iv, data, None)
    b64 = lambda b: base64.b64encode(b).decode()
    return json.dumps({"v": 1, "kdf": "pbkdf2-sha256", "rounds": ROUNDS, "salt": b64(salt), "iv": b64(iv), "ct": b64(ct)})


def decrypt(blob: str, password: str) -> bytes:
    d = json.loads(blob)
    b = lambda k: base64.b64decode(d[k])
    return AESGCM(_key(password, b("salt"))).decrypt(b("iv"), b("ct"), None)
