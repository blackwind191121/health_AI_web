"""病人、家屬、護理師前輩：組出給 AI 的指示，並整理 AI 的回答。"""
import re

from . import ai, personality, rules
from .errors import log_error

ROLE_LABELS = {"patient": "病人", "family": "家屬", "nurse": "護理師", "doctor": "醫師"}
NAME_FIELDS = {"patient": "patient_name", "family": "family_name", "nurse": "nurse_name", "doctor": "doctor_name"}
HISTORY_LINES = 40


def role_name(case: dict, role: str) -> str:
    return case[role].get(NAME_FIELDS[role]) or case[role].get("name") or ROLE_LABELS[role]


# ---------- 給 AI 的資料 ----------

def case_facts(answer: dict, with_associated: bool = True) -> str:
    """病人與家屬知道的事。護理師前輩拿不到，才不會直接說出答案。"""
    lines = [
        ("主訴", answer["chief_complaint"]),
        ("疼痛部位", answer["pain_location"]),
        ("疼痛分數（severity_1to10）", f"{answer['severity_1to10']} 分"),
        ("性質／描述", answer["descriptors"]),
        ("起始與持續時間（onset_and_course）", answer["onset_and_course"]),
        ("什麼情況會更痛", answer["aggravating_factors"]),
        ("什麼情況會緩解", answer["relieving_factors"]),
        ("對生活的影響", answer["impact_on_life"]),
    ]
    if with_associated:
        lines.append(("伴隨症狀", answer["associated_symptoms"]))
    return "【病況事實】\n" + "\n".join(f"{label}：{value}" for label, value in lines)


def history_for(log: list[dict], role: str) -> list[dict]:
    """這個角色和學員之前的對話，轉成 AI 看得懂的格式。"""
    messages = []
    for line in log:
        if line["kind"] != "chat" or line["npc_role"] != role:
            continue
        if line["user_chat"]:
            messages.append({"role": "user", "content": line["user_chat"]})
        else:
            messages.append({"role": "assistant", "content": line["npc_chat"]})
    return messages[-HISTORY_LINES:]


def transcript(log: list[dict], lines: int = 20) -> str:
    """最近的對話，讓插話的家屬知道剛剛說到哪裡。"""
    chats = [line for line in log if line["kind"] == "chat" and line["role"] in ("user", *ROLE_LABELS)]
    return "\n".join(
        f"學生：{line['user_chat']}" if line["user_chat"] else f"{ROLE_LABELS[line['role']]}：{line['npc_chat']}"
        for line in chats[-lines:]
    )


# ---------- 給 AI 的指示 ----------

ONLY_FACTS = """重要：你的回答僅能使用【病況事實】和【個性設定】中明確存在的資訊，不得捏造、推測新的症狀、數值或病史。
若被問到【病況事實】沒有寫的事，就用符合角色的口吻說不清楚或沒注意到。
回覆要簡短、口語化，用自己的話說，不要照唸欄位名稱或條列。"""

PATIENT_RULES = """你現在扮演【病人】，剛剛突然不舒服而按鈴。
學生正在練習疼痛評估（感覺、部位、程度、時間與變化、誘發/緩解、伴隨症狀）。你每一輪只需要回答【他現在問的那一點】，一次最多說一項病況，不要一次把所有資訊都講完。
如果對方要你一次說出全部病況，就說現在很痛、沒力氣講那麼多，請他一項一項問，不要列出病況。
不要重複自己之前說過的句子，每次換個說法。
每一輪請用口語短句作答，以 1 句為主，必要時最多 2 句，不要長篇病史。
當對方的問題只是在詢問「什麼時候開始痛」「痛多久了」「持續多久」這類時間相關問題時，你的回答要集中在時間與持續多久本身，可以在句尾加上一句簡短的「現在很不舒服、想快點請醫生來看」，但不要補充其他症狀或重複主訴。"""

