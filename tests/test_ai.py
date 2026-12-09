"""AI 服務的接法：各家格式、.env 設定、本機模型偵測與 ROLE_AI=auto。不會連到任何真正的服務。"""
import json

import httpx
import pytest

from app import ai, detect, providers
from app.providers import Endpoint

HELLO = [{"role": "system", "content": "你是病人"}, {"role": "assistant", "content": "醫生好"},
         {"role": "user", "content": "哪裡痛？"}]


def build(provider, **fields):
    return providers.request(Endpoint(provider, **fields), HELLO, 0.5, 100)


def test_openai_compatible_services_share_one_format():
    url, headers, body = build("gemini", url="https://g.example/v1beta/openai", key="k", model="gemini-x")
    assert url == "https://g.example/v1beta/openai/chat/completions"
    assert headers == {"Authorization": "Bearer k"}
    assert body == {"model": "gemini-x", "messages": HELLO, "temperature": 0.5, "max_tokens": 100}
    # OpenAI 本家的新模型只收 max_completion_tokens
    assert "max_completion_tokens" in build("openai", url="https://o.example/v1", key="k", model="m")[2]
    # 本機程式不需要金鑰；Ollama 另外關掉思考
    url, headers, body = build("ollama", url="http://127.0.0.1:11434/v1", model="qwen3:8b")
    assert headers == {} and body["reasoning_effort"] == "none"


def test_azure_puts_the_key_in_its_own_header():
    url, headers, body = build("azure", url="https://a.example/openai/deployments/d/chat/completions?api-version=1", key="k")
    assert url.endswith("?api-version=1") and headers == {"api-key": "k"} and "model" not in body


def test_claude_gets_system_apart_and_starts_with_the_user():
    url, headers, body = build("anthropic", url="https://c.example/v1", key="k", model="claude-x")
    assert url == "https://c.example/v1/messages"
    assert headers["x-api-key"] == "k" and headers["anthropic-version"]
    assert body["system"] == "你是病人"
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    merged = providers._alternating([{"role": "user", "content": "a"}, {"role": "user", "content": "b"}])
    assert merged == [{"role": "user", "content": "a\nb"}]
    reply = {"content": [{"type": "thinking", "thinking": "…"}, {"type": "text", "text": "右下腹"}]}
    assert providers.answer(Endpoint("anthropic", "u"), reply) == "右下腹"


def test_missing_settings_are_named():
    assert Endpoint("openai", "https://o.example/v1").problems() == ["模型名稱", "金鑰"]
    assert Endpoint("ollama", "http://127.0.0.1:11434/v1", model="m").problems() == []
    assert Endpoint("custom", "", model="m").problems() == ["網址"]
    assert "完整的 Azure 網址" in Endpoint("azure", "https://a.example", key="k").problems()[0]


def test_env_chooses_the_service(monkeypatch):
    endpoint = ai.main_endpoint()  # conftest 用 Azure，沒寫 api-version 的會補上
    assert endpoint.provider == "azure" and "api-version=" in endpoint.url and not endpoint.problems()
    monkeypatch.setenv("AI_PROVIDER", "deepseek")
    monkeypatch.setenv("AI_MODEL", "deepseek-chat")
    monkeypatch.setenv("AI_API_KEY", "k")
    endpoint = ai.main_endpoint()
    assert (endpoint.url, endpoint.model, endpoint.key) == ("https://api.deepseek.com/v1", "deepseek-chat", "k")
    monkeypatch.setenv("AI_BASE_URL", "https://gateway.example/v1")
    assert ai.main_endpoint().url == "https://gateway.example/v1"
    monkeypatch.setenv("AI_PROVIDER", "nope")
    with pytest.raises(RuntimeError, match="不認得"):
        ai.main_endpoint()


@pytest.fixture
def server(monkeypatch):
    """假的 AI 服務：回傳 responses 裡的下一個 (狀態碼, 內容)，收到的請求記在 seen。"""
    state = {"responses": [], "seen": []}

    def handle(request):
        state["seen"].append(request)
        status, content = state["responses"].pop(0)
        headers = {"retry-after": "2"} if status == 429 else {}
        return httpx.Response(status, headers=headers,
                              content=content if isinstance(content, bytes) else json.dumps(content).encode())
    monkeypatch.setattr(ai, "_client", httpx.Client(transport=httpx.MockTransport(handle)))
    return state


