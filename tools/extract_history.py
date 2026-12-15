#!/usr/bin/env python3
"""Build a private digest of recent CoCo threads for quiz generation.

Lists threads updated since the last published watermark with
`cortex conversations search`, fetches the largest transcripts, keeps only turns
completed after the watermark, and writes a compact Markdown digest. The digest
holds raw work content, so it must stay in the scratch directory and never be
committed.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_DIR, JST, iso, load_config, load_index, history_window, now_jst, parse_iso  # noqa: E402

INJECTED_TAGS = ("system-reminder", "build-plan-context", "system_context_from_session_hook",
                 "user-prompt-submit-hook", "coco-memory-recall", "command-message", "command-name")
REMINDER_RE = re.compile(r"<(" + "|".join(map(re.escape, INJECTED_TAGS)) + r")\b[^>]*>.*?</\1>", re.S)
NO_MATCH = "No matching conversations"


def run_cortex(args: list[str], connection: str | None, timeout: int = 120) -> str:
    cmd = ["cortex", *args] + (["-c", connection] if connection else [])
    last = ""
    for _ in range(3):  # the conversations API times out now and then; a retry usually works
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            last = "timeout"
            continue
        if proc.returncode == 0:
            return proc.stdout
        last = (proc.stderr or proc.stdout).strip()[:300]
    raise RuntimeError(f"cortex {' '.join(args[:2])} failed: {last}")


def utc_arg(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def list_threads(since: datetime, until: datetime, runner) -> tuple[dict, list[str]]:
    """Page one day at a time: search caps at 100 rows and a larger --limit returns nothing."""
    rows: dict[str, dict] = {}
    incomplete: list[str] = []
    cursor = since
    while cursor < until:
        end = min(cursor + timedelta(days=1), until)
        args = ["conversations", "search", "--output=csv", f"--after={utc_arg(cursor)}",
                f"--before={utc_arg(end)}", "--limit=100", ""]
        try:
            out = runner(args)
        except RuntimeError as exc:
            incomplete.append(f"{cursor.astimezone(JST):%Y-%m-%d %H:%M} {exc}")
            cursor = end
            continue
        if not out.strip().startswith(NO_MATCH):
            day = [r for r in csv.DictReader(io.StringIO(out)) if r.get("id")]
            if len(day) >= 100:
                incomplete.append(f"{cursor.astimezone(JST):%Y-%m-%d %H:%M} hit the 100-row cap")
            for row in day:
                rows[row["id"]] = row
        cursor = end
    return rows, incomplete


def clean_text(value) -> str:
    return REMINDER_RE.sub("", value).strip() if isinstance(value, str) else ""


def user_prompt(blocks: list) -> str:
    """Text the user actually typed: skip injected reminders, permission decisions and tool results."""
    parts = [clean_text(b.get("text")) for b in blocks
             if b.get("type") == "text" and not b.get("internalOnly")]
    return "\n".join(p for p in parts if p).strip()


def parse_transcript(jsonl: str) -> list[dict]:
    """Group a JSONL transcript into turns: one real user prompt plus the replies that follow it."""
    turns: list[dict] = []
    current = None
    for line in jsonl.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        blocks = msg.get("content") or []
        if msg.get("role") == "user":
            prompt = user_prompt(blocks)
            if prompt:
                current = {"prompt": prompt, "answers": [], "sql": [], "tools": Counter(), "ts": None}
                turns.append(current)
            continue
        if msg.get("role") != "assistant" or current is None:
            continue
        ts = (msg.get("tags") or {}).get("inference_completed_on")
        if isinstance(ts, (int, float)):
            current["ts"] = max(current["ts"] or 0, int(ts))
        for block in blocks:
            kind = block.get("type")
            if kind == "text":
                text = clean_text(block.get("text"))
                if text:
                    current["answers"].append(text)
            elif kind == "tool_use":
                payload = block.get("tool_use") or {}
                current["tools"][payload.get("name") or "tool"] += 1
                tool_input = payload.get("input")
                if isinstance(tool_input, dict) and isinstance(tool_input.get("sql"), str):
                    current["sql"].append(tool_input["sql"])
    return turns


def new_turns(turns: list[dict], watermark_ms: int | None) -> list[dict]:
    if watermark_ms is None:
        return turns
    # A turn without timestamps cannot be placed in time; keep it rather than lose work.
    return [t for t in turns if t["ts"] is None or t["ts"] > watermark_ms]


def clip(text: str, limit: int) -> str:
    """Keep the start and the end, where questions and conclusions usually are."""
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    if len(text) <= limit:
        return text
    head = int(limit * 0.4)
    return text[:head].rstrip() + "\n…（中略）…\n" + text[-(limit - head):].lstrip()


def render_thread(n: int, row: dict, turns: list[dict], total_turns: int, hist: dict) -> str:
    lines = [f"## T{n}: {row.get('title') or '(無題)'}",
             f"- updated: {row.get('updated', '?')} / msgs: {row.get('msgs', '?')} / "
             f"新しいターン: {len(turns)} / 全 {total_turns}"]
    body_chars = 0
    for i, turn in enumerate(turns, 1):
        answer = "\n\n".join(turn["answers"][-2:]) or "(テキスト応答なし)"
        part = [f"### Q{i}", clip(turn["prompt"], hist["max_prompt_chars"]),
                f"### A{i}", clip(answer, hist["max_answer_chars"])]
        for sql in turn["sql"][: hist["max_sql_per_turn"]]:
            part.append("- SQL: `" + clip(" ".join(sql.split()), hist["max_sql_chars"]) + "`")
        if turn["tools"]:
            part.append("- tools: " + ", ".join(f"{k}×{v}" for k, v in turn["tools"].most_common(6)))
        chunk = "\n".join(part)
        if body_chars + len(chunk) > hist["max_thread_chars"] and i > 1:
            lines.append(f"（以降 {len(turns) - i + 1} ターン省略）")
            break
        lines.append(chunk)
        body_chars += len(chunk)
    return "\n".join(lines)


def should_skip_title(title: str, hist: dict) -> bool:
    return any(p in (title or "") for p in hist["skip_title_patterns"])


def should_skip_thread(turns: list[dict], hist: dict) -> bool:
    first = turns[0]["prompt"] if turns else ""
    return any(p in first for p in hist["skip_first_message_patterns"])


def build_digest(since, until, rows, fetch_transcript, hist, watermark_ms, incomplete):
    stats = Counter(listed=len(rows))
    candidates = []
    for row in rows.values():
        if should_skip_title(row.get("title", ""), hist):
            stats["skipped_title"] += 1
            continue
        msgs = int(row["msgs"]) if str(row.get("msgs", "")).isdigit() else 0
        if msgs < hist["min_messages"]:
            stats["skipped_small"] += 1
            continue
        candidates.append((msgs, row))
    candidates.sort(key=lambda c: c[0], reverse=True)

    sections, total_chars, fetched = [], 0, 0
    for _, row in candidates:
        if fetched >= hist["max_transcripts"]:
            stats["skipped_budget"] += 1
            continue
        try:
            turns = parse_transcript(fetch_transcript(row["id"]))
        except RuntimeError:
            stats["transcript_errors"] += 1
            continue
        fetched += 1
        if not turns or should_skip_thread(turns, hist):
            stats["skipped_automation_or_subagent"] += 1
            continue
        fresh = new_turns(turns, watermark_ms)
        if not fresh:
            stats["skipped_no_new_turns"] += 1
            continue
        section = render_thread(len(sections) + 1, row, fresh, len(turns), hist)
        if total_chars + len(section) > hist["max_digest_chars"]:
            stats["skipped_digest_cap"] += 1
            continue
        sections.append(section)
        total_chars += len(section)
        stats["used"] += 1
        stats["turns"] += len(fresh)

    header = [
        "# CoCo 履歴ダイジェスト（非公開・問題生成専用。コミット禁止）",
        f"- 期間: {iso(since)} 〜 {iso(until)}",
        f"- スレッド: 使用 {stats['used']} / 一覧 {stats['listed']}",
    ]
    if incomplete:
        header.append("- 取得できなかった日: " + "; ".join(incomplete))
    if not sections:
        header.append("\n（この期間に新しい作業スレッドはありません）")
    return "\n".join(header) + "\n\n" + "\n\n".join(sections) + "\n", stats


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="digest path (scratch dir, never the repo)")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--since", help="override the window start (ISO 8601)")
    parser.add_argument("--connection", help="cortex connection name (local runs only)")
    args = parser.parse_args()

    config = load_config()
    hist = config["history"]
    now = now_jst()
    since, until = history_window(load_index(args.data_dir), config, now)
    if args.since:
        since = parse_iso(args.since)
    watermark_ms = int(since.timestamp() * 1000)

    runner = lambda a: run_cortex(a, args.connection)  # noqa: E731
    rows, incomplete = list_threads(since, until, runner)
    fetch = lambda tid: runner(["conversations", "transcript", "--output=json", tid])  # noqa: E731
    digest, stats = build_digest(since, until, rows, fetch, hist, watermark_ms, incomplete)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(digest, encoding="utf-8")
    (args.out.parent / "watermark.txt").write_text(iso(until), encoding="utf-8")
    print(json.dumps({
        "ok": True, "since": iso(since), "until": iso(until), "watermark": iso(until),
        "digest": str(args.out), "digest_chars": len(digest), "incomplete": incomplete, **stats,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
