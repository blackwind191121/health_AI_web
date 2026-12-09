"""訓練中的網址：開始計時、對話、家屬插話、呼叫醫師與考核。"""
import asyncio
import json
import random
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from . import exam, progress, roles, rules, security, storage
from .case_routes import public_case
from .errors import ApiError, log_error
from .security import Auth, require_user

router = APIRouter()
one_at_a_time = security.OneAtATime()


# ---------- 一回合訓練的狀態 ----------

@dataclass
class Training:
    """存在記憶體裡，重新啟動伺服器就會清空；案例、對話紀錄與成績不受影響。"""
    deadline: float | None = None       # 結束時間（秒）；None 代表還沒按開始
    coma: bool = False                  # 病人是否半昏迷
    quiet_turns: int = 0                # 家屬被安撫後，還有幾句不插話
    interrupt_step: int = 0             # 目前用到第幾段插話機率
    exam_phase: str | None = None       # 呼叫醫師時決定：general 提前、final 時間到
    outcome: exam.Outcome | None = None  # 本回合的考核結果
    round_id: str = field(default_factory=lambda: uuid.uuid4().hex)  # 這一回合的紀錄編號，教師端用它找對話
    started: bool = False               # 練習紀錄是否已建立

    def remaining_ms(self) -> int | None:
        return None if self.deadline is None else max(0, int((self.deadline - time.time()) * 1000))


_trainings: dict[int, Training] = {}
watching: dict[int, int] = {}  # user_id → 開著幾個對話頁面（教師端用來顯示「在病房裡」）


def training_of(user_id: int) -> Training:
    return _trainings.setdefault(user_id, Training())


def now_text() -> str:
    # 精確到微秒：同一秒內開始的兩回合，教師端才排得出先後
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def open_round(user_id: int, training: Training, case: dict | None) -> str:
    """第一次用到這一回合時，建立練習紀錄（案例摘要、開始時間），之後只回傳編號。"""
    if not training.started:
        training.started = True
        case = case or {}
        patient, meta = case.get("patient", {}), case.get("meta", {})
        storage.save_round(user_id, training.round_id, {
            "round_id": training.round_id, "started_at": now_text(), "ended_at": None,
            "case_id": meta.get("case_id"), "level": meta.get("users_level"),
            "topic": (meta.get("pain_topic") or {}).get("label"),
            "diagnosis": patient.get("diagnosis") or patient.get("illnesses_name"),
            "patient_name": patient.get("patient_name"), "status": "practicing", "passed": None,
        })
    return training.round_id


def require_case(user_id: int, status: int = 404) -> dict:
    case = storage.load_case(user_id)
    if not case:
        raise ApiError(status, "請先生成案例")
    return case


# ---------- 開始訓練 ----------

@router.get("/api/chat/user_state")
def user_state(auth: Auth = Depends(require_user)):
    return {"ok": True, "userId": auth.user_id,
            **{name: auth.user[name] for name in ("play_count", "login_count", "users_level", "level_times")}}


@router.get("/case/json")
@router.get("/api/case/json")
def case_json(auth: Auth = Depends(require_user)):
    return public_case(require_case(auth.user_id))


@router.post("/api/chat/bind_case")
def bind_case(auth: Auth = Depends(require_user)):
    case_id = require_case(auth.user_id)["meta"]["case_id"]
    return {"ok": True, "caseId": case_id, "sig": case_id, "sessionKey": auth.training_key}


@router.post("/api/chat/reset")
def reset(auth: Auth = Depends(require_user)):
    """重新開始一回合。時間由伺服器依等級決定，不使用瀏覽器傳來的長度。"""
    duration = rules.duration_ms(auth.user["users_level"])
    training = _trainings[auth.user_id] = Training(deadline=time.time() + duration / 1000)
    open_round(auth.user_id, training, storage.load_case(auth.user_id))
    return {"ok": True, "remainingMs": training.remaining_ms(), "gameOver": False,
            "reason": "user_reset", "sessionKey": auth.training_key}


