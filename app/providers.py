"""各家 AI 服務的連線方式。

市面上的 API 大致只有三種寫法，所以新增一家通常只要在 PRESETS 加一行：
  openai     OpenAI 的 /chat/completions。Gemini、Mistral、DeepSeek、Groq、Ollama、LM Studio、vLLM、
             LiteLLM 和多數公司內部閘道都相容這個格式
  azure      Azure OpenAI：完整網址裡有部署名稱，金鑰放在 api-key 標頭
  anthropic  Anthropic Claude 的 /messages：system 要另外放，回答是一段段的 content
"""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Preset:
    label: str
    style: str          # openai、azure 或 anthropic
    base_url: str = ""  # 空白代表一定要在 .env 填網址
    local: bool = False  # 在自己電腦上跑，不需要金鑰、不花錢
    extra: dict = field(default_factory=dict)  # 這一家需要多送的參數


PRESETS = {
    "azure": Preset("Azure OpenAI", "azure"),
    "openai": Preset("OpenAI", "openai", "https://api.openai.com/v1"),
    "anthropic": Preset("Anthropic Claude", "anthropic", "https://api.anthropic.com/v1"),
    "gemini": Preset("Google Gemini", "openai", "https://generativelanguage.googleapis.com/v1beta/openai"),
    "mistral": Preset("Mistral", "openai", "https://api.mistral.ai/v1"),
    "deepseek": Preset("DeepSeek", "openai", "https://api.deepseek.com/v1"),
    "groq": Preset("Groq", "openai", "https://api.groq.com/openai/v1"),
    "xai": Preset("xAI Grok", "openai", "https://api.x.ai/v1"),
    "openrouter": Preset("OpenRouter", "openai", "https://openrouter.ai/api/v1"),
    "together": Preset("Together AI", "openai", "https://api.together.xyz/v1"),
    # 關掉 Qwen3 等模型的「先思考再回答」：演角色用不到，思考的字還會吃掉 max_tokens，回答被截斷
    "ollama": Preset("Ollama", "openai", "http://127.0.0.1:11434/v1", local=True, extra={"reasoning_effort": "none"}),
    "lmstudio": Preset("LM Studio", "openai", "http://127.0.0.1:1234/v1", local=True),
    "llamacpp": Preset("llama.cpp server", "openai", "http://127.0.0.1:8080/v1", local=True),
    "vllm": Preset("vLLM", "openai", "http://127.0.0.1:8000/v1", local=True),
    # 其他相容 OpenAI 格式的服務（公司內部閘道、AWS Bedrock 經 LiteLLM 轉接等），網址填在 AI_BASE_URL
    "custom": Preset("OpenAI 相容 API", "openai"),
}
ANTHROPIC_VERSION = "2023-06-01"


@dataclass(frozen=True)
class Endpoint:
    """一個可以送出對話的地方。url 在 azure 是完整網址，其他是 .../v1 這一層。"""
    provider: str
    url: str
    key: str = ""
    model: str = ""
    timeout: float = 30

    @property
    def preset(self) -> Preset:
        return PRESETS[self.provider]

    def problems(self) -> list[str]:
        """設定缺了什麼；空的代表可以用。"""
        style, missing = self.preset.style, []
        if not self.url:
            missing.append("網址")
        elif style == "azure" and "/openai/deployments/" not in self.url:
            missing.append("完整的 Azure 網址（…/openai/deployments/<部署名稱>/chat/completions）")
        if style != "azure" and not self.model:
            missing.append("模型名稱")
        if not self.key and not self.preset.local and self.provider != "custom":
            missing.append("金鑰")
        return missing


def request(endpoint: Endpoint, messages: list[dict], temperature: float, max_tokens: int) -> tuple[str, dict, dict]:
    """組出 (網址, 標頭, 內容)。messages 一律用 OpenAI 的格式傳進來。"""
    style = endpoint.preset.style
    if style == "azure":  # 網址已經包含部署名稱與 api-version
        return endpoint.url, {"api-key": endpoint.key}, {"messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    if style == "anthropic":
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        body = {"model": endpoint.model, "max_tokens": max_tokens, "temperature": temperature,
                "messages": _alternating([m for m in messages if m["role"] != "system"])}
        if system:
            body["system"] = system
        return (endpoint.url.rstrip("/") + "/messages",
                {"x-api-key": endpoint.key, "anthropic-version": ANTHROPIC_VERSION}, body)
    headers = {"Authorization": f"Bearer {endpoint.key}"} if endpoint.key else {}
    # OpenAI 新模型改用 max_completion_tokens；其他相容服務多半只認得 max_tokens
    limit = "max_completion_tokens" if endpoint.provider == "openai" else "max_tokens"
    return (endpoint.url.rstrip("/") + "/chat/completions", headers,
            {"model": endpoint.model, "messages": messages, "temperature": temperature, limit: max_tokens,
             **endpoint.preset.extra})


def answer(endpoint: Endpoint, data: dict) -> str:
    """從回應取出文字。格式不對會丟出 KeyError、IndexError 或 TypeError。"""
    if endpoint.preset.style == "anthropic":
        return "".join(block["text"] for block in data["content"] if block["type"] == "text")
    return data["choices"][0]["message"]["content"] or ""


def _alternating(messages: list[dict]) -> list[dict]:
    """Claude 要求第一句是使用者，所以開頭是 AI 的台詞時補一句；連續同一方的話併成一段。"""
    merged: list[dict] = []
    for message in messages:
        if merged and merged[-1]["role"] == message["role"]:
            merged[-1] = {**merged[-1], "content": merged[-1]["content"] + "\n" + message["content"]}
        else:
            merged.append(dict(message))
    if not merged or merged[0]["role"] != "user":
        merged.insert(0, {"role": "user", "content": "（開始）"})
    return merged
