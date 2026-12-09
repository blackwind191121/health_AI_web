"""生成案例：請 AI 寫出 JSON → 檢查並補齊 → 算出生命徵象。"""
import json
import random
import re
from pathlib import Path
from string import Template

from . import ai, personality, rules

PROMPT = Template((Path(__file__).parent / "prompts" / "case_generation.txt").read_text(encoding="utf-8"))
ROLE_NAMES = {"patient": "patient_name", "family": "family_name", "doctor": "doctor_name", "nurse": "nurse_name"}
ANSWER_FIELDS = [
    "chief_complaint", "pain_location", "onset_and_course", "severity_1to10", "descriptors",
    "associated_symptoms", "aggravating_factors", "relieving_factors", "impact_on_life",
    "patient_request", "family_request", "current_status",
    "patient_expectation", "family_expectation", "presumed_cause",
]

# AI 有時會用別的欄位名稱；左邊是程式使用的名稱，右邊是可接受的別名
ALIASES = {
    "case": {
        "patient_answer": ["patientAnswer", "patient_answers", "answers", "patient-answers"],
    },
    "patient": {
        "patient_name": ["name", "patientName", "full_name", "display_name"],
        "medical_record_number": ["mrn", "medicalRecordNumber", "record_number", "medical_record_no"],
        "Hospital_department": ["hospital_department", "department", "dept"],
        "para_language": ["paralanguage", "paraLanguage", "nonverbal_cues", "nonverbal", "body_language"],
        "assistive_devices": ["assistive_device", "assistiveDevices", "assistive", "mobility_aids"],
        "family_medical_history": ["family_history", "familyMedicalHistory"],
        "past_medical_history": ["past_history", "pmh", "pastMedicalHistory", "medical_history"],
        "Reason_for_admission": ["reason_for_admission", "admission_reason", "admit_reason"],
        "illnesses_name": ["illness_name", "disease_name", "diagnosis_name"],
        "patient_image_path": ["patientImage", "patient_image", "patient_photo", "patient_img_path"],
        "coma_image": ["comaImage", "coma_image_path", "coma", "coma_photo", "comaPhoto", "coma_img", "comaImg"],
        "image_path": ["image", "avatar", "photo", "img_path"],
    },
    "family": {
        "family_name": ["name", "familyName", "full_name", "display_name"],
        "identities": ["relation", "relationship", "kinship", "relationship_to_patient", "與病人關係"],
        "height_cm": ["height", "stature", "heightCM", "身高"],
        "weight_kg": ["weight", "body_weight", "weightKG", "體重"],
        "marital_status": ["maritalStatus", "marriage", "婚姻", "婚姻狀態"],
        "main_language": ["language", "primary_language", "first_language", "主要語言", "母語"],
        "religion": ["faith", "belief", "宗教", "信仰"],
        "occupation": ["job", "work", "profession", "職業", "工作"],
        "education": ["edu", "education_level", "學歷"],
        "living_status": ["living_situation", "residence_status", "居住狀況", "同住狀況", "同住關係"],
        "economic_status": ["economic", "financial_status", "income_level", "經濟狀況", "經濟程度"],
        "decision_making_role": ["Decision_Making_Role", "decisionMaker", "decision_maker_role", "decision_role"],
        "health_condition": ["Health_Condition", "healthStatus", "condition", "健康狀況"],
        "image_path": ["image", "avatar", "photo", "img_path", "family_image_path"],
    },
    "doctor": {
        "doctor_name": ["name", "doctorName", "physician_name", "physicianName", "full_name", "display_name"],
        "position": ["title", "role"],
        "expertise": ["specialty", "specialisation", "specialization", "speciality"],
        "image_path": ["image", "avatar", "photo", "img_path", "doctor_image_path"],
    },
    "nurse": {
        "nurse_name": ["name", "nurseName", "full_name", "display_name"],
        "position": ["title", "role"],
        "expertise": ["specialty", "specialisation", "specialization"],
        "image_path": ["image", "avatar", "photo", "img_path", "nurse_image_path"],
    },
    "patient_answer": {
        "chief_complaint": ["chiefComplaint", "chief-complaint", "主訴"],
        "pain_location": ["location", "painLocation", "疼痛部位", "部位", "痛在哪裡", "哪裡痛"],
        "onset_and_course": ["onsetCourse", "onset", "course", "起始與變化"],
        "severity_1to10": ["severity", "pain_score", "severityScore", "pain_severity_0_10"],
        "descriptors": ["quality", "character", "pain_description", "描述"],
        "associated_symptoms": ["associated", "concomitant_symptoms", "伴隨症狀"],
        "aggravating_factors": ["aggravating", "worse_with", "誘發因子"],
        "relieving_factors": ["relieving", "better_with", "緩解因子"],
        "impact_on_life": ["impact", "functional_impact", "對生活影響"],
        "patient_request": ["patientRequest", "病人訴求"],
        "family_request": ["familyRequest", "家屬訴求"],
        "current_status": ["currentStatus", "status_now", "目前狀況", "now_status", "現況"],
        "patient_expectation": ["patientExpectation", "patient_goal", "病人期望", "patient_goals"],
        "family_expectation": ["familyExpectation", "family_goal", "家屬期望", "family_goals"],
        "presumed_cause": ["possible_cause", "suspected_cause", "reason", "推測原因", "可能原因"],
    },
}


