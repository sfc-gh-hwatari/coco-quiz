#!/usr/bin/env python3
"""Collect recent release notes and product updates for the quiz (public sources only)."""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_DIR, JST, iso, load_config, load_feeds, load_index, now_jst, updates_since  # noqa: E402

SNOWFLAKE_CARD_RE = re.compile(
    r'<span>(?P<kind>[^<]{2,40})</span></span></div>\s*<p class="text-card-label">'
    r'(?P<date>[A-Z][a-z]+ \d{1,2}, \d{4})</p></div>\s*<a href="(?P<href>/en/release-notes/[^"]+)">'
    r'<h2[^>]*>(?P<title>.*?)</h2></a>\s*<article class="text-card-description">(?P<desc>.*?)</article>',
    re.S,
)
SNOWFLAKE_LINK_RE = re.compile(r'href="(?P<href>/en/release-notes/\d{4}/[^"]*?(?P<date>\d{4}-\d{2}-\d{2})-(?P<slug>[^"/]+))"')


def http_get(url: str, user_agent: str, timeout: int) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": user_agent, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
    return raw.decode(charset, errors="replace")


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(elem, *names) -> str | None:
    for child in elem:
        if _local(child.tag) in names and (child.text or "").strip():
            return child.text
    return None


def _atom_link(entry) -> str | None:
    links = [c for c in entry if _local(c.tag) == "link" and c.get("href")]
    for link in links:
        if link.get("rel", "alternate") == "alternate":
            return link.get("href")
    return links[0].get("href") if links else None


def parse_feed(xml_text: str) -> list[dict]:
    """RSS 2.0 <item> and Atom <entry>, namespace-agnostic."""
    root = ET.fromstring(xml_text.lstrip("\ufeff"))
    items = []
    for elem in root.iter():
        tag = _local(elem.tag)
        if tag == "item":
            items.append({
                "title": strip_html(_child_text(elem, "title")),
                "url": (_child_text(elem, "link") or "").strip(),
                "published": parse_date(_child_text(elem, "pubDate", "date", "published", "updated")),
                "summary": strip_html(_child_text(elem, "description", "encoded", "summary")),
            })
        elif tag == "entry":
            items.append({
                "title": strip_html(_child_text(elem, "title")),
                "url": (_atom_link(elem) or "").strip(),
                "published": parse_date(_child_text(elem, "updated", "published")),
                "summary": strip_html(_child_text(elem, "content", "summary")),
            })
    return items


def parse_snowflake_release_cards(page: str, base: str = "https://docs.snowflake.com") -> list[dict]:
    items = []
    for m in SNOWFLAKE_CARD_RE.finditer(page):
        try:
            published = datetime.strptime(m["date"], "%B %d, %Y").replace(tzinfo=timezone.utc)
        except ValueError:
            published = None
        items.append({
            "title": strip_html(m["title"]),
            "url": base + m["href"],
            "published": published,
            "summary": strip_html(m["desc"]),
            "kind": strip_html(m["kind"]),
        })
    if items:
        return items
    seen = set()  # markup changed: fall back to dated links, titled from the slug
    for m in SNOWFLAKE_LINK_RE.finditer(page):
        if m["href"] in seen:
            continue
        seen.add(m["href"])
        items.append({
            "title": m["slug"].replace("-", " "),
            "url": base + m["href"],
            "published": datetime.fromisoformat(m["date"]).replace(tzinfo=timezone.utc),
            "summary": "",
        })
    return items


def keyword_score(item: dict, keywords: list[str]) -> int:
    haystack = f"{item['title']} {item['summary']}".casefold()
    return sum(1 for k in keywords if k.casefold() in haystack)


def select_items(items: list[dict], keywords: list[str], since: datetime, limit: int, max_chars: int) -> list[dict]:
    picked = []
    for item in items:
        if not item["url"].startswith("https://"):
            continue
        published = item["published"]
        if published is not None and published < since:
            continue
        score = keyword_score(item, keywords) if keywords else 0
        if keywords and score == 0:
            continue
        picked.append({**item, "score": score})
    far_past = datetime(1970, 1, 1, tzinfo=timezone.utc)
    picked.sort(key=lambda i: (i["score"], i["published"] or far_past), reverse=True)
    out = []
    for item in picked[:limit]:
        summary = item["summary"]
        out.append({
            **item,
            "published": item["published"].astimezone(JST).strftime("%Y-%m-%d") if item["published"] else None,
            "summary": summary if len(summary) <= max_chars else summary[:max_chars].rstrip() + "…",
        })
    return out


def collect(source: dict, feeds: dict, since: datetime, upd: dict, fetch=http_get) -> dict:
    result = {"id": source["id"], "vendor": source["vendor"], "url": source["url"], "ok": False, "items": []}
    try:
        body = fetch(source["url"], feeds["user_agent"], feeds["timeout_seconds"])
        if source["kind"] == "snowflake_release_cards":
            items = parse_snowflake_release_cards(body)
        else:
            items = parse_feed(body)
        result["items"] = select_items(items, source["keywords"], since,
                                       upd["max_items_per_source"], upd["max_summary_chars"])
        result["ok"] = True
        result["parsed"] = len(items)
    except Exception as exc:  # one broken feed must not stop the others
        result["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    args = parser.parse_args()

    config, feeds = load_config(), load_feeds()
    now = now_jst()
    since = updates_since(load_index(args.data_dir), config, now)
    sources = [collect(s, feeds, since, config["updates"]) for s in feeds["sources"]]

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"generated_at": iso(now), "since": iso(since), "sources": sources},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "ok": any(s["ok"] for s in sources),
        "since": iso(since),
        "items": {s["id"]: len(s["items"]) for s in sources},
        "failed": {s["id"]: s["error"] for s in sources if not s["ok"]},
    }, ensure_ascii=False))
    return 0 if any(s["ok"] for s in sources) else 1


if __name__ == "__main__":
    sys.exit(main())