@router.get("/api/chat/stream")
async def stream(request: Request, auth: Auth = Depends(require_user)):
    """保持連線（SSE）。目前只在連線時送一次剩餘時間，之後每 25 秒送一個空訊息避免斷線。"""
    async def events():
        watching[auth.user_id] = watching.get(auth.user_id, 0) + 1
        try:
            yield f"data: {json.dumps({'type': 'hello', 'now': int(time.time() * 1000)})}\n\n"
            yield f"data: {json.dumps({'type': 'timer', 'remainingMs': training_of(auth.user_id).remaining_ms()})}\n\n"
            while not await request.is_disconnected():
                await asyncio.sleep(25)
                yield ": keepalive\n\n"
        finally:
            watching[auth.user_id] -= 1
    return StreamingResponse(events(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})


@router.get("/api/chat/history")
def history(role: str = "", case_id: str = "", sig: str = "", auth: Auth = Depends(require_user)):
    # 網頁會附上案例條件，但紀錄檔只有本回合的對話，沿用舊版：有附條件就不重播舊台詞
    if case_id or sig:
        return {"ok": True, "items": []}
    items = [
        {"role": "user" if line["user_chat"] else "assistant", "content": line["user_chat"] or line["npc_chat"],
         "npc_role": line["npc_role"], "created_at": line["ts"]}
        for line in storage.read_log(auth.user_id, training_of(auth.user_id).round_id)
        if line["kind"] == "chat" and (not role or line["npc_role"] == role)
    ]
    return {"ok": True, "items": items[-100:]}


# ---------- 畫面上的動作 ----------

@router.post("/api/chat/action")
def action(auth: Auth = Depends(require_user)):
    security.chat_limit.check(str(auth.user_id))
    name = str(auth.body.get("action") or auth.body.get("text") or "").strip()
    training = training_of(auth.user_id)
    extra = auth.body.get("extra")
    ui_event = extra.get("uiEvent") if isinstance(extra, dict) else None
    key = open_round(auth.user_id, training, storage.load_case(auth.user_id))
    if ui_event:
        # 畫面操作的紀錄（例如「summon_doctor」按鈕被按下），真正的動作會另外送一次
        storage.add_event(auth.user_id, key, "ui", ui_event)
    else:
        storage.add_event(auth.user_id, key, name[:60])
    if name in ("summon_doctor", "call_doctor", "auto_call_doctor"):
        # 呼叫的當下就決定是「提前」或「時間到」，之後打字花的時間不影響語氣
        training.exam_phase = exam.exam_phase(training.remaining_ms())
    elif name == "patient_coma":
        training.coma = True
    return {"ok": True}


# ---------- 家屬插話 ----------

INTERRUPT_CHANCES = [0.3, 0.5, 0.7, 1.0]  # 第四句一定插話（論文 43–45 頁）
QUIET_TURNS = 3


def calm_family(training: Training) -> None:
    training.quiet_turns = QUIET_TURNS
    training.interrupt_step = 0


def family_interrupts(training: Training) -> bool:
    """學員每對病人或護理師說一句話，就決定一次家屬要不要插話。"""
    if training.quiet_turns > 0:
        training.quiet_turns -= 1
        return False
    if random.random() < INTERRUPT_CHANCES[training.interrupt_step]:
        training.interrupt_step = 0
        return True
    training.interrupt_step += 1
    return False


# ---------- 對話 ----------

@router.post("/api/chat/send")
def send(auth: Auth = Depends(require_user)):
    security.chat_limit.check(str(auth.user_id))
    text = str(auth.body.get("text") or "").strip()
    role = str(auth.body.get("npcRole") or "patient").lower()
    if not text:
        raise ApiError(400, "請先輸入內容")
    if role not in roles.ROLE_LABELS:
        raise ApiError(400, "沒有這個對話對象")
    one_at_a_time.start(auth.user_id)
    try:
        case = require_case(auth.user_id, status=409)
        if role == "doctor":
            return report_to_doctor(auth, case, text)
        return talk(auth, case, role, text)
    finally:
        one_at_a_time.finish(auth.user_id)


