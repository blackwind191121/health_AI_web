"""在自己的顯示卡上跑語言模型（PyTorch），用來演病人和家屬。"""
import threading

from . import config, offline  # noqa: F401  offline 要在 transformers 之前

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

_lock = threading.Lock()  # 顯示卡一次只回答一個人，其他人排隊
_model = _tokenizer = None


def load() -> None:
    """把模型從硬碟載入顯示卡。只會載入一次，啟動網站時就先做好。"""
    global _model, _tokenizer
    if _model is not None:
        return
    folder = config.role_model_dir()
    # 用 4 個位元存每個參數，顯示卡用量大約是原本的四分之一，品質會差一點點
    smaller = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
    _tokenizer = AutoTokenizer.from_pretrained(folder, local_files_only=True)
    _model = AutoModelForCausalLM.from_pretrained(
        folder, local_files_only=True, dtype=torch.bfloat16, quantization_config=smaller, device_map={"": 0})
    _model.eval()
    _generate([{"role": "user", "content": "你好"}], 0.6, 5)  # 第一次計算特別慢，先做一次，學員就不用等


def chat(messages: list[dict], temperature: float, max_tokens: int) -> str:
    """和 ai.chat 用法相同：收到對話，回傳文字。"""
    with _lock:
        load()
        return _generate(messages, temperature, max_tokens)


def _generate(messages: list[dict], temperature: float, max_tokens: int) -> str:
    # 1. 文字變成一串數字（token），因為模型只會計算數字
    inputs = _tokenizer.apply_chat_template(
        messages, add_generation_prompt=True, enable_thinking=False, return_dict=True, return_tensors="pt",
    ).to(_model.device)
    # 2. 模型一個字一個字往後接；inference_mode 代表只使用、不訓練，比較省記憶體
    with torch.inference_mode():
        output = _model.generate(
            **inputs, max_new_tokens=max_tokens,
            do_sample=True, temperature=temperature, top_p=0.8, top_k=20,
        )
    # 3. 去掉前面的題目，只把新產生的數字變回文字
    return _tokenizer.decode(output[0, inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip()