class BadCase(Exception):
    """AI 寫出來的案例不能用。"""


# ---------- 讀懂 AI 的回答 ----------

def extract_json(text: str) -> dict:
    """AI 可能在 JSON 前後加說明或 ```，所以從每個「{」開始嘗試解析。"""
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text or ""):
        try:
            data, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(data, dict) and data:
            return data
        break
    raise BadCase("AI 回傳不是合法 JSON")


def is_blank(value) -> bool:
    return value is None or str(value).strip() == ""


def apply_aliases(target: dict, aliases: dict) -> None:
    for name, others in aliases.items():
        if is_blank(target.get(name)):
            target[name] = next((target[other] for other in others if not is_blank(target.get(other))), "")


def to_int(value) -> int | None:
    match = re.match(r"\s*(\d+)", str(value))
    return int(match.group(1)) if match else None


# ---------- 補齊角色資料 ----------

BACKUP_NAMES = {
    "male": ["陳宏宇", "林建明", "張志豪", "吳承恩", "李冠霖", "周柏安", "黃俊傑", "趙家豪"],
    "female": ["陳怡君", "林雅筑", "張凱琳", "吳品萱", "李婉婷", "周芷晴", "黃子瑜", "趙玟蓉"],
}
TITLES = r"(醫師|醫生|護理師|護士|先生|小姐|太太)$"


def clean_name(name, gender: str) -> str:
    """去掉職稱；如果不是 2～6 個字的中文姓名，就換成備用姓名。"""
    name = re.sub(TITLES, "", str(name or "").strip()).strip()
    return name if re.fullmatch(r"[一-龥·]{2,6}", name) else random.choice(BACKUP_NAMES[gender])


