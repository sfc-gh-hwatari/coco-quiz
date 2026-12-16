#!/usr/bin/env python3
"""Safety gate: validate an LLM-written quiz candidate, then encrypt and publish it.

Nothing is written unless every check passes (or --drop-invalid removes the
offending questions). Exit codes: 0 ok, 1 usage/environment, 2 validation errors,
3 too few questions left, 4 passphrase does not match crypto.json.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import ipaddress
import json
import os
import random
import re
import sys
import unicodedata
from collections import Counter
from datetime import date as Date, timedelta
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import crypto_box  # noqa: E402
from common import DATA_DIR, iso, load_config, load_index, load_json, now_jst, parse_iso, save_json  # noqa: E402

CATEGORIES = {"snowflake", "snowflake-new", "aws", "gcp", "azure", "databricks", "other"}
ORIGINS = {"history", "update", "review"}
TYPES = {"single", "multi", "truefalse"}
TRUEFALSE_CHOICES = ["正しい", "誤り"]
IPV4_RE = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
EXIT_OK, EXIT_USAGE, EXIT_INVALID, EXIT_TOO_FEW, EXIT_CRYPTO = 0, 1, 2, 3, 4


def norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def question_key(text: str) -> str:
    return re.sub(r"[\W_]+", "", norm(text))


class Scanner:
    """Finds deny-listed terms and blocked patterns in published text."""

    def __init__(self, secret_terms, extra_terms, patterns):
        self.terms = [(t, "secret") for t in self._compile(secret_terms)]
        self.terms += [(t, "extra") for t in self._compile(extra_terms)]
        self.patterns = [(p["name"], re.compile(p["regex"])) for p in patterns]

    @staticmethod
    def _compile(terms):
        out, seen = [], set()
        for raw in terms:
            term = norm(raw).strip()
            if len(term) < 2 or term in seen:
                continue
            seen.add(term)
            if term.isascii():  # whole-word match so "acme" does not fire inside "acmeplus"
                rx = re.compile(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])")
            else:
                rx = re.compile(re.escape(term))
            out.append((raw.strip(), rx))
        return out

    def scan(self, text: str, *, patterns: bool = True) -> list[str]:
        if not text:
            return []
        found = []
        folded = norm(text)
        for (raw, rx), origin in self.terms:
            if rx.search(folded):
                shown = raw if origin == "extra" else f"{raw[0]}… ({len(raw)} chars, secret denylist)"
                found.append(f"denylist term {shown}")
        if patterns:
            plain = unicodedata.normalize("NFKC", text)
            for name, rx in self.patterns:
                m = rx.search(plain)
                if m:
                    found.append(f"blocked pattern {name}: '{m.group(0)[:40]}'")
            for m in IPV4_RE.finditer(plain):
                try:
                    if ipaddress.ip_address(m.group(0)).is_global:
                        found.append(f"public IP address '{m.group(0)}'")
                except ValueError:
                    pass
        return found


def split_terms(value: str | None) -> list[str]:
    if not value:
        return []
    return [t.strip() for t in re.split(r"[\n,]", value) if t.strip()]


def allowed_url(url: str, domains: list[str]) -> str | None:
    try:
        parsed = urlparse(url)
    except ValueError:
        return "unparseable URL"
    if parsed.scheme != "https":
        return "URL must use https"
    if parsed.username or parsed.password or not parsed.hostname or re.search(r"\s", url):
        return "malformed URL"
    host = parsed.hostname.lower()
    if not any(host == d or host.endswith("." + d) for d in domains):
        return f"domain {host} is not in allowed_source_domains"
    return None


def _str(value, lo: int, hi: int) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if lo <= len(value) <= hi else None


def check_question(q, scanner: Scanner, domains: list[str], min_difficulty: int = 1,
                   balance: dict | None = None) -> tuple[dict | None, list[str]]:
    """Return a cleaned copy of the question plus every problem found."""
    errs: list[str] = []
    if not isinstance(q, dict):
        return None, ["question must be an object"]
    clean: dict = {}
    for field, allowed in (("category", CATEGORIES), ("origin", ORIGINS), ("type", TYPES)):
        if q.get(field) not in allowed:
            errs.append(f"{field} must be one of {sorted(allowed)}")
        clean[field] = q.get(field)
    if q.get("difficulty") not in (1, 2, 3):
        errs.append("difficulty must be 1, 2 or 3")
    elif q["difficulty"] < min_difficulty:
        errs.append(f"difficulty {q['difficulty']} is below min_difficulty {min_difficulty}: "
                    "make the question itself harder, not just the label")
    clean["difficulty"] = q.get("difficulty")

    tags = q.get("tags")
    if not isinstance(tags, list) or not 1 <= len(tags) <= 6 or any(_str(t, 1, 40) is None for t in tags):
        errs.append("tags must be 1-6 strings of 1-40 chars")
        tags = []
    clean["tags"] = [t.strip() for t in tags]

    for field, lo, hi in (("question", 10, 500), ("explanation", 20, 1500)):
        value = _str(q.get(field), lo, hi)
        if value is None:
            errs.append(f"{field} must be a string of {lo}-{hi} chars")
        clean[field] = value or ""
    context = q.get("context")
    if context not in (None, ""):
        if _str(context, 1, 300) is None:
            errs.append("context must be at most 300 chars")
        clean["context"] = (context or "").strip()

    qtype = q.get("type")
    choices = q.get("choices")
    if qtype == "truefalse" and choices in (None, []):
        choices = list(TRUEFALSE_CHOICES)
    if not isinstance(choices, list) or any(_str(c, 1, 200) is None for c in choices):
        errs.append("choices must be strings of 1-200 chars")
        choices = []
    choices = [c.strip() for c in choices]
    if qtype == "truefalse" and choices != TRUEFALSE_CHOICES:
        errs.append(f"truefalse choices must be exactly {TRUEFALSE_CHOICES}")
    elif qtype in ("single", "multi") and not 3 <= len(choices) <= 6:
        errs.append("single/multi need 3-6 choices")
    if len({norm(c) for c in choices}) != len(choices):
        errs.append("choices must be distinct")
    clean["choices"] = choices

    answer = q.get("answer")
    if isinstance(answer, int) and not isinstance(answer, bool):
        answer = [answer]
    if (not isinstance(answer, list) or not answer
            or any(not isinstance(a, int) or isinstance(a, bool) or not 0 <= a < len(choices) for a in answer)
            or len(set(answer)) != len(answer)):
        errs.append("answer must list distinct 0-based indexes into choices")
        answer = []
    elif qtype in ("single", "truefalse") and len(answer) != 1:
        errs.append(f"{qtype} needs exactly one answer")
    elif qtype == "multi" and not 2 <= len(answer) < len(choices):
        errs.append("multi needs at least two answers, but not every choice")
    clean["answer"] = sorted(answer)
    if balance and qtype == "single" and len(clean["answer"]) == 1 and len(choices) >= 3:
        right = len(choices[clean["answer"][0]])
        longest_other = max(len(c) for i, c in enumerate(choices) if i != clean["answer"][0])
        if right >= longest_other * balance["max_ratio"] and right - longest_other >= balance["min_gap_chars"]:
            errs.append(f"the answer ({right} chars) is much longer than every other choice ({longest_other} max): "
                        "even out the choice lengths so the answer does not stand out")

    sources = q.get("sources")
    if not isinstance(sources, list) or not 1 <= len(sources) <= 4:
        errs.append("sources must list 1-4 public documentation links")
        sources = []
    clean["sources"] = []
    for s in sources:
        title = _str(s.get("title") if isinstance(s, dict) else None, 1, 200)
        url = s.get("url") if isinstance(s, dict) else None
        problem = allowed_url(url, domains) if isinstance(url, str) else "missing url"
        if title is None or problem:
            errs.append(f"source {url!r}: {problem or 'title must be 1-200 chars'}")
            continue
        clean["sources"].append({"title": title, "url": url.strip()})

    texts = [("question", clean["question"]), ("explanation", clean["explanation"]),
             ("context", clean.get("context", ""))]
    texts += [(f"choices[{i}]", c) for i, c in enumerate(choices)]
    texts += [(f"tags[{i}]", t) for i, t in enumerate(clean["tags"])]
    texts += [(f"sources[{i}].title", s["title"]) for i, s in enumerate(clean["sources"])]
    for field, text in texts:
        errs += [f"{field}: {hit}" for hit in scanner.scan(text)]
    for i, s in enumerate(clean["sources"]):  # URLs legitimately carry ids, so terms only
        errs += [f"sources[{i}].url: {hit}" for hit in scanner.scan(s["url"], patterns=False)]
    return (None if errs else clean), errs


def check_summary(summary, scanner: Scanner) -> tuple[list[str], list[str]]:
    if not isinstance(summary, list) or not 1 <= len(summary) <= 5:
        return [], ["summary must list 1-5 strings"]
    errs, out = [], []
    for i, line in enumerate(summary):
        value = _str(line, 5, 200)
        if value is None:
            errs.append(f"summary[{i}] must be 5-200 chars")
            continue
        errs += [f"summary[{i}]: {hit}" for hit in scanner.scan(value)]
        out.append(value)
    return out, errs


def drop_duplicates(questions: list[dict], recent: list[dict], threshold: float):
    seen = [question_key(r.get("question", "")) for r in recent if r.get("question")]
    kept, dropped = [], []
    for q in questions:
        key = question_key(q["question"])
        match = next((s for s in seen if difflib.SequenceMatcher(None, key, s).quick_ratio() >= threshold
                      and difflib.SequenceMatcher(None, key, s).ratio() >= threshold), None)
        if match is not None:
            dropped.append(q["question"][:60])
            continue
        seen.append(key)
        kept.append(q)
    return kept, dropped


def shuffle_choices(questions: list[dict], rng: random.Random) -> None:
    """Store choices in random order so the answer's position carries no signal."""
    for q in questions:
        if q["type"] == "truefalse":
            continue
        order = list(range(len(q["choices"])))
        rng.shuffle(order)
        correct = set(q["answer"])
        q["choices"] = [q["choices"][i] for i in order]
        q["answer"] = [pos for pos, i in enumerate(order) if i in correct]