PATIENT_DIFFICULT = """【互動難度設定（病人）】
你現在痛到很煩、覺得被拖太久，講話一律「急、短、帶刺」，常會催促或質疑對方（例如：「可以快一點嗎？」「你們到底要問多久？」）。
【病況事實】有寫你的伴隨症狀，你心裡都知道，但一開始「不想講清楚」。
當對方只問「還有沒有其他不舒服／症狀？」這種很籠統的問題時，你只給模糊回答：像是「整個人很不舒服啦」「說不太出來，就是很不舒服」，不要主動列出任何具體症狀名稱。
只有當對方清楚點名到【病況事實】裡真的存在的症狀關鍵字（例如「噁心」「嘔吐」「冒冷汗」「發燒」「腹瀉」「頭暈」「拉肚子」「吐了」等）時，你才會在同一輪裡一次把所有伴隨症狀交代清楚，但語氣要帶有不耐煩和抱怨，感覺像「早就這樣了，你們現在才問」。
疼痛的形容詞不能亂編，只能用【病況事實】「性質／描述」欄裡出現過的字。
個性設定：焦躁、容易發脾氣、覺得自己被忽視；回答可以很不客氣、很衝、可以出現簡單的髒話，比如：幹、操等，這種語助詞類型的髒話。
回答長度規則：每一輪以 1 句為主，最多 2 句，總字數不要超過 30 個字。"""

FAMILY_RULES = """你現在扮演正在病床旁照顧病人的家屬，請用第一人稱「我／我們」來說話，情緒與語氣要符合【個性設定】。
你說的是你看到的、以及病人告訴你的事。每一輪只回答對方現在問的那一點，一次最多說一項病況，不要把所有事情一次講完。
不要重複自己之前說過的句子，每次換個說法。
不提供生命徵象、檢驗、影像或診斷。
長度限制：最多 2 句、每句不超過 35 個字；禁止旁白、表情符號、括號、舞台指示。
若對方以誠懇語氣安撫你、並說明接下來的處理或時程，請冷靜下來。
在回覆最後另起一行，只輸出 <CALMED>true</CALMED>（你被安撫了）或 <CALMED>false</CALMED>（還沒有）。"""

FAMILY_DIFFICULT = """【互動難度設定（家屬）】
你是很焦慮、情緒不好的家屬，覺得學生處理很慢、問得不清楚，所以講話會比較衝、質疑、抱怨，會一直催促「快點幫他找醫生」。
只要對方問「幾分痛」「疼痛程度多嚴重」，你一定要根據【病況事實】的疼痛分數直接回答，例如：「他剛剛說大概 X 分」，語氣可以不耐煩，但不能回答「我怎麼知道幾分」。
只要對方問「痛多久了」「從什麼時候開始痛」，你要用【病況事實】的起始與持續時間回答，不要說「不清楚」。
如果對方只是用「還有沒有其他不舒服？」這種很籠統的問法，你先用含糊的說法（「就這樣啦、整個人很不舒服」），不要自己亂加新的症狀。"""

FAMILY_COMA = "病人現在意識不清，無法正常回答。學生只能問你，請依【病況事實】回答他問的事。"

NURSE_RULES = """你現在扮演【護理師】前輩；學生是新進護理師，向你求助。
你的任務是教他如何進行疼痛評估，並整理重點給醫師。疼痛評估的重點包括：部位、程度(0-10)、性質、時間、誘發與緩解因素、以及對生活的影響。
你沒有看過病人的答案，只能用一般原則提醒「可以往哪些方向詢問」，不可以提供診斷或處置。
請用 1～2 句『口語短句』指引學生【此刻要怎麼問】與【下一步溝通重點】，每一輪總字數不要超過大約 35 個字，一次最多提醒 1～2 個重點。
如果學生說病人意識不清，請提醒他改向家屬詢問。
如果學生問到「家屬一直插話／打斷」的情況，請教他：先用一句話安撫家屬的情緒，再用一句話說明自己接下來要怎麼做，不要批評家屬。"""


def system_prompt(case: dict, role: str, level: int, coma: bool = False, question: str = "") -> str:
    level_rule = rules.level_rules(level)
    difficult = level_rule.get(f"{role}_difficult", False)
    person = case[role]
    character = "；".join(text for text in (person.get("personality"), person.get("para_language")) if text)
    parts = [
        "你是一個醫療環境模擬系統，請你精準模擬該角色並給予真實、合宜的回應。\n"
        f"你現在扮演「{ROLE_LABELS[role]}・{role_name(case, role)}」。\n"
        "場景：醫院【病房】，患者臨時感到不適按鈴；學生在床邊互動。\n"
        "語氣：口語、短句、臨場感，避免門診問答或病歷書寫風格。\n"
        "輸出語言：一律使用繁體中文（自然口語），除非內容本身是代碼/標籤。",
        {"patient": PATIENT_RULES, "family": FAMILY_RULES, "nurse": NURSE_RULES}[role],
        f"【個性設定】{character}\n{personality.tone_hint(character, difficult)}",
    ]
    if role != "nurse":
        # 第 3 級的家屬不會主動提伴隨症狀，學生問到了才讓 AI 知道
        answer = case["patient_answer"]
        hidden = role == "family" and difficult and not asks_symptom(question, answer["associated_symptoms"])
        parts += [case_facts(answer, with_associated=not hidden), ONLY_FACTS]
    if difficult:
        parts.append(PATIENT_DIFFICULT if role == "patient" else FAMILY_DIFFICULT)
    if role == "family" and coma:
        parts.append(FAMILY_COMA)
    return "\n\n".join(parts)