def image_path(role: str, gender: str, age: int | None) -> str:
    """依性別、角色、年齡選圖片，例如 female_patient40-50.png。"""
    youngest, oldest = {"patient": (10, 80), "family": (10, 60)}.get(role, (20, 50))
    start = min(oldest, max(youngest, (age or 30) // 10 * 10))
    return f"/health_AI_web/NPC_image/{gender}_{role}{start}-{start + 10}.png"


def complete_roles(case: dict, defaults: dict) -> None:
    for role, name_field in ROLE_NAMES.items():
        person = case[role]
        person["gender"] = "female" if re.match(r"f|女", str(person.get("gender") or ""), re.I) else "male"
        person[name_field] = person["name"] = clean_name(person.get(name_field), person["gender"])
        for field in ("age", "height_cm", "weight_kg"):
            if field in person:
                person[field] = to_int(person[field])
        text = str(person.get("personality") or "").strip()
        if len(text) < 60:
            text = f"{text} {defaults[role]}".strip()
        person["personality"] = text
        person["image_path"] = image_path(role, person["gender"], person.get("age"))


# ---------- 檢查標準答案 ----------

SUDDEN = r"突然|突發|急|一下子|忽然|剛剛|立刻|馬上|瞬間"
VAGUE_LOCATIONS = {
    "腹": ["右上腹", "右下腹", "左上腹", "左下腹", "上腹", "下腹", "臍周"],
    "頭": ["前額", "後枕", "顳側", "枕下", "單側偏頭", "眼眶周圍"],
    "胸": ["胸骨後", "左前胸", "右前胸", "左側胸", "右側胸", "肩胛間"],
}


def complete_answer(answer: dict) -> None:
    """標準答案缺任何一欄都不能考核；情境必須是突然發生的不適。"""
    for field in ANSWER_FIELDS:
        value = answer.get(field)
        if isinstance(value, list):
            value = "、".join(str(item) for item in value)
        if is_blank(value):
            raise BadCase(f"缺少 {field}")
        answer[field] = str(value).strip()

    score = re.search(r"\d+", answer["severity_1to10"])
    if not score:
        raise BadCase("疼痛分數不是數字")
    answer["severity_1to10"] = min(10, int(score.group()))

    if not re.search(SUDDEN, answer["onset_and_course"] + answer["current_status"]):
        started = re.sub(r"^出現", "", answer["onset_and_course"])
        answer["onset_and_course"] = f"剛剛突然{started}，情況轉為急性，需要立即協助。"
        feeling = re.sub(r"[。；，,]+$", "", answer["descriptors"])
        answer["current_status"] = f"目前感到{feeling}，症狀於剛剛突然加劇，情況偏急。"

    # 只寫「腹部」太籠統，考核時無法判斷對錯，換成明確位置
    for part, places in VAGUE_LOCATIONS.items():
        if answer["pain_location"] in (part, part + "部"):
            answer["pain_location"] = random.choice(places)


# ---------- 生命徵象：依疼痛部位與程度產生合理數值 ----------

def has_any(text: str, words: str) -> bool:
    return any(word in text for word in words.split())


def body_area(answer: dict) -> str:
    place = answer["pain_location"]
    symptoms = " ".join(answer[k] for k in ("descriptors", "associated_symptoms", "chief_complaint", "current_status"))
    if has_any(place, "胸 肋 肺") or has_any(symptoms, "咳 痰 喘 呼吸困難 胸悶 吸氣痛"):
        return "upper_airway" if has_any(symptoms, "聲音沙啞 吸氣困難 喉嚨緊 喘鳴") else "chest"
    if has_any(place, "腹 肚 胃"):
        return "abdomen"
    if has_any(place, "頭 額 顳 後腦"):
        return "head"
    return "throat" if has_any(place, "牙 喉") else "other"


def make_vitals(answer: dict) -> dict:
    def number(low, high):
        return random.randint(low, max(low, high))

    def temperature(low, high):
        return round(random.uniform(low, high), 1)

    pain = answer["severity_1to10"]
    area = body_area(answer)
    text = " ".join(str(answer[k]) for k in ("descriptors", "associated_symptoms", "current_status", "aggravating_factors"))
    fever = has_any(text, "發燒 發熱 寒顫")

    systolic, diastolic = number(110, 138), number(65, 88)
    heart_rate = number(68, 96) + pain * 2
    breathing, temp, oxygen = number(14, 18), temperature(36.5, 37.4), number(96, 99)

    if area in ("chest", "upper_airway"):
        breathing = number(20, 30 - max(0, 6 - pain))
        phlegm = has_any(text, "咳 痰")
        if area == "upper_airway":
            oxygen = number(88, 95)
        elif fever and phlegm:
            oxygen, temp = number(90, 95), temperature(37.8, 39.2)
        elif has_any(text, "喘 胸悶 哮鳴"):
            oxygen = number(91, 96)
        elif phlegm:
            oxygen = number(92, 97)
        else:
            oxygen = number(92, 96) if pain >= 6 else number(95, 98)
        if oxygen < 92:  # 血氧太低會給氧，數值微幅改善
            oxygen = min(96, oxygen + number(1, 3))
    elif area == "abdomen":
        breathing = number(16, 22)
        if fever or has_any(text, "拉肚子 腹瀉"):
            temp = temperature(37.5, 38.6)
            heart_rate += number(6, 12)
    elif area == "head":
        systolic, diastolic = number(118, 148), number(70, 95)
        heart_rate, breathing, temp = number(70, 105), number(14, 20), temperature(36.5, 37.5)
    else:
        heart_rate = number(70, 102) + pain
        breathing = number(14, 22 if pain >= 7 else 20)
        temp = temperature(36.5, 37.6)
        if area == "throat" and has_any(text, "喉嚨痛 咽痛 扁桃腺"):
            temp = temperature(37.4, 38.5)

    return {
        "sbp_mmHg": systolic, "dbp_mmHg": diastolic, "heart_rate_bpm": heart_rate,
        "respiratory_rate": breathing, "temperature_c": temp, "spo2_pct": oxygen,
    }


# ---------- 主流程 ----------

def random_age() -> int:
    """老年病人比較多：30 歲以下與 31–50 歲各 20%，51–70 歲與 71 歲以上各 30%。"""
    low, high = random.choices([(16, 30), (31, 50), (51, 70), (71, 90)], weights=[20, 20, 30, 30])[0]
    return random.randint(low, high)


def generate(level: int, topic: str | None = None) -> dict:
    """生成一個案例。topic 是疼痛主題（例如「頭痛」），None 代表不限。"""
    level_rule = rules.level_rules(level)
    difficult = [role for role in ("patient", "family") if level_rule[f"{role}_difficult"]]
    age, gender = random_age(), random.choice(["male", "female"])
    number = f"PT{gender[0].upper()}{random.randrange(10000):04d}"
    ids = {"patient": number + "PT", "family": number + "FM", "doctor": number + "DR", "nurse": number + "NU"}
    defaults = {
        "patient": personality.patient(age, "patient" in difficult),
        "family": personality.family("family" in difficult),
        "nurse": personality.nurse(),
        "doctor": personality.DOCTOR,
    }
    system = PROMPT.substitute(
        level=level, age=age, gender=gender,
        good_roles="、".join(role for role in ROLE_NAMES if role not in difficult),
        difficult_roles="、".join(difficult) or "（無）",
        **{f"{role}_id": value for role, value in ids.items()},
        **{f"{role}_personality": defaults[role] for role in ("patient", "family", "nurse")},
        **{f"{role}_gender": random.choice(["male", "female"]) for role in ("family", "doctor", "nurse")},
    )
    request = "請幫我生成完整 NPC 教案"
    if topic:
        request += (f"\n\n【主題約束（僅限定大範圍）】\n- 本案例**僅限定主要不適的大類**為：「{topic}」。"
                    "\n- **嚴禁**固定或暗示唯一病因／器官；在該大範圍內，細節請隨機且合理。")
    reply = ai.chat_with_retry(
        [{"role": "system", "content": system}, {"role": "user", "content": request}],
        temperature=0.7, max_tokens=2000, timeout=45,
    )

    case = extract_json(reply)
    apply_aliases(case, ALIASES["case"])
    for part in (*ROLE_NAMES, "patient_answer"):
        if not isinstance(case.get(part), dict):
            case[part] = {}
        apply_aliases(case[part], ALIASES[part])

    complete_roles(case, defaults)
    for role in difficult:
        case[role]["personality"] = personality.make_difficult(role, case[role]["personality"])
    complete_answer(case["patient_answer"])

    patient = case["patient"]
    patient["ID"] = patient.get("ID") or ids["patient"]
    for role, field in (("family", "Family_ID"), ("doctor", "Doctor_ID"), ("nurse", "Nurse_ID")):
        patient[field] = patient.get(field) or ids[role]
        case[role][field] = case[role].get(field) or ids[role]
    case["objective"] = {"vitals": make_vitals(case["patient_answer"])}
    return case
