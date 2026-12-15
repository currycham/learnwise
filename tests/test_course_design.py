import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from app import coach, pipeline, schema
from app.config import ROOT
from app.llm import BudgetExceeded, OutputTruncated


class CourseDesignTests(unittest.TestCase):
    def setUp(self):
        self.page = json.loads((ROOT / "fixtures/递归.json").read_text())

    def test_legacy_and_new_page(self):
        old = json.loads((ROOT / "fixtures/边际效用.json").read_text())
        self.assertEqual(schema.validate(old), [])
        self.assertEqual(schema.validate(self.page), [])
        self.page["checkpoint"]["criteria"].pop()
        self.page["chunks"][1]["probe"] = "有几层？会停吗？"
        for q in self.page["quiz"]:
            if q["chunk"] == 4:
                q["chunk"] = 2
        self.page["practice"].reverse()
        errors = " ".join(schema.validate(self.page))
        for field in ("checkpoint", "probe", "quiz.chunk", "worked"):
            self.assertIn(field, errors)

    def test_map_goal(self):
        stages = [{"nodes": [{"name": f"技能{i}-{j}", "one_line": "根据订单判断是否需要转人工"} for j in range(5)]}
                  for i in range(3)]
        self.assertFalse(pipeline.check_map({"stages": stages}))
        stages[0]["nodes"][0]["one_line"] = "了解选品"
        self.assertTrue(pipeline.check_map({"stages": stages}))

    def test_targeted_question_repair(self):
        original = deepcopy(self.page)
        self.page["chunks"][0]["hint"] = "先想想。"
        with patch.object(pipeline, "chat_json", return_value={"0.hint": original["chunks"][0]["hint"],
                                                               "1.probe": "不应被改写？"}) as chat:
            result = pipeline.validate_candidate(self.page, dict, "test", retries=0)
        self.assertEqual(result, original)
        chat.assert_called_once()

    def test_review_retry_and_safety(self):
        ok = {"safe": True, "score": 9, "issues": []}
        with patch.object(pipeline, "chat_json", side_effect=[OutputTruncated(), ok]) as chat:
            self.assertEqual(pipeline.review_page(self.page, "推演", "test")["score"], 9)
            self.assertEqual([call.kwargs["effort"] for call in chat.call_args_list], ["high", "low"])
        for check in ({"safe": False, "issues": []}, {"safe": True}, {}):
            with patch.object(pipeline, "chat_json", return_value=check), self.assertRaises(pipeline.PipelineError):
                pipeline.review_page(self.page, "推演", "test")
        with patch.object(pipeline, "chat_json", side_effect=BudgetExceeded()) as chat, self.assertRaises(BudgetExceeded):
            pipeline.review_page(self.page, "推演", "test")
        chat.assert_called_once()

    def test_revised_page_needs_prerequisite_question(self):
        invalid = deepcopy(self.page)
        for q in invalid["quiz"]:
            if q["kind"] == "前置":
                q["kind"] = "本页"
        with patch.object(pipeline, "chat_json", return_value=self.page):
            self.assertEqual(pipeline.validate_candidate(invalid, dict, "test", retries=1), self.page)
        with self.assertRaises(pipeline.PipelineError):
            pipeline.validate_candidate(invalid, dict, "test", retries=0)

    def test_coach_uses_criteria_and_avoids_solved_examples(self):
        with patch.object(coach, "chat_json", return_value={"questions": list("甲乙丙丁")}) as chat:
            coach.advance(1, self.page, {}, coach.Turn(action="start", version=0))
        ctx = json.loads(chat.call_args.args[0][1]["content"])
        self.assertEqual(ctx["skills"][0]["criterion"], self.page["chunks"][0]["criterion"])
        self.assertIn(self.page["checkpoint"]["q"], ctx["avoid"])
