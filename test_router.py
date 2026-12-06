"""Compact local test for the RAMA Qwen (Groq) / Gemini router (no real keys).

Covers: think-strip, qwen no-token/dummy-token, brain tuple, Groq URL +
model + NO provider field, gemini model fallback chain, debug field
(token never leaks).
"""
import io
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, "/home/hatch/workspace/rama/backend")

os.environ.pop("GROQ_API_KEY", None)
os.environ.pop("HF_TOKEN", None)
os.environ.pop("GEMINI_API_KEY", None)

from ai_router import AIRouter, GEMINI_MODELS, QWEN_MODEL, QWEN_ROUTER_URL, _clean_answer  # noqa: E402

r = AIRouter()

# 1. think-strip (Qwen3.8-27B is a thinking model — <think> blocks stripped)
assert _clean_answer("<think>soch</think>hello") == "hello"
print("1. think-strip OK")

# 2. qwen no-token -> None
assert r._ask_qwen("hello") is None
assert r._last_qwen_error == "no token"
print("2. qwen no-token OK")

# 3. qwen dummy-token -> None, 401 + body captured, token never leaks
os.environ["GROQ_API_KEY"] = "gsk_DUMMYTOKEN12345"
assert r._ask_qwen("hello") is None
assert "401" in (r._last_qwen_error or ""), r._last_qwen_error
assert "gsk_DUMMYTOKEN12345" not in (r._last_qwen_error or "")
print("3. qwen dummy-token 401 OK:", r._last_qwen_error)

# 4. brain with no keys -> (None, None)
assert r._ask_brain("hello") == (None, None)
print("4. brain no-keys OK")

# 5. qwen request: Groq URL + model, NO provider field, no chat_template_kwargs
captured = {}
orig_urlopen = urllib.request.urlopen


class _FakeResp:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return b'{"choices": [{"message": {"content": "hello from qwen"}}]}'


def fake_urlopen_ok(req, timeout=None):
    captured["data"] = req.data.decode()
    captured["url"] = req.full_url
    captured["auth"] = req.headers.get("Authorization", "")
    captured["ua"] = req.headers.get("User-agent", "")
    return _FakeResp()


urllib.request.urlopen = fake_urlopen_ok
r2 = AIRouter()
assert r2._ask_qwen("hello") == "hello from qwen"
body = json.loads(captured["data"])
assert captured["url"] == QWEN_ROUTER_URL == "https://api.groq.com/openai/v1/chat/completions", captured
assert body["model"] == QWEN_MODEL == "qwen/qwen3.8-27b", body
assert "provider" not in body, body
assert "chat_template_kwargs" not in captured["data"]
assert captured["auth"] == "Bearer gsk_DUMMYTOKEN12345"
assert captured["ua"] == "RAMA/1.0", captured  # Cloudflare blocks Python-urllib default UA
print("5. qwen Groq request OK:", captured["url"], "+", body["model"], "(no provider field)")

# 6. HTTPError body detail captured
def fake_urlopen_400(req, timeout=None):
    raise urllib.error.HTTPError(
        req.full_url, 400, "Bad Request", {},
        io.BytesIO(b'{"error": {"message": "model not found"}}'),
    )


urllib.request.urlopen = fake_urlopen_400
r3 = AIRouter()
assert r3._ask_qwen("hello") is None
assert "model not found" in (r3._last_qwen_error or "")
assert "gsk_DUMMYTOKEN12345" not in (r3._last_qwen_error or "")
urllib.request.urlopen = orig_urlopen
print("6. 400 body captured OK:", r3._last_qwen_error)

# 7. gemini model fallback chain (mock client)
class FakeResp:
    def __init__(self, text):
        self.text = text


class FakeModels:
    def __init__(self):
        self.tried = []

    def generate_content(self, model, contents):
        self.tried.append(model)
        if model == "gemini-3.8-flash":
            raise Exception("404 NOT_FOUND. model no longer available")
        return FakeResp("fake joke answer")


class FakeClient:
    def __init__(self):
        self.models = FakeModels()


r4 = AIRouter()
r4._client = FakeClient()
assert "gemini-2.0-flash" not in GEMINI_MODELS, GEMINI_MODELS
assert r4._ask_gemini("ek joke sunao") == ("fake joke answer", "gemini-3.5-flash-lite")
assert r4._client.models.tried == ["gemini-3.8-flash", "gemini-3.5-flash-lite"]
assert r4._last_gemini_error is None
print("7. gemini model fallback chain OK:", r4._client.models.tried)

# 8. debug ALWAYS: qwen fail + gemini success -> brain gemini + debug.qwen
os.environ["DATABASE_URL"] = "sqlite:////tmp/rama-test-debug.db"
if os.path.exists("/tmp/rama-test-debug.db"):
    os.remove("/tmp/rama-test-debug.db")
from database import SessionLocal, init_db  # noqa: E402

init_db()
db = SessionLocal()
r5 = AIRouter()


def fake_qwen_fail(prompt):
    r5._last_qwen_error = "HTTP Error 400: fake provider error"
    return None


r5._ask_qwen = fake_qwen_fail
r5._ask_gemini = lambda prompt, skip=(): ("mock gemini joke", "gemini-3.8-flash")
res = r5.answer("ek chhota sa joke sunao", db)
assert res.get("brain") == "gemini", res
assert res.get("model_used") == "gemini-3.8-flash", res
assert res.get("debug") == {"qwen": "HTTP Error 400: fake provider error"}, res
db.close()
print("8. debug on gemini-fallback OK:", res.get("debug"))

# 9. picked model: FreeLLMAPI pehle, fail ho to autofall (Qwen -> Gemini)
r6 = AIRouter()
r6._ask_freellmapi = lambda key, model, prompt: "glm se jawab" if model == "glm-5.3-flash" else None
ans, used = r6._ask_brain("hello", model="glm-5.3-flash", freellm_key="sk-fake")
assert (ans, used) == ("glm se jawab", "glm-5.3-flash"), (ans, used)
r6._ask_freellmapi = lambda key, model, prompt: None
r6._ask_qwen = lambda prompt: None
r6._ask_gemini = lambda prompt, skip=(): ("autofall joke", "gemini-2.5-flash")
ans, used = r6._ask_brain("hello", model="glm-5.3-flash", freellm_key="sk-fake")
assert (ans, used) == ("autofall joke", "gemini-2.5-flash"), (ans, used)
print("9. picked model + autofall OK:", used)

print("ALL LOCAL TESTS PASSED")
