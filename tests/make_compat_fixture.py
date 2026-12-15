#!/usr/bin/env python3
"""Write a crypto.json + envelope pair for tests/crypto_compat.mjs."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import crypto_box  # noqa: E402

PASS = "  ＣＯＲＲＥＣＴ horse battery staple 日本語 "
TEXT = json.dumps({"questions": [{"question": "AES-GCM の IV は何バイト？", "answer": [1]}]}, ensure_ascii=False)


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    meta, key = crypto_box.new_crypto_meta(PASS)
    (out / "crypto.json").write_text(json.dumps(meta), encoding="utf-8")
    (out / "sample.json.enc").write_text(json.dumps(crypto_box.encrypt_text(key, TEXT, "2026-01-02")), encoding="utf-8")
    (out / "expected.json").write_text(json.dumps({"passphrase": PASS, "text": TEXT}, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
