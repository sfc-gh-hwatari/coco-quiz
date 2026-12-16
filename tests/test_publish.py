import copy
import json
import os
import random
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import crypto_box  # noqa: E402
import decrypt_recent  # noqa: E402
import publish  # noqa: E402
from common import load_config, now_jst  # noqa: E402

PASS = "correct horse battery staple test"
CONFIG = load_config()
TOPICS = [
    "Iceberg テーブルの外部カタログ連携", "Snowpipe Streaming の課金単位", "Dynamic Tables のリフレッシュ遅延",
    "Cortex Search のインデックス更新", "Hybrid Tables の主キー制約", "リーダーアカウントでの共有",
    "Time Travel の保持期間", "ネットワークポリシーの適用順序", "行アクセスポリシーの評価タイミング",
    "外部アクセス統合のネットワークルール", "セマンティックビューのメトリクス定義", "Streamlit アプリの実行ロール",
    "コンピュートプールの自動停止", "タグベースマスキングの継承", "リソースモニターの通知閾値",
    "検索最適化サービスの対象列", "マテリアライズドビューの保守コスト", "タスクグラフの依存関係",
    "アラートの実行条件", "データメトリクス関数のスケジュール",
]


def question(n: int, **over) -> dict:
    q = {
        "category": "snowflake", "origin": "history", "type": "single", "difficulty": 2,
        "tags": ["Iceberg"],
        "question": f"{TOPICS[n % len(TOPICS)]}について、正しい説明はどれですか？",
        "choices": ["説明 A", "説明 B", "説明 C", "説明 D"], "answer": [1],
        "explanation": "説明 B が正しく、他の選択肢はドキュメントの記述と異なります。",
        "sources": [{"title": "Iceberg tables", "url": "https://docs.snowflake.com/en/user-guide/tables-iceberg"}],
        "context": "小売業のデータ基盤で外部エンジンとの連携を検討した",
    }
    q.update(over)
    return q


def candidate(questions, summary=None) -> dict:
    return {"summary": summary or ["Iceberg のカタログ連携方式を整理した"], "questions": questions}


class GateTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.data = self.dir / "data"
        self.data.mkdir()
        os.environ["QUIZ_PASSPHRASE"] = PASS
        os.environ["QUIZ_DENYLIST"] = "ACME商事\nacme\nZetaCorp"

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop("QUIZ_DENYLIST", None)

    def run_publish(self, cand, **over):
        path = self.dir / "candidate.json"
        path.write_text(json.dumps(cand, ensure_ascii=False), encoding="utf-8")
        args = Namespace(candidate=path, extra_denylist=None, recent=None, watermark=None, date="2026-01-05",
                         data_dir=self.data, dry_run=False, drop_invalid=False, require_denylist=True)
        for k, v in over.items():
            setattr(args, k, v)
        return publish.publish(args)


