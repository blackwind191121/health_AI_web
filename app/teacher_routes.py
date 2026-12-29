"""教師端的網址：即時狀況、本堂課程、名下學生、練習紀錄。只有 .env 的 TEACHER_EMAILS 能使用。"""
import re
import time

from fastapi import APIRouter, Depends

from . import case_routes, chat_routes, classroom, rules, security, storage, teachers
from .errors import ApiError
from .security import Auth, require_teacher

router = APIRouter(prefix="/api/teacher")
ONLINE_SECONDS = 120  # 這段時間內有操作，就算在線上


def student_id_of(value) -> int:
    if not re.fullmatch(r"\d{1,10}", str(value or "")):
        raise ApiError(400, "學生編號格式錯誤")
    return int(value)


def my_student(auth: Auth, value) -> int:
    """只能看自己名下的學生。"""
    student_id = student_id_of(value)
    if not teachers.has_student(auth.user_id, student_id):
        raise ApiError(403, "這位學生不在你的名下")
    return student_id


def public_student(row: dict) -> dict:
    student_no = classroom.student_no_of(row["email"])
    return {"id": int(row["id"]), "name": row["name"] or "（未命名）",
            "account": f"學號 {student_no}" if student_no else row["email"], "classAccount": bool(student_no),
            "picture": row.get("picture") or "", "level": row["users_level"], "levelTimes": row["level_times"]}


# ---------- 本堂課程 ----------

@router.get("/me")
def me(auth: Auth = Depends(require_teacher)):
    return {"ok": True, "name": auth.user["name"], "course": teachers.course_codes(auth.user_id),
            "topics": [t for t in case_routes.PAIN_TOPICS if t["code"] != "any"]}


@router.post("/course")
def set_course(auth: Auth = Depends(require_teacher)):
    codes = auth.body.get("codes")
    known = {t["code"] for t in case_routes.PAIN_TOPICS if t["code"] != "any"}
    if not isinstance(codes, list) or not all(code in known for code in codes):
        raise ApiError(400, "沒有這個疼痛主題")
    teachers.set_course(auth.user_id, sorted(set(codes)))
    return {"ok": True, "course": teachers.course_codes(auth.user_id)}


# ---------- 名下學生 ----------

@router.get("/users")
def find_users(q: str = "", auth: Auth = Depends(require_teacher)):
    rows = teachers.find_users(q.strip()[:50])
    return {"ok": True, "items": [
        public_student(row) | {"mine": row["teacher_id"] == auth.user_id,
                               "teacherName": row["teacher_name"] if row["teacher_id"] else None}
        for row in rows if not security.is_teacher(row["email"])
    ]}


@router.post("/students/add")
def add_student(auth: Auth = Depends(require_teacher)):
    student_id = student_id_of(auth.body.get("studentId"))
    if student_id == auth.user_id:
        raise ApiError(400, "不能把自己加入名下")
    teachers.add_student(auth.user_id, student_id)
    return {"ok": True}


@router.post("/students/remove")
def remove_student(auth: Auth = Depends(require_teacher)):
    teachers.remove_student(auth.user_id, student_id_of(auth.body.get("studentId")))
    return {"ok": True}


# ---------- 即時狀況 ----------

def live_status(student_id: int) -> dict:
    """伺服器記憶體裡的訓練狀態。重新啟動網站後，進行中的回合會顯示為尚未開始。"""
    training = chat_routes._trainings.get(student_id)
    seen = security.last_seen.get(student_id)
    in_ward = chat_routes.watching.get(student_id, 0) > 0
    status = {"state": "idle", "label": "尚未開始練習", "remainingMs": None, "inWard": in_ward,
              "online": in_ward or bool(seen and time.time() - seen < ONLINE_SECONDS),
              "lastSeenSec": int(time.time() - seen) if seen else None, "round": None, "turns": 0, "recent": []}
    if student_id in case_routes._running:
        status.update(state="generating", label="正在生成案例")
    elif training and training.deadline is not None:
        remaining = training.remaining_ms()
        if training.outcome:
            passed = training.outcome.passed
            status.update(state="passed" if passed else "failed", label="考核通過" if passed else "考核未通過")
        elif remaining:
            status.update(state="practicing", label="練習中", remainingMs=remaining)
        else:
            status.update(state="timeup", label="時間到，還沒向醫師回報")
    if training and training.started:
        info = storage.load_round(student_id, training.round_id) or {}
        lines = [line for line in storage.read_log(student_id, training.round_id) if line["kind"] == "chat"]
        status.update(round={key: info.get(key) for key in ("round_id", "topic", "diagnosis", "started_at")},
                      turns=sum(1 for line in lines if line["user_chat"]),
                      recent=[chat_line(line) for line in lines[-3:]])
    return status


@router.get("/live")
def live(auth: Auth = Depends(require_teacher)):
    students = [public_student(row) | live_status(int(row["id"])) for row in teachers.roster(auth.user_id)]
    return {"ok": True, "now": int(time.time() * 1000), "items": students,
            "durations": {level: rules.duration_ms(level) for level in (1, 2, 3)}}


# ---------- 練習紀錄 ----------

def chat_line(line: dict) -> dict:
    if line["kind"] == "event":
        return {"kind": "event", "type": line["type"], "payload": line.get("payload"), "ts": line["ts"]}
    learner = bool(line["user_chat"])
    return {"kind": "chat", "speaker": "learner" if learner else line["role"], "to": line["npc_role"],
            "text": line["user_chat"] if learner else line["npc_chat"], "ts": line["ts"]}


@router.get("/rounds")
def rounds(student: str = "", auth: Auth = Depends(require_teacher)):
    student_id = my_student(auth, student)
    items = []
    for info in storage.list_rounds(student_id):
        lines = storage.read_log(student_id, info["round_id"])
        turns = sum(1 for line in lines if line["kind"] == "chat" and line["user_chat"])
        items.append({key: info.get(key) for key in
                      ("round_id", "started_at", "ended_at", "topic", "diagnosis", "patient_name", "status", "passed", "level")}
                     | {"turns": turns})
    return {"ok": True, "items": items}


@router.get("/round")
def round_detail(student: str = "", round: str = "", auth: Auth = Depends(require_teacher)):
    student_id = my_student(auth, student)
    if not re.fullmatch(r"[a-f0-9]{32}", round):
        raise ApiError(400, "紀錄編號格式錯誤")
    info = storage.load_round(student_id, round)
    if not info:
        raise ApiError(404, "找不到這筆練習紀錄")
    graded, evidence = info.get("items") or {}, info.get("evidence") or {}
    items = [{"key": key, "label": label, "status": graded.get(key), "evidence": evidence.get(key, [])}
             for key, label in rules.ASSESSMENT_ITEMS.items()] if graded else []
    return {"ok": True, "round": info | {"items": items},
            "lines": [chat_line(line) for line in storage.read_log(student_id, round)]}
