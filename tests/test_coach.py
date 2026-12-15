import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import auth, coach, db, main
from app.llm import BudgetExceeded


class CoachTest(unittest.TestCase):
    url = "/api/pages/1/coach"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(db, "DB_PATH", str(Path(tmp.name) / "test.db")))
        db.init()
        self.model = self.enterContext(patch.object(coach, "chat_json"))
        for i in (1, 2):
            db.run("INSERT INTO users(id,email) VALUES(?,?)", i, f"{i}@example.com")
            db.run("INSERT INTO sessions(token,user_id) VALUES(?,?)", str(i), i)
        for i in range(1, 9):
            db.run("INSERT INTO domains(id,name,key,status) VALUES(?,?,?,?)",
                   i, f"领域{i}", str(i), "ready" if i < 8 else "pending")
            db.run("INSERT INTO user_domains(user_id,domain_id,label) VALUES(?,?,?)",
                   1 if i <= 4 else 2, i, f"个人标签{i}")
        data = (main.ROOT / "fixtures/递归.json").read_text()
        db.run("INSERT INTO concepts(id,name,key) VALUES(1,'递归','recursion')")
        db.run("INSERT INTO domain_nodes(domain_id,concept_id,stage,ord) VALUES(1,1,0,1)")
        db.run("INSERT INTO pages(id,domain_id,concept_id,level,status,data) VALUES(1,1,1,'进阶','ready',?)", data)
        self.client = TestClient(main.app, follow_redirects=False)
        self.addCleanup(self.client.close)
        self.client.cookies.set(auth.COOKIE, "1")

    def view(self):
        response = self.client.get("/p/1/coach")
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["cache-control"])
        return response.text

    def turn(self, action, result=None, status=200, **kwargs):
        self.model.return_value = result
        version = coach.load(1, 1)[0]
        response = self.client.post(self.url, json=dict(version=version, action=action, **kwargs))
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(coach.load(1, 1)[0], version + int(status == 200))
        self.view()
        return coach.load(1, 1)[1]

    def answer(self, score=4, correct=True):
        return self.turn("answer", dict(correct=correct, score=score, feedback="这一步的理由",
                                         question=f"变式{self.model.call_count}"), answer="我的推理")

    def diagnose(self, target=4):
        self.turn("start", dict(questions=list("甲乙丙丁")), target=target)
        for _ in range(4):
            state = self.answer()
        self.assertEqual(state["stage"], "map")
        self.assertEqual(state["skills"][0]["level"], 0)
        return state

    def test_domain_boundaries(self):
        home = self.client.get("/").text
        self.assertEqual(home.count('class="dcard"'), 9)
        self.assertEqual(home.count('个人标签'), 3)
        mine = self.client.get("/my-domains").text
        self.assertEqual(mine.count('个人标签'), 4)
        self.assertNotIn("个人标签5", mine)
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/my-domains").status_code, 303)
        self.assertNotIn("个人标签", self.client.get("/").text)
        public = self.client.get("/domains").text
        self.assertEqual(public.count('class="dcard"'), 7)
        self.assertNotIn("领域8", public)
        self.assertNotIn("个人标签", public)

    def test_isolation_and_conflict(self):
        self.turn("start", dict(questions=["独有题目<script>", "隐藏第二题", "三", "四"]))
        self.assertEqual(self.model.call_args.kwargs["actor"], "u1")
        html = self.view()
        self.assertIn("独有题目&lt;script&gt;", html)
        self.assertNotIn("隐藏第二题", html)
        self.assertIn("回到一对一家教", self.client.get("/").text)
        self.assertEqual(self.client.post(self.url, json=dict(action="reset", version=0)).status_code, 409)
        self.turn("final", status=400)
        self.turn("explain", status=400)
        self.client.cookies.set(auth.COOKIE, "2")
        self.assertNotIn("独有题目", self.view())
        self.assertNotIn("回到一对一家教", self.client.get("/").text)
        self.client.cookies.clear()
        self.assertEqual(self.client.get("/p/1/coach").status_code, 303)
        self.assertEqual(self.client.post(self.url, json=dict(action="start", version=0)).status_code, 401)
        self.model.assert_called_once()

    def test_single_question_and_independent_evidence(self):
        self.assertEqual(coach.question("输出是什么？为什么？提示在这里。"), "输出是什么？")
        self.assertEqual(coach.question("print('?') 的输出是什么？"), "print('?') 的输出是什么？")
        self.diagnose()
        self.turn("practice", {"question": "甲"}, focus=0)
        self.assertEqual(self.answer()["skills"][0]["level"], 0)
        self.assertEqual(self.answer()["skills"][0]["level"], 4)

    def test_bad_output_and_budget_do_not_advance(self):
        self.turn("start", dict(questions=["题目"]), 503)
        self.turn("start", dict(questions=list("甲乙丙丁")))
        self.turn("answer", dict(correct="false", score=4, feedback="错误格式"), 503, answer="推理")
        self.model.side_effect = BudgetExceeded("超额")
        self.turn("answer", status=429, answer="推理")
        with patch.object(main, "USER_DAILY_AI", 0):
            self.turn("answer", status=429, answer="推理")
            self.assertEqual(self.turn("reset"), {})

    def test_guided_answers_are_not_evidence(self):
        self.diagnose(target=5)
        self.turn("practice", {"question": "新题"}, focus=2)
        self.answer(1, False)
        self.answer(1, False)
        self.assertEqual(json.loads(self.model.call_args.args[0][1]["content"])["previous_errors"], 1)
        self.assertEqual(self.answer(5)["skills"][2]["level"], 0)
        self.turn("explain", dict(feedback="解答", question="新题二"))
        self.assertEqual(self.answer(5)["skills"][2]["level"], 0)
        self.assertEqual(self.answer(5)["skills"][2]["level"], 4)
        self.assertEqual(self.answer(5)["skills"][2]["level"], 5)

    def test_review_demotion_and_final_recovery(self):
        self.diagnose()
        for i in range(4):
            self.turn("practice", {"question": f"新题{i}"}, focus=i)
            state = self.answer()
        self.assertEqual(state["stage"], "review")
        self.turn("practice", {"question": "复习"})
        state = self.answer(1, False)
        self.assertEqual(state["skills"][0]["level"], 3)
        self.answer()
        self.answer()
        state = self.answer()
        self.assertEqual(state["stage"], "review")
        self.turn("practice", {"question": "复习二"})
        self.assertEqual(self.answer()["stage"], "ready")
        self.turn("final", dict(questions=list("一二三四五")))
        for _ in range(4):
            self.answer()
        state = self.answer(1, False)
        self.assertEqual(state["stage"], "map")
        self.turn("practice", {"question": "补练"}, focus=state["focus"])
        self.answer()
        state = self.answer()
        if state["stage"] == "review":
            self.turn("practice", {"question": "插练"})
            state = self.answer()
        self.assertEqual(state["stage"], "ready")
        self.turn("final", dict(questions=list("ABCDE")))
        for _ in range(5):
            state = self.answer()
        self.assertEqual(state["stage"], "done")
        self.assertIn("最值得回顾", self.view())
        self.assertIsNone(db.one("SELECT * FROM progress"))