class ValidationTest(GateTestBase):
    def test_valid_candidate_dry_run(self):
        code, report = self.run_publish(candidate([question(i) for i in range(6)]), dry_run=True)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["published"], 6)
        self.assertFalse((self.data / "crypto.json").exists())

    def errors_for(self, **over):
        code, report = self.run_publish(candidate([question(1, **over)] + [question(i) for i in range(2, 7)]), dry_run=True)
        self.assertEqual(code, 2)
        return " | ".join(p for e in report["errors"] for p in e["problems"])

    def test_denylist_ascii_word_boundary_and_japanese_substring(self):
        self.assertIn("denylist", self.errors_for(context="ＡＣＭＥの基盤を検討した"))  # full-width folds
        self.assertIn("denylist", self.errors_for(explanation="ACME商事の要件に合わせて説明 B が正しいとしました。"))
        code, _ = self.run_publish(candidate([question(1, context="acmeplus という一般語は誤検知しない")]
                                             + [question(i) for i in range(2, 7)]), dry_run=True)
        self.assertEqual(code, 0)

    def test_secret_terms_are_masked_in_report(self):
        problems = self.errors_for(question="ZetaCorp 向けの構成で正しいものはどれですか？")
        self.assertNotIn("ZetaCorp", problems)
        self.assertIn("secret denylist", problems)

    def test_blocked_patterns(self):
        self.assertIn("email", self.errors_for(context="連絡先 someone@example.com"))
        self.assertIn("org_account_identifier", self.errors_for(context="接続先 abcdefg-hi12345 を使用"))
        self.assertIn("account_locator", self.errors_for(context="ロケータ AB12345 のアカウント"))
        self.assertIn("long_number_id", self.errors_for(context="スレッド 1234567890 の内容"))
        self.assertIn("nonpublic_marker", self.errors_for(context="Private Preview の機能を検証した"))
        self.assertIn("public IP", self.errors_for(context="8.8.8.8 へ接続した"))

    def test_private_ip_ranges_are_allowed(self):
        code, report = self.run_publish(candidate([question(1, context="VPC 10.0.0.0/16 と 192.168.1.10 を使用")]
                                                  + [question(i) for i in range(2, 7)]), dry_run=True)
        self.assertEqual(code, 0, report)

    def test_sources_must_be_public_docs_over_https(self):
        self.assertIn("not in allowed_source_domains",
                      self.errors_for(sources=[{"title": "blog", "url": "https://example.com/post"}]))
        self.assertIn("https", self.errors_for(sources=[{"title": "doc", "url": "http://docs.snowflake.com/x"}]))
        self.assertIn("sources", self.errors_for(sources=[]))

    def test_answer_shapes(self):
        self.assertIn("exactly one answer", self.errors_for(answer=[0, 1]))
        self.assertIn("not every choice", self.errors_for(type="multi", answer=[0, 1, 2, 3]))
        self.assertIn("distinct 0-based", self.errors_for(answer=[7]))
        self.assertIn("truefalse choices", self.errors_for(type="truefalse", choices=["はい", "いいえ"], answer=[0]))
        code, _ = self.run_publish(candidate([question(1, type="truefalse", choices=[], answer=[1])]
                                             + [question(i) for i in range(2, 7)]), dry_run=True)
        self.assertEqual(code, 0)  # empty truefalse choices get the default pair

    def test_difficulty_below_minimum_is_rejected(self):
        self.assertIn("min_difficulty", self.errors_for(difficulty=1))
        code, _ = self.run_publish(candidate([question(1, difficulty=3)] + [question(i) for i in range(2, 7)]),
                                   dry_run=True)
        self.assertEqual(code, 0)

    def test_answer_that_stands_out_by_length_is_rejected(self):
        long_answer = "この選択肢だけが条件まで細かく書かれていて、正解だと長さで見抜けてしまう記述です"
        self.assertIn("much longer", self.errors_for(choices=["説明 A", long_answer, "説明 C", "説明 D"]))
        code, _ = self.run_publish(candidate([question(1, choices=["説明 A", long_answer, long_answer + "。", "説明 D"])]
                                             + [question(i) for i in range(2, 7)]), dry_run=True)
        self.assertEqual(code, 0)  # a distractor of similar length hides it

    def test_drop_invalid_keeps_the_rest(self):
        qs = [question(1, context="ACME の案件")] + [question(i) for i in range(2, 8)]
        code, report = self.run_publish(candidate(qs), dry_run=True, drop_invalid=True)
        self.assertEqual(code, 0)
        self.assertEqual(report["published"], 6)
        self.assertEqual(report["dropped_invalid"], [0])

    def test_too_few_questions(self):
        code, report = self.run_publish(candidate([question(i) for i in range(3)]), dry_run=True)
        self.assertEqual(code, 3)
        self.assertIn("need", report["error"])

    def test_duplicates_against_recent_are_dropped(self):
        recent = self.dir / "recent.json"
        recent.write_text(json.dumps([{"question": question(1)["question"]}], ensure_ascii=False), encoding="utf-8")
        code, report = self.run_publish(candidate([question(i) for i in range(1, 7)]), dry_run=True, recent=recent)
        self.assertEqual(code, 0)
        self.assertEqual(report["published"], 5)
        self.assertEqual(len(report["dropped_duplicates"]), 1)

    def test_missing_denylist_secret_fails_when_required(self):
        os.environ.pop("QUIZ_DENYLIST")
        code, report = self.run_publish(candidate([question(i) for i in range(6)]), dry_run=True)
        self.assertEqual(code, 1)
        self.assertIn("QUIZ_DENYLIST", report["error"])


