"""用小模型（PyTorch）判斷兩句話的意思是否相符，例如「睡不著」和「無法睡覺」。

這種模型叫「語意推論」：看完第一句，判斷第二句是不是也成立。
只比「像不像」的模型會把左下腹和右下腹當成幾乎一樣，所以不適合用在這裡。
"""
import re

from . import config, offline  # noqa: F401  offline 要在 transformers 之前

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

_model = _tokenizer = None


def load() -> None:
    global _model, _tokenizer
    if _model is not None:
        return
    folder = config.semantic_model_dir()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    _tokenizer = AutoTokenizer.from_pretrained(folder, local_files_only=True)
    _model = AutoModelForSequenceClassification.from_pretrained(folder, local_files_only=True, dtype=torch.float32)
    _model.to(device).eval()
    scores([("暖機", "暖機")])  # 第一次計算特別慢，先做一次，學員就不用等


def scores(pairs: list[tuple[str, str]]) -> list[float]:
    """每一組是 (學員說法, 標準答案)，回傳 0～1 的分數：聽完學員說法，標準答案也成立的機率。"""
    load()
    inputs = _tokenizer([said for said, _ in pairs], [answer for _, answer in pairs],
                        padding=True, truncation=True, max_length=256, return_tensors="pt").to(_model.device)
    with torch.inference_mode():
        # 模型對每一組給三個分數：成立、無關、矛盾；softmax 把它們變成加起來等於 1 的機率
        chances = _model(**inputs).logits.softmax(dim=-1)
    return chances[:, _model.config.label2id["entailment"]].tolist()


def phrases(report: str) -> list[str]:
    """把回報切成短句，因為每個答案通常只對應其中一小段。"""
    return [part.strip() for part in re.split(r"[，,。；;、！!？?\s]+", report) if part.strip()][:40]


def best_matches(report: str, answers: list[str]) -> list[tuple[str, float]]:
    """替每個標準答案找出學員回報中最相符的短句，回傳 [(短句, 分數), ...]。"""
    said = phrases(report)
    if not said:
        return [("", 0.0)] * len(answers)
    flat = scores([(phrase, answer) for answer in answers for phrase in said])
    rows = [flat[i:i + len(said)] for i in range(0, len(flat), len(said))]
    return [(said[row.index(max(row))], max(row)) for row in rows]
