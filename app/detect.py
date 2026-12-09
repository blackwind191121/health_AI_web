"""找出這台電腦上可以用的語言模型，沒有的話建議改用 Azure。

兩種來源：
  1. 本專案自己用 PyTorch 載入的模型（python manage.py setup-models 下載的那個），需要 NVIDIA 顯示卡
  2. 已經在背景執行的本機模型程式：Ollama、LM Studio、llama.cpp server、vLLM
     它們都提供 OpenAI 相容的 /v1/models，問一下就知道有沒有開、裝了哪些模型
"""
import importlib.util
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import httpx

from . import config
from .providers import PRESETS

PROBE_SECONDS = 0.8  # 本機沒開的連接埠會馬上被拒絕，這只是給開著但很慢的程式


@dataclass
class Found:
    provider: str  # local（本專案的 PyTorch 模型）或 PRESETS 的名稱
    label: str
    models: list[str] = field(default_factory=list)
    url: str = ""


def gpu_model(check_cuda: bool = True) -> tuple[Found | None, str]:
    """本專案的 PyTorch 模型。回傳 (找到的模型, 不能用的原因)。"""
    folder = config.role_model_dir()
    if not (folder / "config.json").is_file():
        return None, f"沒有下載模型（{folder}）"
    if importlib.util.find_spec("torch") is None:
        return None, "沒有安裝 PyTorch（requirements-local.txt）"
    if check_cuda:
        import torch  # 載入要好幾秒，所以確定有模型才做
        if not torch.cuda.is_available():
            return None, "PyTorch 找不到 NVIDIA 顯示卡"
    return Found("local", f"PyTorch + 顯示卡（{folder.name}）", [folder.name], str(folder)), ""


def _probe(name: str, timeout: float) -> Found | None:
    preset = PRESETS[name]
    url = config.get(f"{name.upper()}_BASE_URL", preset.base_url)  # 例如 Ollama 開在別台電腦
    try:
        response = httpx.get(url.rstrip("/") + "/models", timeout=timeout)
        models = [item["id"] for item in response.json()["data"]]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None  # 沒開，或那個連接埠是別的程式
    return Found(name, preset.label, models, url)


def local_servers(timeout: float = PROBE_SECONDS) -> list[Found]:
    """同時問所有本機程式；Windows 對沒開的連接埠要等約 2 秒才放棄，一個一個問太慢。"""
    names = [name for name, preset in PRESETS.items() if preset.local]
    with ThreadPoolExecutor(len(names)) as pool:
        return [found for found in pool.map(lambda name: _probe(name, timeout), names) if found]


def scan(check_cuda: bool = True) -> tuple[list[Found], str]:
    """回傳 (所有找到的本機模型, PyTorch 模型不能用的原因)。"""
    gpu, why_not = gpu_model(check_cuda)
    return ([gpu] if gpu else []) + [server for server in local_servers() if server.models], why_not


def pick(found: list[Found], wanted_model: str = "") -> tuple[Found, str] | None:
    """自動選一個：優先用本專案的模型，再來是有指定模型名稱的那個程式，最後是第一個找到的。"""
    for item in found:
        if item.provider == "local":
            return item, item.models[0]
    for item in found:
        if wanted_model in item.models:
            return item, wanted_model
    return (found[0], found[0].models[0]) if found else None


def advice(found: list[Found]) -> list[str]:
    """給使用者看的建議，每行一句。"""
    if not found:
        return [
            "這台電腦沒有可用的本機語言模型。",
            "建議改用 Azure OpenAI 演病人和家屬（依用量計費，不需要顯示卡）：",
            "  1. 在 Azure AI Foundry 部署一個聊天模型（例如 gpt-4o-mini），取得網址與金鑰",
            "  2. .env 設定 AI_PROVIDER=azure、AZURE_OPENAI_ENDPOINT、AZURE_OPENAI_KEY",
            "  3. .env 設定 ROLE_AI=main（病人和家屬也交給 Azure）",
            "想免費在本機跑：安裝 Ollama 後執行 ollama pull qwen3:4b，再設定 ROLE_AI=auto",
        ]
    best, model = pick(found, config.get("ROLE_AI_MODEL"))
    if best.provider == "local":
        return [f"建議設定 ROLE_AI=local，用 {best.label} 演病人和家屬（不花錢）。"]
    return [f"建議設定 ROLE_AI={best.provider} 與 ROLE_AI_MODEL={model}，用 {best.label} 演病人和家屬（不花錢）。",
            "或設定 ROLE_AI=auto，每次啟動時自動挑選。"]