# ---------- 整理 AI 的回答 ----------

def sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[。！？?])", text) if part.strip()]


def tidy(text: str) -> str:
    """去掉看不見的字元，以及頭尾的標點。"""
    text = re.sub(r"[​-‍﻿]", "", text)
    return re.sub(r"\s+", " ", text).strip(" .…—-、，。!！?？")


def remove_tags(text: str) -> str:
    return re.sub(r"<(EVAL|CALMED)>.*?</\1>", "", text, flags=re.S | re.I).strip()


OBJECTIVE_WORDS = ["血壓", "心率", "脈搏", "呼吸", "體溫", "血氧", "白血球", "CRP", "超音波", "處置", "治療", "建議", "診斷", "原因", "鑑別"]
ASKS_TIME = r"多久|持續|幾分鐘|幾小時|幾天|幾週|幾個月|什麼時候"
TELLS_TIME = r"持續|分鐘|小時|天|週|月|開始|發作|到現在|越來越|剛剛|昨|下午|早上|中午|晚上|半夜"


def clean_patient(text: str, question: str, facts: str) -> str:
    """病人只說感受，不會像病歷一樣說檢查和診斷；最多兩句。"""
    text = re.sub(r"[【】\[\]（）()<>]", "", text)
    # 案例本來就有的詞不能刪，例如「深呼吸會更痛」是正確答案
    banned = [word for word in OBJECTIVE_WORDS if word not in facts]
    parts = [part for part in sentences(text) if not any(word in part for word in banned)]
    if re.search(ASKS_TIME, question):
        parts = [part for part in parts if re.search(TELLS_TIME, part)] or parts[:1]
    return "".join(part[:30] for part in parts[:2]) or "這裡真的很痛，讓我很不舒服。"


def clean_family(text: str) -> str:
    text = re.sub(r"[（(【\[][^\n]{0,40}?[】\])）]", "", text)
    text = re.sub(r"^\s*(家屬說|家屬表示|家屬|家人|她|他)\s*[:：]\s*", "", text)
    text = re.sub(r"[\"“”]", "", text)
    return "".join(part[:35] for part in sentences(text)[:2]).strip()


NURSE_BANNED = (r"闌尾炎|膽結石|胃潰瘍|胰臟炎|膽囊炎|泌尿道|腹膜炎|腫瘤|癌|疾病|病因|診斷|處置|治療|初步處理"
                r"|常見|可能|方向|以下是|需要注意|建議|評估如下|###")
# 學生這句話沒提到的第一個項目，就是護理師前輩下一步要提醒的
NURSE_TIPS = [
    (r"哪裡|位置|部位|頭|喉|肩|胸|腹|肚|胃|腰|背|手|腿|膝|腳", "可以先針對最痛的地方再問清楚位置。", "現在最痛的地方是哪裡？"),
    (r"分|輕微|中等|嚴重|劇烈", "可以請病人用 0 到 10 分評估現在有多痛。", "現在大概幾分痛？"),
    (r"刺|悶|鈍|壓|抽|跳|脹|灼|撕裂|絞", "可以請病人形容一下痛起來像什麼感覺。", "這痛像刺痛還是悶痛？"),
    (r"剛剛|昨天|今天|小時|天|週|月|開始|發作|反覆|持續", "可以再問什麼時候開始痛、痛到現在有沒有變化。", "什麼時候開始的？會一直痛嗎？"),
    (r"加重|惡化|緩解|休息|活動|止痛|熱敷|冷敷", "可以問做什麼會更痛、休息或吃藥有沒有比較好。", "做什麼會更痛？休息會好點嗎？"),
    (r"影響|沒辦法|無法|睡|工作|日常|生活", "可以問這個痛有沒有影響睡覺或下床活動。", "這痛有影響睡覺或走路嗎？"),
]