def talk(auth: Auth, case: dict, role: str, text: str) -> dict:
    user_id, level = auth.user_id, auth.user["users_level"]
    training = training_of(user_id)
    key = open_round(user_id, training, case)
    log = storage.read_log(user_id, key)  # 在這一句之前的對話
    storage.add_learner_line(user_id, key, role, text)
    if auth.body.get("patient_in_coma") is True:
        training.coma = True
    if roles.is_reassuring(text):
        calm_family(training)

    speaker, reason = role, "standard_reply"
    if role != "family" and family_interrupts(training):
        speaker, reason = "family", "family_interrupt"
        just_now = [{"kind": "chat", "role": "user", "npc_role": role, "user_chat": text, "npc_chat": None}]
        reply = roles.family_interruption(case, level, log + just_now)
    elif role == "patient" and training.coma:
        reason = "patient_coma"
        reply = roles.confused_patient(case)
    else:
        reply, calmed = roles.reply_as(case, role, level, log, text, training.coma)
        if calmed and role == "family":
            calm_family(training)

    storage.add_npc_line(user_id, key, speaker, reply)
    return {"ok": True, "reply": reply, "npcRole": speaker, "npcName": roles.role_name(case, speaker),
            "remainingMs": training.remaining_ms(), "gameOver": False, "reason": reason}


# ---------- 醫師考核：一次回報、評分、結算，然後結束本回合 ----------

def report_to_doctor(auth: Auth, case: dict, text: str) -> dict:
    user_id = auth.user_id
    training = training_of(user_id)
    key = open_round(user_id, training, case)
    case_id = case["meta"]["case_id"]
    storage.add_learner_line(user_id, key, "doctor", text)

    def remember(outcome: exam.Outcome) -> None:
        training.outcome = outcome
        if not outcome.saved:
            storage.add_npc_line(user_id, key, "doctor", outcome.reply)
            storage.update_round(user_id, key, {
                "status": "finished", "passed": outcome.passed, "ended_at": now_text(), "phase": outcome.phase,
                "report": outcome.report, "items": outcome.items, "evidence": outcome.evidence, "feedback": outcome.reply,
            })

    def save(outcome: exam.Outcome) -> bool:
        try:
            return progress.save_result(user_id, case_id, outcome.passed, result_record(auth, case, outcome))
        except Exception as error:
            log_error("database", error)
            raise

    previous = training.outcome if training.outcome and training.outcome.case_id == case_id else None
    phase = training.exam_phase or exam.exam_phase(training.remaining_ms())
    outcome = exam.run_exam(text, case, phase, previous, remember, save)
    return {"ok": True, "reply": outcome.reply, "npcRole": "doctor", "npcName": roles.role_name(case, "doctor"),
            "gameOver": True, "examPassed": outcome.passed, "progressCounted": outcome.counted,
            "examItems": outcome.items, "reason": "exam_pass_one_shot" if outcome.passed else "exam_fail_one_shot"}


def result_record(auth: Auth, case: dict, outcome: exam.Outcome) -> dict:
    """存進資料庫的完整紀錄，給日後分析使用，不會傳給瀏覽器。"""
    details = asdict(outcome)
    chats = [line for line in storage.read_log(auth.user_id, training_of(auth.user_id).round_id) if line["kind"] == "chat"]
    return {
        "status": "exam_passed" if outcome.passed else "exam_failed",
        "examResult": {
            "examFinished": True, "caseId": outcome.case_id, "phase": outcome.phase, "success": outcome.passed,
            "assessment": {name: details[name] for name in ("report", "items", "evidence", "preliminary")}
            | {"feedback": outcome.reply},
            "timestamp": int(time.time() * 1000),
        },
        "user": {"id": auth.user_id},
        "case": {"id": outcome.case_id, "payload": case},
        "chats": [{"role": line["role"], "npcRole": line["npc_role"], "text": line["user_chat"] or line["npc_chat"],
                   "ts": line["ts"]} for line in chats],
    }
