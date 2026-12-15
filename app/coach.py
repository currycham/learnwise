"""一对一家教。模型负责出题和评单题，服务器决定出题顺序、证据与结课。"""
import json
import re
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import db, prompts
from .llm import LLMError, chat_json

LEVELS = ("尚未掌握", "听说过", "能跟上", "需引导", "可独立完成", "能讲清边界")


class Turn(BaseModel):
    version: int = Field(ge=0)
    action: Literal["start", "practice", "answer", "explain", "final", "reset"]
    target: Literal[4, 5] = 4
    focus: int = Field(default=0, ge=0)
    difficulty: Literal["简单", "适中", "挑战"] = "适中"
    answer: str = Field(default="", max_length=3000)


def load(uid, pid):
    row = db.one("SELECT version,state FROM coaching WHERE user_id=? AND page_id=?", uid, pid)
    return (row["version"], json.loads(row["state"])) if row else (0, {})


def conflict():
    raise HTTPException(409, "进度已更新，请刷新后继续。")


def save(uid, pid, version, state):
    payload = json.dumps(state, ensure_ascii=False)
    with db.db() as conn:
        if version:
            result = conn.execute("""UPDATE coaching SET state=?,version=version+1,updated_at=CURRENT_TIMESTAMP
                                     WHERE user_id=? AND page_id=? AND version=?""", (payload, uid, pid, version))
        else:
            result = conn.execute("INSERT OR IGNORE INTO coaching(user_id,page_id,version,state) VALUES(?,?,1,?)",
                                  (uid, pid, payload))
        if result.rowcount != 1:
            conflict()


def text(value, limit=800):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise LLMError("家教回复格式不正确")
    return value.strip()


def question(value):
    # 单独的问句之后不展示追加问题或提示，保留题干中的代码与数据。
    value = text(value)
    end = re.search(r"？(?![”’\"'」])|\?(?=\s|$)", value)
    if end and re.search(r"先回答[两二2]|[两二2]个小?问题", value[:end.start()]):
        raise LLMError("复合问题")
    return value[:end.end()] if end else value


def request(uid, data, task, target, **params):
    skills = [{k: chunk[k] for k in ("title", "one", "core", "myth", "criterion") if k in chunk}
              for chunk in data["chunks"]]
    context = dict(task=task, target=target, concept=data["concept"], skills=skills, **params)
    return chat_json([{"role": "system", "content": prompts.COACH_SYSTEM},
                      {"role": "user", "content": json.dumps(context, ensure_ascii=False)}],
                     tier="flash", task="tutor", actor=f"u{uid}", temperature=0.35, max_tokens=4000, timeout=90)


def assessment(uid, data, stage, target, skills):
    avoid = [q for skill in skills for q in skill["seen"][-2:]]
    if data.get("checkpoint"):
        avoid += [chunk["probe"] for chunk in data["chunks"]] + [data["checkpoint"]["q"]]
    questions = request(uid, data, stage, target, avoid=avoid).get("questions")
    count = len(skills) + (stage == "final")
    if not isinstance(questions, list) or len(questions) != count:
        raise LLMError("测评题数错误")
    questions = [question(q) for q in questions]
    if len(set(questions)) != count or set(avoid).intersection(questions):
        raise LLMError("测评题重复")
    return dict(stage=stage, target=target, skills=skills, questions=questions, focus=0,
                question=questions[0], failed=[], turns=max(sk["last"] for sk in skills), feedback="")


def record(skill, score, question):
    # 只收独立新题的证据。一次诊断仅给出估计，第二次印证后才确认等级。
    if question in skill["seen"]:
        return
    skill["seen"] = (skill["seen"] + [question])[-8:]
    confirmed = min(skill["best"], score)
    skill["level"] = max(skill["level"], confirmed)
    skill["best"] = max(skill["best"], score)


def demote(skill, target):
    skill["level"] = min(target - 1, max(0, skill["level"] - 1))
    skill["best"] = 0


def recommend(state):
    skills = state["skills"]
    weak = [i for i, sk in enumerate(skills) if sk["level"] < state["target"]]
    if not weak:
        state.update(stage="ready", question="")
        return
    focus = min(weak, key=lambda i: (skills[i]["level"], skills[i]["best"], i))
    state.update(stage="map", focus=focus, question="")