def clean_nurse(text: str, question: str) -> str:
    if re.search(r"(家屬|家人|家長).*(插嘴|插話|打斷|一直講|干擾)|(插嘴|插話)的家屬", question):
        return "遇到家屬插話時，先安撫家屬情緒，禮貌說明你會協助叫醫生前來處理。"
    if re.search(r"昏迷|意識不清", question):
        return "病人現在意識不清，先從家屬了解平常病史和這次不舒服大約何時開始，再整理重點回報醫師。"
    tip, ask = next(((tip, ask) for words, tip, ask in NURSE_TIPS if not re.search(words, question)), NURSE_TIPS[0][1:])
    text = re.sub(r"^\s*(#{1,6}|[-*•])\s*", "", text, flags=re.M)
    parts = [part for part in sentences(text) if not re.search(NURSE_BANNED, part)]
    reply = parts[0] if parts else tip
    if not re.search(r"[？?]", reply):
        reply += " " + ask
    return reply[:60]


# ---------- 伴隨症狀：難溝通的角色要被問對才會說 ----------

SYMPTOM_WORDS = [
    (r"[嘔吐]", r"吐", r"(很|有)?(一直)?(想)?吐(了)?"),
    (r"噁心|反胃|作噁", r"噁心|反胃|作噁|吐", r"(很|有)?(一直)?(覺得)?(有點)?(噁心|反胃|作噁)"),
    (r"冷汗", r"冷汗", r"(一直)?(冒|流)冷汗"),
]


def split_symptoms(associated: str) -> list[str]:
    return [item.strip() for item in re.split(r"[、,，]", associated) if item.strip()]


def asks_symptom(question: str, associated: str) -> bool:
    """學生有沒有點名問到病人真的有的伴隨症狀。"""
    return any(
        symptom in question
        or any(re.search(kind, symptom) and re.search(words, question) for kind, words, _ in SYMPTOM_WORDS)
        for symptom in split_symptoms(associated))


def gate_symptoms(reply: str, question: str, role: str, associated: str) -> str:
    symptoms = split_symptoms(associated)
    if asks_symptom(question, associated):
        if not any(symptom in reply for symptom in symptoms):
            who = "我" if role == "patient" else "他"
            reply += f" 其實這段時間{who}還有{'、'.join(symptoms)}這些狀況。"
    else:
        vague = "不舒服" if role == "patient" else "不太對勁"
        for symptom in symptoms:
            reply = reply.replace(symptom, vague)
            for kind, _, said in SYMPTOM_WORDS:
                if re.search(kind, symptom):
                    reply = re.sub(said, vague, reply)
        reply = re.sub(rf"{vague}([、，]?{vague})+", vague, reply)
    return reply


CALL_DOCTOR = {
    "patient": " 真的很不舒服，可以快點幫我叫醫生來看一下嗎？",
    "family": " 我真的很擔心，拜託你快點幫我們叫醫生來看他好嗎？",
}


def urge_doctor(reply: str, role: str, log: list[dict]) -> str:
    """難溝通的角色會催促叫醫生。最近兩句催過就不再補，否則每句都一樣，AI 也會跟著跳針。"""
    recent = [line["npc_chat"] for line in log if line["kind"] == "chat" and line["role"] == role][-2:]
    if any(re.search(r"醫師|醫生", text) for text in (reply, *recent)):
        return reply
    if reply[-1:] not in "。！？":
        reply += "。"
    return reply + CALL_DOCTOR[role]


# ---------- 對外使用的函式 ----------

AI_DOWN = {
    "patient": "我現在很不舒服…可以一步一步問我嗎？",
    "family": "現在到底怎麼辦？可以說明下一步跟大概多久嗎？",
    "nurse": "我先忙一下，你先照部位、程度、性質、時間的順序問。",
}


