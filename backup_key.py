"""Back up (or restore) the Android signing key and the app's settings as one encrypted file.

The phone only accepts app updates signed with the same key, so losing D:\\tools\\gold-bias-signing
would mean uninstalling and starting over. The backup holds the key and .env (which has the key's
password), encrypted with your app password (the one you type to unlock the app), so it is safe to keep
on a USB stick or in your own Google Drive.

    python backup_key.py backup  [out_dir]        default out_dir: D:\\gold-bias-backup
    python backup_key.py restore <file.backup>    asks for the app password, puts the files back
"""
from __future__ import annotations

import base64
import getpass
import hashlib
import json
import sys
from pathlib import Path

import vault

HERE = Path(__file__).resolve().parent
FILES = {
    "release.p12": Path(r"D:\tools\gold-bias-signing\release.p12"),
    ".env": HERE / ".env",
}
HOWTO = """Gold Bias - signing key backup
==============================

gold-bias-keys.backup holds the Android signing key (release.p12) and the app's settings (.env),
encrypted with your app password: the same one you type to unlock the Gold Bias app.

Keep a copy somewhere other than this PC (USB stick, your own Google Drive). Without the key,
the phone won't accept app updates and the app would have to be reinstalled from scratch.

To restore on a new PC: get the gold-bias code, put this file anywhere, then run

    python backup_key.py restore path\\to\\gold-bias-keys.backup

and type the app password. It puts release.p12 back in D:\\tools\\gold-bias-signing and .env back
in the app folder (existing files are kept as *.old).
"""


def _password() -> str:
    from dotenv import dotenv_values
    pw = (dotenv_values(HERE / ".env").get("APP_PASSWORD") or "").strip()
    if not pw:
        sys.exit("APP_PASSWORD is not set in .env")
    return pw


def backup(out_dir: Path) -> None:
    missing = [str(p) for p in FILES.values() if not p.exists()]
    if missing:
        sys.exit("missing: " + ", ".join(missing))
    raw = {name: p.read_bytes() for name, p in FILES.items()}
    bundle = {"v": 1, "files": {n: base64.b64encode(b).decode() for n, b in raw.items()},
              "sha256": {n: hashlib.sha256(b).hexdigest() for n, b in raw.items()}}
    pw = _password()
    blob = vault.encrypt(json.dumps(bundle).encode(), pw)

    # Prove it opens before calling it a backup.
    back = json.loads(vault.decrypt(blob, pw))
    for n, b in raw.items():
        assert base64.b64decode(back["files"][n]) == b, n

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "gold-bias-keys.backup").write_text(blob)
    (out_dir / "HOW-TO-RESTORE.txt").write_text(HOWTO)
    print(f"backup written and checked: {out_dir / 'gold-bias-keys.backup'} ({len(blob):,} bytes)")
    for n in raw:
        print(f"  {n}: sha256 {bundle['sha256'][n][:16]}...")


def restore(src: Path) -> None:
    pw = getpass.getpass("App password: ")
    try:
        bundle = json.loads(vault.decrypt(src.read_text(), pw))
    except Exception:
        sys.exit("wrong password, or the file is damaged")
    for name, dest in FILES.items():
        data = base64.b64decode(bundle["files"][name])
        if hashlib.sha256(data).hexdigest() != bundle["sha256"][name]:
            sys.exit(f"{name} failed its checksum")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest.replace(dest.with_name(dest.name + ".old"))
        dest.write_bytes(data)
        print(f"restored {dest}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "backup":
        backup(Path(sys.argv[2]) if len(sys.argv) > 2 else Path(r"D:\gold-bias-backup"))
    elif cmd == "restore" and len(sys.argv) > 2:
        restore(Path(sys.argv[2]))
    else:
        sys.exit(__doc__)
