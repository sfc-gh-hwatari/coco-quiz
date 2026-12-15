import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import extract_history as eh  # noqa: E402
from common import JST, load_config  # noqa: E402

FIXTURE = (ROOT / "tests" / "fixtures" / "transcript_basic.jsonl").read_text(encoding="utf-8")
HIST = load_config()["history"]


class ParseTranscriptTest(unittest.TestCase):
    def test_groups_turns_and_strips_injected_text(self):
        turns = eh.parse_transcript(FIXTURE)
        self.assertEqual(len(turns), 2)
        first = turns[0]
        self.assertEqual(first["prompt"], "Iceberg テーブルを外部エンジンから読むにはどうすればいいですか？")
        self.assertNotIn("hidden", first["prompt"])
        self.assertIn("結論: カタログ統合を使うと外部エンジンから参照できます。", first["answers"])
        self.assertEqual(first["sql"], ["SHOW ICEBERG TABLES IN DATABASE SALES_DB"])
        self.assertEqual(first["tools"]["bash"], 1)
        self.assertEqual(first["ts"], 1100)  # latest reply in the turn, across the permission prompt
        self.assertEqual(turns[1]["ts"], 5000)

    def test_new_turns_respects_watermark(self):
        turns = eh.parse_transcript(FIXTURE)
        self.assertEqual([t["ts"] for t in eh.new_turns(turns, 2000)], [5000])
        self.assertEqual(len(eh.new_turns(turns, None)), 2)
        turns[1]["ts"] = None
        self.assertEqual(len(eh.new_turns(turns, 9999)), 1)  # untimed turns are kept

    def test_skips_automation_threads(self):
        turns = [{"prompt": "[COCO_QUIZ_DAILY] You are running unattended ..."}]
        self.assertTrue(eh.should_skip_thread(turns, HIST))
        self.assertFalse(eh.should_skip_thread([{"prompt": "AGENT TASK とは？"}], HIST))
        self.assertTrue(eh.should_skip_title("欠品 日次アラート - 2026-01-01", HIST))

    def test_clip_keeps_head_and_tail(self):
        text = "A" * 300 + "B" * 300
        clipped = eh.clip(text, 100)
        self.assertTrue(clipped.startswith("A" * 40))
        self.assertTrue(clipped.endswith("B" * 60))
        self.assertIn("中略", clipped)

    def test_strips_client_injected_wrappers(self):
        text = "計画を実行して<build-plan-context>\nIMPORTANT: todo\n</build-plan-context><system-reminder>x</system-reminder>"
        self.assertEqual(eh.clean_text(text), "計画を実行して")


class ListThreadsTest(unittest.TestCase):
    def test_pages_by_day_and_flags_caps(self):
        calls = []
        header = "id,updated,msgs,source,title\n"

        def runner(args):
            calls.append(args)
            if len(calls) == 1:
                return header + '1,2026-01-01 10:00,4,remote,"Title, with ""quotes"""\n'
            if len(calls) == 2:
                return "No matching conversations.\n"
            return header + "".join(f"{i},2026-01-03 10:00,2,remote,t{i}\n" for i in range(100, 200))

        since = datetime(2026, 1, 1, tzinfo=JST)
        rows, incomplete = eh.list_threads(since, since + timedelta(days=3), runner)
        self.assertEqual(len(calls), 3)
        self.assertEqual(rows["1"]["title"], 'Title, with "quotes"')
        self.assertEqual(len(rows), 101)
        self.assertEqual(len(incomplete), 1)
        self.assertIn("--limit=100", calls[0])
        self.assertTrue(calls[0][3].endswith("Z"))

    def test_failed_day_is_reported_not_fatal(self):
        def runner(args):
            raise RuntimeError("boom")

        since = datetime(2026, 1, 1, tzinfo=JST)
        rows, incomplete = eh.list_threads(since, since + timedelta(days=1), runner)
        self.assertEqual(rows, {})
        self.assertEqual(len(incomplete), 1)


class BuildDigestTest(unittest.TestCase):
    def test_digest_uses_new_turns_and_skips_noise(self):
        rows = {
            "10": {"id": "10", "updated": "2026-01-01 10:00", "msgs": "6", "title": "Iceberg の検討"},
            "11": {"id": "11", "updated": "2026-01-01 11:00", "msgs": "1", "title": "probe"},
            "12": {"id": "12", "updated": "2026-01-01 12:00", "msgs": "8", "title": "日次アラート"},
        }
        since = datetime(2026, 1, 1, tzinfo=JST)
        digest, stats = eh.build_digest(since, since + timedelta(days=1), rows, lambda _id: FIXTURE,
                                        HIST, 2000, [])
        self.assertEqual(stats["used"], 1)
        self.assertEqual(stats["skipped_small"], 1)
        self.assertEqual(stats["skipped_title"], 1)
        self.assertIn("料金はどうなりますか", digest)
        self.assertNotIn("外部エンジンから読む", digest)  # turn completed before the watermark

    def test_empty_window_says_so(self):
        since = datetime(2026, 1, 1, tzinfo=JST)
        digest, stats = eh.build_digest(since, since, {}, lambda _id: "", HIST, None, [])
        self.assertEqual(stats["used"], 0)
        self.assertIn("新しい作業スレッドはありません", digest)


if __name__ == "__main__":
    unittest.main()
