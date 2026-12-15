#!/usr/bin/env python3
"""Decrypt the last N days of published questions so the generator can avoid repeats
and pick an older topic to revisit. Output stays in the scratch directory."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date as Date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import crypto_box  # noqa: E402
from common import DATA_DIR, load_index, load_json, now_jst  # noqa: E402


def recent_questions(data_dir: Path, key: bytes, days: int, today: Date) -> list[dict]:
    out = []
    for entry in load_index(data_dir).get("days", []):
        age = (today - Date.fromisoformat(entry["date"])).days
        if age < 0 or age > days:
            continue
        envelope = load_json(data_dir / entry["file"])
        payload = json.loads(crypto_box.decrypt_text(key, envelope, entry["date"]))
        for q in payload.get("questions", []):
            out.append({
                "id": q["id"], "date": entry["date"], "age_days": age, "category": q["category"],
                "origin": q["origin"], "tags": q["tags"], "question": q["question"],
                "correct": [q["choices"][i] for i in q["answer"]],
            })
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    args = parser.parse_args()
    try:
        key = crypto_box.load_key(args.data_dir, crypto_box.passphrase_from_env())
    except crypto_box.CryptoError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 4
    items = recent_questions(args.data_dir, key, args.days, now_jst().date()) if key else []
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"ok": True, "questions": len(items), "days": args.days, "out": str(args.out)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
