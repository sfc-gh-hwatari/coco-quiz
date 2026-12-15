#!/usr/bin/env python3
"""AES-256-GCM envelopes shared with docs/js/crypto.js.

Key = PBKDF2-HMAC-SHA256(passphrase, salt, 600k) -> 32 bytes. Each file gets a random
96-bit IV, and its label (the date, or "check") is bound as additional data so a file
cannot be swapped for another. WebCrypto expects ciphertext||tag, which is what
cryptography's AESGCM returns.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import os
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_DIR, load_json, save_json  # noqa: E402

ITERATIONS = 600_000
AAD_PREFIX = "coco-quiz:v1:"
CHECK_TEXT = "coco-quiz-ok"
MIN_PASSPHRASE_CHARS = 16


class CryptoError(Exception):
    pass


def _aesgcm():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:
        raise CryptoError("python package 'cryptography' is required (python3 -m pip install cryptography)") from exc
    return AESGCM


def b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def b64d(text: str) -> bytes:
    return base64.b64decode(text)


def normalize_passphrase(passphrase: str) -> str:
    return unicodedata.normalize("NFKC", passphrase).strip()


def passphrase_from_env(name: str = "QUIZ_PASSPHRASE") -> str:
    value = normalize_passphrase(os.environ.get(name, ""))
    if not value:
        raise CryptoError(f"environment variable {name} is not set")
    if len(value) < MIN_PASSPHRASE_CHARS:
        raise CryptoError(f"{name} must be at least {MIN_PASSPHRASE_CHARS} characters")
    return value


def derive_key(passphrase: str, salt: bytes, iterations: int = ITERATIONS) -> bytes:
    secret = normalize_passphrase(passphrase).encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", secret, salt, iterations, dklen=32)


def encrypt_text(key: bytes, text: str, label: str) -> dict:
    iv = os.urandom(12)
    ct = _aesgcm()(key).encrypt(iv, text.encode("utf-8"), (AAD_PREFIX + label).encode("utf-8"))
    return {"v": 1, "iv": b64e(iv), "ct": b64e(ct)}


def decrypt_text(key: bytes, envelope: dict, label: str) -> str:
    try:
        plain = _aesgcm()(key).decrypt(
            b64d(envelope["iv"]), b64d(envelope["ct"]), (AAD_PREFIX + label).encode("utf-8")
        )
    except CryptoError:
        raise
    except Exception as exc:  # InvalidTag, bad base64, missing fields
        raise CryptoError(f"decryption failed for '{label}'") from exc
    return plain.decode("utf-8")


def new_crypto_meta(passphrase: str, iterations: int = ITERATIONS) -> tuple[dict, bytes]:
    salt = os.urandom(16)
    key = derive_key(passphrase, salt, iterations)
    meta = {
        "v": 1,
        "kdf": "PBKDF2",
        "hash": "SHA-256",
        "iterations": iterations,
        "salt": b64e(salt),
        "cipher": "AES-256-GCM",
        "check": encrypt_text(key, CHECK_TEXT, "check"),
    }
    return meta, key


def key_from_meta(passphrase: str, meta: dict) -> bytes:
    key = derive_key(passphrase, b64d(meta["salt"]), int(meta["iterations"]))
    try:
        ok = decrypt_text(key, meta["check"], "check") == CHECK_TEXT
    except CryptoError:
        ok = False
    if not ok:
        raise CryptoError("passphrase does not match docs/data/crypto.json (was the secret changed?)")
    return key


def load_key(data_dir: Path, passphrase: str) -> bytes | None:
    meta = load_json(Path(data_dir) / "crypto.json")
    return key_from_meta(passphrase, meta) if meta else None


def load_or_create_key(data_dir: Path, passphrase: str) -> tuple[bytes, bool]:
    key = load_key(data_dir, passphrase)
    if key is not None:
        return key, False
    meta, key = new_crypto_meta(passphrase)
    save_json(Path(data_dir) / "crypto.json", meta)
    return key, True


def main() -> int:
    parser = argparse.ArgumentParser(description="Check QUIZ_PASSPHRASE against docs/data/crypto.json")
    parser.add_argument("command", choices=["check"])
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    args = parser.parse_args()
    try:
        key = load_key(args.data_dir, passphrase_from_env())
    except CryptoError as exc:
        print(f"CHECK_FAILED: {exc}")
        return 4
    print("CHECK_OK" if key else "CHECK_OK (no crypto.json yet; it will be created on first publish)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