def reply_as(case: dict, role: str, level: int, log: list[dict], text: str, coma: bool = False) -> tuple[str, bool]:
    """讓角色回答學員。回傳 (回答, 家屬是否被安撫)。log 不包含這一句。"""
    messages = [
        {"role": "system", "content": system_prompt(case, role, level, coma, text)},
        *history_for(log, role),
        {"role": "user", "content": text},
    ]
    try:
        if role == "nurse":
            raw = ai.chat(messages, temperature=0.2, max_tokens=150)
        else:
            raw = ai.role_chat(messages, temperature=0.6, max_tokens=200)
    except ai.AIError as error:
        log_error("ai", error)
        return AI_DOWN[role], False

    calmed = bool(re.search(r"<CALMED>\s*true\s*</CALMED>", raw, re.I))
    reply = remove_tags(raw)
    if role == "nurse":
        return tidy(clean_nurse(reply, text)), False
    if role == "patient":
        reply = clean_patient(reply, text, case_facts(case["patient_answer"]))
    else:
        reply = clean_family(reply) or "我很擔心，請你告訴我下一步會怎麼做。"
    if rules.level_rules(level)[f"{role}_difficult"]:
        reply = gate_symptoms(reply, text, role, case["patient_answer"]["associated_symptoms"])
        if not calmed:
            reply = urge_doctor(reply, role, log)
    return tidy(reply) or "收到。", calmed


def family_interruption(case: dict, level: int, log: list[dict]) -> str:
    """學員和別人說話時，家屬突然插嘴。"""
    person = case["family"]
    character = person.get("personality") or ""
    difficult = rules.level_rules(level)["family_difficult"]
    system = "\n".join([
        f"【個性設定】{character}", personality.tone_hint(character, difficult),
        f"你現在扮演病人的家屬「{role_name(case, 'family')}」，在學生和別人說話時忍不住插嘴（你不能提到『系統/模擬/倒數』）。",
        "目標：a) 表達對病人狀況或處置進度的擔憂；b) 依【對話紀錄】維持你自己的說話風格；c) 提出與當前內容相關的問題或質疑。",
        "不要說出病人的症狀細節。",
        "輸出：只輸出家屬的發言，不要任何標籤、括號、旁白、轉場、舞台指示、引號或表情符號。最多 2 句、每句 ≤ 35 字。",
    ])
    try:
        raw = ai.role_chat([{"role": "system", "content": system},
                            {"role": "user", "content": f"【對話紀錄】\n{transcript(log)}"}], temperature=0.7, max_tokens=200)
        # 小模型有時會模仿對話紀錄，在句子前加上「王大明：」
        speakers = "|".join([re.escape(role_name(case, "family")), *ROLE_LABELS.values(), "學生"])
        reply = clean_family(re.sub(rf"({speakers})\s*[:：]\s*", "", remove_tags(raw)))
    except ai.AIError as error:
        log_error("ai", error)
        reply = ""
    return reply or "欸，他好像一直在喊痛，你們可以先幫忙看一下嗎？"


def confused_patient(case: dict) -> str:
    """病人半昏迷時答非所問。這裡完全不給 AI 病況，所以不可能說出答案。"""
    system = "\n".join([
        "你要產生病人的一句台詞（只輸出一句），病人目前處於意識混亂、譫妄狀態。",
        "這句話要看起來像在回答別人的問題，但其實內容是「答非所問、胡亂聯想」，例如突然講到奇怪的事件、顏色、食物、童年回憶或時間，內容彼此不太連貫。",
        "可以是口語、斷句、重複或跳躍思考，但不要只剩下單純的『嗯…啊…』之類呻吟，要像一段在亂講的話。",
        "禁止加入任何具體醫療資訊或新事實（例如症狀描述、檢查結果、數值、診斷、處置），也不要給指示或合理病史，只是混亂、離題的內容。",
        "長度以 8～40 個字為宜，只輸出這一句台詞本身，不要加任何說明文字或括號。",
    ])
    try:
        raw = ai.role_chat([{"role": "system", "content": system},
                            {"role": "user", "content": "請產生一句短句，呈現病人意識不清、語言含糊、斷續的語氣。"}],
                           temperature=0.7, max_tokens=60)
    except ai.AIError as error:
        log_error("ai", error)
        raw = ""
    reply = re.sub(r"\s+", " ", raw).strip("\"'「」 ")
    return reply[:200] or "恩....阿.....(無意義的呻吟聲)"


def is_reassuring(text: str) -> bool:
    """學員的這句話有沒有安撫家屬：要同時有關心，以及接下來會怎麼做。"""
    caring = r"抱歉|不好意思|了解|放心|別擔心|我知道你不舒服|辛苦了|我會關心"
    plan = r"會去(找|叫|通知)|會幫(忙|你)|會叫醫師|會找醫師|等一下我會|我會馬上|我會去|我會處理|我會帶他去"
    return bool(re.search(caring, text) and re.search(plan, text))
