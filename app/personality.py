"""角色個性。好不好溝通由訓練等級決定（見 rules.py），這裡只負責寫出對應的描述。"""
import random

FILLERS = "欸、吼、喂、啊、齁、唉、哼"

PATIENT_DIFFICULT = [
    "容易否認病情、對醫療人員存有不信任，情緒易怒且反覆質疑處置必要性，傾向要求立即止痛或威脅自行離院；對陌生步驟會拒測或拖延，常以反問與打斷方式主導談話。",
    "偏向控制與防衛，一旦感覺資訊不完整就以高分貝與嘲諷回應，強調自身經驗或民間療法比醫囑可靠；容易把不適歸咎於照護流程，若要求未被即刻滿足會表示投訴。",
]
FAMILY_DIFFICULT = [
    "在高壓下強勢介入照護，頻繁錄音與逐字要求，動輒質疑專業並以投訴相逼；常同時向多人索取不同答案，製造衝突來施壓，要求『立刻』看到處置與結果。",
    "傾向打斷與搶答，堅持自己的判斷優先，否定未即時回覆的人員；會以『我有醫師朋友』或民俗療法要求變更計畫，並要求指定人員隨叫隨到。",
]

EASY_STYLE = (
    "【回覆風格】先用8–15字直接給結論/需求（TL;DR），再補1句最短理由；避免語助詞、避免抱怨；語速平穩。 "
    "【資訊密度】每輪至少1個可執行重點；允許逗號/頓號條列；禁止繞圈子。 "
    "【情緒】不急躁、不煩躁、不嘲諷；使用中性/支持語氣。"
)
DIFFICULT_STYLE = (
    "【回覆風格】先抱怨/插話或反問，答案『夾在』句中，不主動直給；每輪最多露出1個關鍵資訊。 "
    "【說話節奏】語速快、容易打斷；先情緒後內容；多用片段句。 "
    "【語助詞】可多用語助詞與碎念，但避免粗話。 "
    "【防正面回答】若被要求『講重點』才勉強說1個關鍵；避免一次講完。"
)

# 把抽象的「難溝通」寫成具體行為，AI 才演得出來
DIFFICULT_BEHAVIOR = {
    "patient": "說話粗魯、帶攻擊或挑釁口氣。資訊不完整時以命令句/質疑句施壓（如：『講重點。』）。不等對方講完就插話或轉話題。",
    "family": "質問/施壓開場；要求立即叫醫師到場與責任釐清。頻繁質疑流程與專業，以二選一掌控節奏。會打斷、錄音備查、催促。",
}
DIFFICULT_HABITS = (
    "【離題傾向】會自言自語、碎念、抱怨或插嘴轉話題；句子裡混入多餘描述，延遲切入重點。"
    "【語氣特徵】語氣急躁、直接、愛嘲諷；用抱怨與碎念包裝實際重點；避免露骨與歧視。"
)


def _speech_tics(role: str, difficult: bool) -> str:
    text = f"【口頭禪】常用語助詞：{FILLERS}；避免粗話與歧視語。"
    if difficult and role == "patient":
        text += "；常用短句打斷或催促，例如：『先處理再說』『講重點』『快點』。"
    elif difficult:
        text += "；常以質問或施壓開場，例如：『你們到底行不行？』『我有錄音喔』。"
    return text


def _with_style(role: str, base: str, difficult: bool) -> str:
    return " ".join([base, _speech_tics(role, difficult), DIFFICULT_STYLE if difficult else EASY_STYLE])


def patient(age: int, difficult: bool) -> str:
    if age <= 30:
        easy = "表達直接、情緒起伏較大，遇痛容易焦躁；若明確說明步驟與時間能逐步配合。"
        hard = "對等待極度焦躁，常以短促句子打斷並要求『先處理再說』。"
    elif age <= 50:
        easy = "重視參與決策，問題多但願意聆聽；條列利弊與時程就能合作。"
        hard = "強勢要求說明風險但不給時間聆聽，常以二選一迫使決策。"
    elif age <= 70:
        easy = "注重掌控感，初期保留，說清理由與可行步驟後能配合治療。"
        hard = "對自主權執著，一旦被糾正就翻舊帳，語氣冷刺。"
    else:
        easy = "對環境變化敏感，需要穩定語氣與重點重複確認以建立安全感。"
        hard = "安全感低但好面子，容易把擔憂轉為指責與否認。"
    return _with_style("patient", random.choice(PATIENT_DIFFICULT) + hard if difficult else easy, difficult)


def family(difficult: bool) -> str:
    easy = "願意配合並積極協助，偏好白話重點；固定回報時點與任務清單可提升合作。"
    return _with_style("family", random.choice(FAMILY_DIFFICULT) if difficult else easy, difficult)


def nurse() -> str:
    return _with_style("nurse", "教學以示範加提問，強調安全與疼痛評估；給予具體步驟與回饋機制。", False)


DOCTOR = "偏好 SBAR 或條列式回報，先講關鍵異常與處置需求；界線清楚。"


def make_difficult(role: str, text: str) -> str:
    """在 AI 寫的個性後面，補上難溝通角色的具體行為。"""
    return f"{text}\n【可觀測行為】{DIFFICULT_BEHAVIOR[role]}\n{DIFFICULT_HABITS}"


# 依個性裡的關鍵字，提示 AI 用什麼口氣說話
TONE_HINTS = [
    ("強勢 主導 固執 主見 掌控 要求 苛 挑戰 反駁", "口氣偏強勢，會催促或打斷，要求明確答案；被尊重且說明清楚才會緩和"),
    ("難搞 挑剔 龜毛 苛求 要求多", "容易質疑與要求理由，對含糊回應會不滿"),
    ("不耐 易怒 急躁 煩 火氣", "語速偏快、句子短促，可能表達不耐等待"),
    ("焦慮 緊張 擔心 害怕 恐慌", "焦慮口吻，需要明確下一步與保證，夾雜停頓或嘆氣"),
    ("內向 害羞 沉默 寡言 少話 怕生", "回答簡短、較保守，需要引導才補充細節"),
    ("樂觀 友善 配合 隨和 健談 幽默", "語氣友善，會直接配合與表達感謝，偶爾自嘲緩和氣氛"),
    ("悲觀 沮喪 無助 低落 憂鬱", "語氣低沉緩慢，偶表達無力感"),
    ("多話 囉嗦 碎念 健談", "容易離題，加入生活瑣事；提醒後可回到重點"),
    ("多疑 不信任 防備 猜忌 質疑", "先問為什麼與風險，聽見理由才願意配合"),
    ("依賴 需要家人 倚賴 要家屬 要家人", "傾向把決定交給家屬，會要求你說明給家屬聽"),
    ("怕痛 很痛 疼痛 不舒服", "夾雜疼痛語氣或呻吟，回答斷續，強調不適"),
]


def tone_hint(text: str, difficult: bool) -> str:
    if not difficult:
        # 個性描述常寫「不急躁」「不煩躁」，直接找關鍵字會誤判成急躁
        return "【口氣指引】語氣自然友善、願意配合；可以表達不舒服或擔心，但不責罵、不嘲諷。"
    hints = [hint for words, hint in TONE_HINTS if any(word in text for word in words.split())]
    return "【口氣指引】" + "；".join(hints or ["維持一般成年對象自然口語，不使用專業術語"]) + "。"