def test_send_reads_each_format_and_reports_failures(server):
    claude = Endpoint("anthropic", "https://c.example/v1", "k", "claude-x")
    server["responses"] = [(200, {"content": [{"type": "text", "text": "好"}]}), (429, {}), (200, b"not json")]
    assert ai.send(claude, HELLO, 0, 10) == "好"
    assert json.loads(server["seen"][0].content)["system"] == "你是病人"
    with pytest.raises(ai.AIError) as busy:
        ai.send(claude, HELLO, 0, 10)
    assert (busy.value.status, busy.value.retry_after) == (429, 2)
    with pytest.raises(ai.AIError):
        ai.send(claude, HELLO, 0, 10)


# ---------- 病人和家屬 ----------

def test_role_ai_settings(monkeypatch):
    for value, expected in (("local", "local"), ("main", "main"), ("azure", "main")):
        monkeypatch.setenv("ROLE_AI", value)
        assert ai.role_target() == expected
    monkeypatch.setenv("ROLE_AI", "ollama")
    monkeypatch.setenv("ROLE_AI_MODEL", "qwen3:4b")
    target = ai.role_target()
    assert (target.url, target.model) == ("http://127.0.0.1:11434/v1", "qwen3:4b")


def test_role_chat_goes_to_the_chosen_service(monkeypatch, server, fake_ai):
    monkeypatch.setenv("ROLE_AI", "lmstudio")
    monkeypatch.setenv("ROLE_AI_MODEL", "m")
    server["responses"] = [(200, {"choices": [{"message": {"content": "右下腹痛"}}]})]
    assert ai.role_chat(HELLO, 0.6, 50) == "右下腹痛"
    assert str(server["seen"][0].url) == "http://127.0.0.1:1234/v1/chat/completions"
    monkeypatch.setenv("ROLE_AI", "main")
    fake_ai.reply = "從 chat 來的"
    assert ai.role_chat(HELLO, 0.6, 50) == "從 chat 來的"


def found(provider, *models):
    return detect.Found(provider, provider, list(models), f"http://{provider}/v1")


def test_auto_prefers_local_models_and_falls_back_to_the_main_ai(monkeypatch):
    monkeypatch.setenv("ROLE_AI", "auto")
    for machine, expected in (
        ([found("local", "Qwen3.5-4B"), found("ollama", "a")], "local"),
        ([found("ollama", "a"), found("lmstudio", "b")], ("ollama", "a")),
        ([], "main"),
    ):
        monkeypatch.setattr(ai, "_auto", None)
        monkeypatch.setattr(detect, "scan", lambda: (machine, ""))
        target = ai.role_target()
        assert (target.provider, target.model) == expected if isinstance(target, Endpoint) else target == expected
    monkeypatch.setattr(detect, "scan", lambda: pytest.fail("只偵測一次"))
    assert ai.role_target() == "main"


def test_auto_uses_the_model_named_in_env(monkeypatch):
    monkeypatch.setenv("ROLE_AI_MODEL", "b")
    assert detect.pick([found("ollama", "a"), found("lmstudio", "b")], "b")[0].provider == "lmstudio"


def test_without_local_models_azure_is_suggested(monkeypatch):
    text = "\n".join(detect.advice([]))
    assert "Azure OpenAI" in text and "AI_PROVIDER=azure" in text and "ROLE_AI=main" in text
    assert "ROLE_AI=ollama" in "\n".join(detect.advice([found("ollama", "qwen3:4b")]))
    assert "ROLE_AI=local" in "\n".join(detect.advice([found("local", "Qwen3.5-4B")]))


def test_local_servers_are_found_by_asking_for_their_models(monkeypatch):
    def fake_get(url, timeout):
        if url.startswith("http://127.0.0.1:11434"):
            return httpx.Response(200, json={"data": [{"id": "qwen3:4b"}]})
        if url.startswith("http://127.0.0.1:8080"):
            return httpx.Response(200, text="<html>別的網站</html>")
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(detect.httpx, "get", fake_get)
    assert [(f.provider, f.models) for f in detect.local_servers()] == [("ollama", ["qwen3:4b"])]