def assign_ids(day: str, questions: list[dict]) -> None:
    used = set()
    for q in questions:
        base = f"{day.replace('-', '')}-{hashlib.sha1(question_key(q['question']).encode()).hexdigest()[:8]}"
        qid, n = base, 2
        while qid in used:
            qid, n = f"{base}-{n}", n + 1
        used.add(qid)
        q["id"] = qid


def update_index(index: dict, entry: dict, watermark: str | None, now_iso: str) -> dict:
    days = [d for d in index.get("days", []) if d.get("date") != entry["date"]]
    days.append(entry)
    days.sort(key=lambda d: d["date"], reverse=True)
    index["days"] = days
    index["updated_at"] = now_iso
    if watermark:
        current = parse_iso(index.get("history_watermark"))
        new = parse_iso(watermark)
        if current is None or new > current:
            index["history_watermark"] = iso(new)
    return index


def publish(args) -> tuple[int, dict]:
    config = load_config()
    candidate = load_json(args.candidate)
    if not isinstance(candidate, dict):
        return EXIT_USAGE, {"ok": False, "error": f"cannot read candidate {args.candidate}"}

    secret_terms = split_terms(os.environ.get("QUIZ_DENYLIST"))
    if args.require_denylist and not secret_terms:
        return EXIT_USAGE, {"ok": False, "error": "QUIZ_DENYLIST is empty or not injected"}
    extra_terms = split_terms(args.extra_denylist.read_text(encoding="utf-8")) if args.extra_denylist else []
    scanner = Scanner(secret_terms, extra_terms, config["blocked_patterns"])

    now = now_jst()
    day = args.date or candidate.get("date") or now.strftime("%Y-%m-%d")
    try:
        if Date.fromisoformat(day) > now.date() + timedelta(days=1):
            raise ValueError
    except ValueError:
        return EXIT_USAGE, {"ok": False, "error": f"invalid date {day!r}"}

    report = {"ok": False, "date": day, "errors": [], "dropped_invalid": [], "dropped_duplicates": [],
              "denylist_terms": {"secret": len(secret_terms), "extra": len(extra_terms)}}
    summary, summary_errs = check_summary(candidate.get("summary"), scanner)
    report["errors"] += [{"index": "summary", "problems": summary_errs}] if summary_errs else []

    raw_questions = candidate.get("questions")
    if not isinstance(raw_questions, list) or not raw_questions:
        report["errors"].append({"index": "questions", "problems": ["questions must be a non-empty list"]})
        raw_questions = []
    accepted = []
    for i, q in enumerate(raw_questions):
        clean, errs = check_question(q, scanner, config["allowed_source_domains"], config.get("min_difficulty", 1),
                                     config.get("answer_length_balance"))
        if errs:
            report["errors"].append({"index": i, "question": str((q or {}).get("question", ""))[:60],
                                     "problems": errs})
        else:
            accepted.append(clean)

    if report["errors"] and not args.drop_invalid:
        return EXIT_INVALID, report
    if summary_errs:  # with --drop-invalid a bad summary line is dropped, not fatal
        report["dropped_invalid"].append("summary lines with problems")
    report["dropped_invalid"] += [e["index"] for e in report["errors"] if e["index"] != "summary"]
    if not summary:
        summary = ["今回の問題は公開ドキュメントの内容に基づいています。"]

    recent = load_json(args.recent, []) if args.recent else []
    accepted, report["dropped_duplicates"] = drop_duplicates(accepted, recent, config["duplicate_threshold"])
    if len(accepted) < config["min_questions"]:
        report["error"] = f"only {len(accepted)} valid questions; need {config['min_questions']}"
        return EXIT_TOO_FEW, report

    shuffle_choices(accepted, random.Random())
    assign_ids(day, accepted)
    report.update({
        "ok": True,
        "published": len(accepted),
        "by_category": dict(Counter(q["category"] for q in accepted)),
        "by_origin": dict(Counter(q["origin"] for q in accepted)),
    })
    if args.dry_run:
        report["dry_run"] = True
        return EXIT_OK, report

    try:
        passphrase = crypto_box.passphrase_from_env()
        key, created = crypto_box.load_or_create_key(args.data_dir, passphrase)
    except crypto_box.CryptoError as exc:
        report.update({"ok": False, "error": str(exc)})
        return EXIT_CRYPTO, report

    payload = {"version": 1, "date": day, "generated_at": iso(now), "summary": summary, "questions": accepted}
    plain = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    envelope = crypto_box.encrypt_text(key, plain, day)
    if crypto_box.decrypt_text(key, envelope, day) != plain:  # never publish something we cannot read back
        report.update({"ok": False, "error": "round-trip decryption mismatch"})
        return EXIT_CRYPTO, report
    rel = f"q/{day}.json.enc"
    save_json(args.data_dir / rel, envelope, pretty=False)
    index = update_index(load_index(args.data_dir), {
        "date": day, "file": rel, "v": now.strftime("%Y%m%d%H%M%S"), "count": len(accepted),
        "categories": report["by_category"],
    }, args.watermark, iso(now))
    save_json(args.data_dir / "index.json", index)
    report.update({"file": f"docs/data/{rel}", "created_crypto": created})
    return EXIT_OK, report


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate, encrypt and publish one day of quiz questions")
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--extra-denylist", type=Path, help="proper nouns extracted from the digest, one per line")
    parser.add_argument("--recent", type=Path, help="decrypt_recent.py output, for duplicate checks")
    parser.add_argument("--watermark", help="history window end from extract_history.py")
    parser.add_argument("--date", help="override the publication date (YYYY-MM-DD)")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--dry-run", action="store_true", help="validate only")
    parser.add_argument("--drop-invalid", action="store_true", help="drop failing questions instead of aborting")
    parser.add_argument("--require-denylist", action="store_true", help="fail when QUIZ_DENYLIST is missing")
    args = parser.parse_args()
    code, report = publish(args)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
