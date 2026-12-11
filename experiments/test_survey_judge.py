"""Regression checks for conditional survey context, identity and full-cohort MAE."""
import csv
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import select_translation_judge as judge


class SurveyJudgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = judge.human_means(judge.DEFAULT_RATINGS)
        cls.frozen = judge.frozen_prompts(judge.DEFAULT_PROMPTS, cls.items)
        cls.prompts, rows = judge.survey_messages(cls.items, cls.frozen)
        cls.audit = {r["question"]: r for r in rows}

    def test_raw_means_match_survey_summary(self):
        with judge.DEFAULT_RATINGS.with_name("item-ratings.csv").open(encoding="utf-8-sig", newline="") as f:
            expected = {(int(r["문항 ID"]), r["번역 방식(원본 표기)"]): r for r in csv.DictReader(f)}
        for item in self.items:
            row = expected.pop((item["question"], item["method"]))
            self.assertEqual(item["translation"], row["한국어 번역"])
            self.assertAlmostEqual(item["human_mean"], float(row["11명 평균"]), delta=0.00000051)
        self.assertFalse(expected)

    def test_blind_prompts_cover_every_survey_candidate(self):
        self.assertEqual((len(self.items), len(self.audit), len(self.prompts)), (150, 30, 92))
        for item in self.items:
            key = item["candidate"]
            msg = self.prompts[key][0]["content"]
            self.assertIn("<TRAN_0>", msg)
            self.assertNotIn("human_mean", msg)
            if self.audit[item["question"]]["mode"] == "before_only":
                self.assertEqual(self.prompts[key], self.frozen[key])
            else:
                self.assertIn("== Post-click Visible DOM (s1.view.html) ==", msg)
                self.assertNotIn("interpreted_element_functions", msg)
        self.assertEqual(self.audit[5]["status"], "static_sidebar_label")
        self.assertEqual(self.audit[36]["status"], "no_visible_change")

    def test_uses_letter_click_after_setup(self):
        row = self.audit[29]
        self.assertEqual((row["before"], row["after"]), ("s1", "s2"))
        self.assertTrue(row["post_view"].endswith("s2.view.html"))
        item = next(i for i in self.items if i["question"] == 29)
        after = (judge.ROOT / row["post_view"]).read_text(encoding="utf-8")
        self.assertIn(after, self.prompts[item["candidate"]][0]["content"])

    def test_mae_weights_translation_methods(self):
        scores = {k: 4 for k in self.prompts}
        expected = sum(abs(i["human_mean"] - 4) for i in self.items) / 150
        self.assertAlmostEqual(judge.judge_mae(self.items, scores), expected)

    def test_recovers_explicit_final_scores_without_rescoring(self):
        for raw in ("Rationale. score: 4", "Rationale.\n**score: 4**", "4"):
            self.assertEqual(judge.final_score(raw), 4)
        for raw in ("Between 3 and 4", "score: 4 out of 5", "score: 14", ""):
            self.assertIsNone(judge.final_score(raw))

    def test_two_models_rank_only_complete_scores_and_resume_by_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            cfg = out / "models.json"
            config = {"local": {"endpoint": "http://localhost/v1/chat/completions",
                                "api_key_env": "TEST_KEY", "models": {"one": "1", "two": "2"}}}
            cfg.write_text(json.dumps(config), encoding="utf-8")
            argv = ["judge", "--config", str(cfg), "--models", "one", "two", "--out", tmp, "--workers", "3"]

            def reply(client, url, payload):
                return int(payload["model"]), payload["model"], "score: " + payload["model"], ("id", "stop", None, "{}")

            with (patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()),
                  patch.object(judge, "api_client", return_value=MagicMock()),
                  patch.object(judge, "call_api", side_effect=reply) as api):
                self.assertEqual(judge.main(), 0)
                self.assertEqual(api.call_count, 184)
                with (out / "ranking.csv").open(encoding="utf-8-sig", newline="") as f:
                    ranking = list(csv.DictReader(f))
                self.assertEqual([r["model"] for r in ranking], ["two", "one"])
                self.assertEqual([r["scored"] for r in ranking], ["92", "92"])
                with (out / "comparisons-two.csv").open(encoding="utf-8-sig", newline="") as f:
                    comparison = list(csv.DictReader(f))
                self.assertEqual(len(comparison), 150)
                self.assertAlmostEqual(sum(float(r["absolute_error"]) for r in comparison) / 150,
                                       float(ranking[0]["mae"]))
                self.assertEqual(judge.main(), 0)
                self.assertEqual(api.call_count, 184)
                config["local"]["endpoint"] = "http://localhost/other/chat/completions"
                cfg.write_text(json.dumps(config), encoding="utf-8")
                self.assertEqual(judge.main(), 0)
                self.assertEqual(api.call_count, 368)


if __name__ == "__main__":
    unittest.main()