class PublishTest(GateTestBase):
    def test_publish_encrypts_and_indexes(self):
        code, report = self.run_publish(candidate([question(i) for i in range(6)]), watermark="2026-01-05T06:30:00+09:00")
        self.assertEqual(code, 0, report)
        self.assertTrue(report["created_crypto"])
        index = json.loads((self.data / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["days"][0]["date"], "2026-01-05")
        self.assertEqual(index["days"][0]["count"], 6)
        self.assertEqual(index["history_watermark"], "2026-01-05T06:30:00+09:00")
        raw = (self.data / "q" / "2026-01-05.json.enc").read_text(encoding="utf-8")
        self.assertNotIn("Snowflake", raw)  # ciphertext only
        key = crypto_box.load_key(self.data, PASS)
        payload = json.loads(crypto_box.decrypt_text(key, json.loads(raw), "2026-01-05"))
        self.assertEqual(len(payload["questions"]), 6)
        self.assertTrue(all(q["id"].startswith("20260105-") for q in payload["questions"]))
        with self.assertRaises(crypto_box.CryptoError):  # label binds the file to its date
            crypto_box.decrypt_text(key, json.loads(raw), "2026-01-06")

    def test_republish_same_day_replaces_entry_and_keeps_watermark_monotonic(self):
        self.run_publish(candidate([question(i) for i in range(6)]), watermark="2026-01-05T06:30:00+09:00")
        code, _ = self.run_publish(candidate([question(i) for i in range(10, 17)]), watermark="2026-01-04T00:00:00+09:00")
        self.assertEqual(code, 0)
        index = json.loads((self.data / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(len(index["days"]), 1)
        self.assertEqual(index["days"][0]["count"], 7)
        self.assertEqual(index["history_watermark"], "2026-01-05T06:30:00+09:00")

    def test_changed_passphrase_is_refused(self):
        self.run_publish(candidate([question(i) for i in range(6)]))
        os.environ["QUIZ_PASSPHRASE"] = "a completely different passphrase"
        code, report = self.run_publish(candidate([question(i) for i in range(10, 16)]))
        self.assertEqual(code, 4)
        self.assertIn("does not match", report["error"])
        os.environ["QUIZ_PASSPHRASE"] = PASS

    def test_short_passphrase_is_refused(self):
        os.environ["QUIZ_PASSPHRASE"] = "short"
        code, report = self.run_publish(candidate([question(i) for i in range(6)]))
        self.assertEqual(code, 4)
        os.environ["QUIZ_PASSPHRASE"] = PASS

    def test_decrypt_recent_reads_back_published_days(self):
        self.run_publish(candidate([question(i) for i in range(6)]), date=now_jst().strftime("%Y-%m-%d"))
        key = crypto_box.load_key(self.data, PASS)
        items = decrypt_recent.recent_questions(self.data, key, 30, now_jst().date())
        self.assertEqual(len(items), 6)
        self.assertEqual(items[0]["correct"], ["説明 B"])

    def test_shuffled_choices_keep_the_same_answers(self):
        qs = [question(1), question(2, type="multi", choices=["甲", "乙", "丙", "丁", "戊"], answer=[0, 3]),
              question(3, type="truefalse", choices=["正しい", "誤り"], answer=[1])]
        before = [(list(q["choices"]), {q["choices"][i] for i in q["answer"]}) for q in qs]
        moved = 0
        for seed in range(20):
            shuffled = copy.deepcopy(qs)
            publish.shuffle_choices(shuffled, random.Random(seed))
            for q, (choices, correct) in zip(shuffled, before):
                self.assertEqual(sorted(q["choices"]), sorted(choices))
                self.assertEqual({q["choices"][i] for i in q["answer"]}, correct)
            self.assertEqual(shuffled[2]["choices"], ["正しい", "誤り"])  # true/false keeps its fixed order
            moved += shuffled[0]["answer"] != [1]
        self.assertGreater(moved, 0)


class CryptoTest(unittest.TestCase):
    def test_round_trip_and_tamper_detection(self):
        meta, key = crypto_box.new_crypto_meta(PASS, iterations=1000)
        self.assertEqual(crypto_box.key_from_meta(PASS, meta), key)
        env = crypto_box.encrypt_text(key, "こんにちは", "2026-01-01")
        self.assertEqual(crypto_box.decrypt_text(key, env, "2026-01-01"), "こんにちは")
        tampered = copy.deepcopy(env)
        tampered["ct"] = ("A" if env["ct"][0] != "A" else "B") + env["ct"][1:]
        with self.assertRaises(crypto_box.CryptoError):
            crypto_box.decrypt_text(key, tampered, "2026-01-01")
        with self.assertRaises(crypto_box.CryptoError):
            crypto_box.key_from_meta("wrong passphrase here!!", meta)

    def test_passphrase_normalisation(self):
        meta, _ = crypto_box.new_crypto_meta("  ＣＯＲＲＥＣＴ horse battery  ", iterations=1000)
        crypto_box.key_from_meta("CORRECT horse battery", meta)  # NFKC + trim on both sides


if __name__ == "__main__":
    unittest.main()
