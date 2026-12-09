"""訓練規則（論文 40–42、67–74 頁）。這裡只有規則，不碰資料庫、AI 或瀏覽器。"""

# 每一級的對話時間，以及病人／家屬好不好溝通
LEVELS = {
    1: {"minutes": 12, "patient_difficult": False, "family_difficult": False},
    2: {"minutes": 10, "patient_difficult": True, "family_difficult": False},
    3: {"minutes": 8, "patient_difficult": True, "family_difficult": True},
}
MAX_LEVEL = 3
PASSES_PER_LEVEL = 3

# 醫師考核的六個項目
ASSESSMENT_ITEMS = {
    "location": "部位",
    "severity": "程度",
    "desc": "性質",
    "onset": "時間",
    "factors": "誘發／緩解因素",
    "impact": "生活影響",
}


def level_rules(level: int) -> dict:
    if type(level) is not int or level not in LEVELS:
        raise ValueError("不存在的訓練等級")
    return LEVELS[level]


def duration_ms(level: int) -> int:
    return level_rules(level)["minutes"] * 60_000


def next_progress(level: int, times: int) -> tuple[int, int]:
    """通過一個案例後的 (等級, 關卡)。關卡是 1～3；新帳號存的是 0，也視為第 1 關。"""
    level = level or 1
    times = max(1, times or 1)
    if times >= PASSES_PER_LEVEL:
        return min(MAX_LEVEL, level + 1), 1
    return level, times + 1


def all_correct(items: dict) -> bool:
    """六項都要是 correct 才通過；缺少任何一項或出現其他值都不通過。"""
    return bool(items) and all(items.get(key) == "correct" for key in ASSESSMENT_ITEMS)