def finish_test_question(state, correct, score, feedback):
    i, skills = state["focus"], state["skills"]
    diagnostic = state["stage"] == "diagnose"
    if i < len(skills):
        skill = skills[i]
        if diagnostic:
            skill["estimate"] = score
            if correct:
                record(skill, score, state["question"])
        if not correct or (not diagnostic and score < state["target"]):
            skill.update(note=feedback, misses=skill["misses"] + 1)
            if not diagnostic:
                demote(skill, state["target"])
                state["failed"].append(i)
    elif not correct or score < state["target"]:
        # 综合题失误时回到证据最弱的一项。
        weakest = max(range(len(skills)), key=lambda j: skills[j]["misses"])
        if weakest not in state["failed"]:
            demote(skills[weakest], state["target"])
            state["failed"].append(weakest)
        skills[weakest]["misses"] += 1
        skills[weakest]["note"] = feedback
    if i + 1 < len(state["questions"]):
        state.update(focus=i + 1, question=state["questions"][i + 1])
        return
    state.pop("questions")
    if diagnostic:
        state["feedback"] = "诊断完成。先练最需要巩固的一项，也可以自己选。"
        recommend(state)
    elif state["failed"]:
        state["feedback"] = "终测还有薄弱点。补练达标后，再用一组新题检验。"
        recommend(state)
    else:
        state.update(stage="done", question="", feedback="各项技能和综合题均已通过。")


def practice_answer(state, result, correct, score, feedback, difficulty):
    skill = state["skills"][state["focus"]]
    state["turns"] += 1
    state["feedback"] = feedback
    review = state["review"]
    if correct:
        if not state["guided"]:
            record(skill, min(score, 3) if state["difficulty"] == "简单" else score, state["question"])
        state.update(errors=0, guided=False)
    else:
        skill.update(note=feedback, misses=skill["misses"] + 1)
        if review:
            demote(skill, state["target"])
        state.update(errors=(state["errors"] + 1) % 2, guided=True)
    skill["last"] = state["turns"]
    state["review"] = False
    # 间隔三次作答后穿插一次其他已达标技能，失手后留在该技能补练。
    due = [i for i, sk in enumerate(state["skills"]) if sk["level"] >= state["target"]
           and state["turns"] - sk["last"] >= 3]
    if due and correct and not review and skill["level"] >= state["target"]:
        state.update(stage="review", focus=min(due, key=lambda i: state["skills"][i]["last"]), question="")
        return
    if skill["level"] >= state["target"] and correct:
        recommend(state)
        return
    state.update(previous=state["question"], question=question(result.get("question")), difficulty=difficulty)


def advance(uid, data, state, turn):
    stage = state.get("stage")
    if turn.action == "reset":
        return {}
    if turn.action == "start" and not stage:
        skills = [dict(level=0, best=0, seen=[], misses=0, last=0, note="") for _ in data["chunks"]]
        return assessment(uid, data, "diagnose", turn.target, skills)
    if turn.action == "final" and stage == "ready":
        return assessment(uid, data, "final", state["target"], state["skills"])
    if turn.action == "practice" and stage in ("map", "review"):
        i = state["focus"] if stage == "review" else turn.focus
        if i >= len(state["skills"]):
            raise HTTPException(400, "请选择本页技能")
        skill = state["skills"][i]
        if stage == "map" and skill["level"] >= state["target"]:
            raise HTTPException(400, "请选择尚未达标的技能")
        difficulty = "适中" if stage == "review" else turn.difficulty
        result = request(uid, data, "practice", state["target"], focus=data["chunks"][i]["title"],
                         difficulty=difficulty, weakness=skill["note"], avoid=skill["seen"])
        state.update(stage="practice", focus=i, previous="", question=question(result.get("question")), review=stage == "review",
                     difficulty=difficulty, errors=0, guided=False, feedback="")
        return state
    explain = turn.action == "explain" and stage == "practice"
    if not explain and (stage not in ("practice", "diagnose", "final") or turn.action != "answer" or not turn.answer.strip()):
        raise HTTPException(400, "请按当前步骤作答")
    i = state["focus"]
    focus = data["chunks"][i]["title"] if i < len(data["chunks"]) else "综合应用"
    result = request(uid, data, "explain" if explain else "grade", state["target"], stage=stage, focus=focus,
                     question=state["question"], answer="" if explain else turn.answer.strip(),
                     previous_errors=state.get("errors", 0), previous_question=state.get("previous", ""),
                     next_difficulty=turn.difficulty,
                     avoid=state["skills"][i]["seen"] if stage == "practice" else [])
    feedback = text(result.get("feedback"))
    if explain:
        if state["review"]:
            demote(state["skills"][i], state["target"])
        state.update(previous=state["question"], question=question(result.get("question")), guided=True,
                     review=False, errors=0, feedback=feedback, difficulty=turn.difficulty)
        return state
    correct, score = result.get("correct"), result.get("score")
    if type(correct) is not bool or type(score) is not int or not 0 <= score <= 5:
        raise LLMError("家教评分格式错误")
    if stage == "practice":
        practice_answer(state, result, correct, score, feedback, turn.difficulty)
    else:
        finish_test_question(state, correct, min(score, 2) if not correct else score, feedback)
    return state
