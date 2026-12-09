"""生成案例的網址：每日次數、避免重複生成、疼痛主題設定。"""
import json
import random
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from . import case_generator, config, db, security, storage, teachers
from .errors import ApiError, log_error
from .security import Auth, require_user

router = APIRouter(prefix="/api3001")

# ---------- 每個帳號每天可以生成幾個案例（台灣時間半夜 12 點換日） ----------

DAILY_LIMIT = 4
TAIWAN = timezone(timedelta(hours=8))


def taiwan_date(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(TAIWAN).date().isoformat()


def take_daily_generation(conn, user_id: int, today: str) -> bool:
    """用掉今天的一次額度。回傳 False 代表今天已經用完。"""
    # 「檢查」和「加一」在同一句 SQL，同時送出也不會超過上限
    used = db.run(conn, """
        UPDATE security_daily_usage SET generations = generations + 1
         WHERE user_id = %s AND usage_date = %s AND generations < %s
    """, (user_id, today, DAILY_LIMIT))
    if used.rowcount:
        return True
    # 沒改到：今天還沒有紀錄，或已經用完。新增成功就是今天第一次
    first = db.run(conn, "INSERT IGNORE INTO security_daily_usage (user_id, usage_date, generations) VALUES (%s, %s, 1)",
                   (user_id, today))
    return first.rowcount > 0


def use_generation(user_id: int) -> bool:
    """生成前登記：用掉今天一次額度並累計遊玩次數。回傳 False 代表今天已經用完。"""
    with db.connect() as conn:
        if not take_daily_generation(conn, user_id, taiwan_date()):
            return False
        db.run(conn, "UPDATE users SET play_count = play_count + 1 WHERE id = %s", (user_id,))
    return True


def is_admin(user_id: int) -> bool:
    admins = {sub.strip() for sub in config.get("ADMIN_GOOGLE_SUBS").split(",") if sub.strip()}
    with db.connect() as conn:
        identities = db.run(conn, "SELECT google_sub FROM auth_identities WHERE user_id = %s", (user_id,)).fetchall()
    return any(row["google_sub"] in admins for row in identities)


# ---------- 瀏覽器只拿得到這些欄位，標準答案不會送出去 ----------

def pick(source: dict | None, fields: str) -> dict:
    return {name: source[name] for name in fields.split() if source and name in source}


def public_case(case: dict) -> dict:
    person = "name doctor_name nurse_name family_name age gender image_path"
    return {
        "meta": pick(case.get("meta"), "user_id case_id users_level level_times pain_topic"),
        "patient": pick(case.get("patient"), "patient_name age gender height_cm weight_kg medical_record_number "
                        "Reason_for_admission diagnosis illnesses_name Hospital_department image_path coma_image"),
        "family": pick(case.get("family"), person),
        "doctor": pick(case.get("doctor"), person),
        "nurse": pick(case.get("nurse"), person),
        "objective": {"vitals": pick(case.get("objective", {}).get("vitals"),
                      "sbp_mmHg dbp_mmHg heart_rate_bpm respiratory_rate temperature_c spo2_pct")},
    }


# ---------- 疼痛主題（管理員設定，重新啟動後回到不限） ----------

PAIN_TOPICS = [
    {"code": "any", "label": "（不限主題）", "synonyms": []},
    {"code": "headache", "label": "頭痛", "synonyms": ["頭痛", "偏頭痛", "頭部痛"]},
    {"code": "abdominal_pain", "label": "腹痛/肚子痛", "synonyms": ["腹痛", "肚子痛", "胃痛"]},
    {"code": "chest_pain", "label": "胸痛/胸悶", "synonyms": ["胸痛", "胸悶"]},
    {"code": "back_pain", "label": "背痛", "synonyms": ["背痛", "下背痛"]},
    {"code": "toothache", "label": "牙痛", "synonyms": ["牙痛"]},
    {"code": "sore_throat", "label": "喉嚨痛", "synonyms": ["喉嚨痛", "喉嚨不適"]},
    {"code": "ear_pain", "label": "耳痛", "synonyms": ["耳痛", "耳朵痛"]},
    {"code": "joint_pain", "label": "關節痛", "synonyms": ["關節痛", "膝蓋痛", "肩痛"]},
    {"code": "limb_pain", "label": "四肢疼痛", "synonyms": ["手痛", "腳痛", "小腿痛", "手臂痛"]},
]
current_topic = PAIN_TOPICS[0]


def topic_for(user_id: int) -> dict:
    """在教師名下：從教師選的主題隨機抽一個（沒選就不限）。不在任何教師名下：用管理員的設定。"""
    try:
        codes = teachers.student_course(user_id)
    except Exception as error:  # 查不到教師設定時不擋住練習
        log_error("database", error)
        codes = None
    if codes is None:
        return current_topic
    chosen = [topic for topic in PAIN_TOPICS if topic["code"] in codes]
    return random.choice(chosen) if chosen else PAIN_TOPICS[0]


@router.get("/pain-categories")
def pain_categories(auth: Auth = Depends(require_user)):
    return {"ok": True, "items": PAIN_TOPICS}


@router.get("/pain-setting")
def get_pain_setting(auth: Auth = Depends(require_user)):
    return {"ok": True, "pain_code": current_topic["code"], "pain_label": current_topic["label"]}


@router.post("/pain-setting")
def set_pain_setting(auth: Auth = Depends(require_user)):
    global current_topic
    if not is_admin(auth.user_id):
        raise ApiError(403, "需要管理員權限")
    topic = next((t for t in PAIN_TOPICS if t["code"] == auth.body.get("pain_code")), None)
    if not topic:
        raise ApiError(400, "沒有這個疼痛主題")
    current_topic = topic
    return {"ok": True, "pain_code": topic["code"], "pain_label": topic["label"]}


# ---------- 生成 ----------

RESULT_SECONDS = 5 * 60
_lock = threading.Lock()
_running: dict[int, dict] = {}                  # user_id → 正在進行的生成
_results: dict[int, tuple[str, float, dict]] = {}  # user_id → 最近一次的 (key, 時間, 結果)


def _start(user_id: int, key: str) -> dict | None:
    """登記開始生成。同一個 key 正在進行或剛完成過，就回傳那次的狀況，不再呼叫 AI。"""
    with _lock:
        if user_id in _running:
            if _running[user_id]["key"] != key:
                raise ApiError(409, "請等待目前請求完成")
            return {"ok": True, "running": True, "message": "已有生成作業進行中"}
        last = _results.get(user_id)
        if last and last[0] == key and time.time() - last[1] < RESULT_SECONDS:
            return last[2]
        _running[user_id] = {"key": key, "started": time.time()}
        return None


@router.post("/generate-json-only")
def generate_case(auth: Auth = Depends(require_user)):
    security.generate_limit.check(str(auth.user_id))
    # 瀏覽器逾時重送時會帶同一個 key，用來分辨「重送」和「再生成一個」
    key = auth.body.get("idempotency_key")
    if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{8,100}", key):
        raise ApiError(400, "請求識別碼格式錯誤")
    known = _start(auth.user_id, key)
    if known:
        return JSONResponse(known, 202 if known.get("running") else 200)

    try:
        level, topic = auth.user["users_level"], topic_for(auth.user_id)
        if not use_generation(auth.user_id):
            raise ApiError(429, f"今天的 {DAILY_LIMIT} 次生成已用完，請明天再繼續。")
        case = case_generator.generate(level, None if topic["code"] == "any" else topic["label"])
        case["meta"] = {
            "user_id": auth.user_id, "users_level": level, "level_times": auth.user["level_times"],
            "pain_topic": {"code": topic["code"], "label": topic["label"]}, "case_id": str(uuid.uuid4()),
        }
        storage.save_case(auth.user_id, case)
        view = public_case(case)
        result = {
            "ok": True, "users_level_used_for_generation": level, "user_id": auth.user_id,
            "level_times": auth.user["level_times"], "data": view, "data_text": json.dumps(view, ensure_ascii=False),
        }
        with _lock:
            _results[auth.user_id] = (key, time.time(), result)
        return result
    finally:
        with _lock:
            _running.pop(auth.user_id, None)


@router.get("/generate-status")
def generate_status(auth: Auth = Depends(require_user)):
    with _lock:
        job = _running.get(auth.user_id)
    return {
        "ok": True, "running": bool(job),
        "startedAt": int(job["started"] * 1000) if job else None,
        "elapsedMs": int((time.time() - job["started"]) * 1000) if job else 0,
    }
