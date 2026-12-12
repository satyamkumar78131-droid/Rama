"""RAMA backend upgrade tests (2026-12-12) — mocks ke saath, network-free.

Run:  python -m pytest backend/tests/ -q
  ya: python -m unittest discover -s backend/tests -v
"""
import io
import json
import os
import sys
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Test DB alag rakho, asli keys hatao (brain calls mock honge)
os.environ["DATABASE_URL"] = "sqlite:////tmp/rama-test-upgrade.db"
for _k in ("GROQ_API_KEY", "GEMINI_API_KEY", "HF_TOKEN"):
    os.environ.pop(_k, None)
if os.path.exists("/tmp/rama-test-upgrade.db"):
    os.remove("/tmp/rama-test-upgrade.db")

import web_search as ws  # noqa: E402
from security_analyze import analyze_text  # noqa: E402
from url_reader import UrlReadError, read_url, validate_public_url  # noqa: E402


class TestSearchIntent(unittest.TestCase):
    def test_news(self):
        i = ws.search_intent("latest India news today")
        self.assertTrue(i["news"] and i["needs_search"])

    def test_code(self):
        i = ws.search_intent("Python FastAPI streaming response documentation")
        self.assertTrue(i["code"] and i["needs_search"])

    def test_explicit_search(self):
        self.assertTrue(ws.search_intent("web pe search karo bitcoin price")["explicit"])
        self.assertTrue(ws.search_intent("google karo ye baat")["needs_search"])

    def test_factual_hinglish(self):
        self.assertTrue(ws.search_intent("Bharat ki rajdhani kya hai")["needs_search"])
        self.assertEqual(ws.clean_search_query("Bharat ki rajdhani kya hai"),
                         "India capital")

    def test_copy_format(self):
        self.assertTrue(ws.search_intent("ye jawab copy format me do")["copy_format"])

    def test_greeting_no_search(self):
        self.assertFalse(ws.search_intent("hello")["needs_search"])
        self.assertFalse(ws.search_intent("ek joke sunao")["needs_search"])


class TestSearchProviders(unittest.TestCase):
    """Provider parsers — fixture HTML/JSON, koi network nahi."""

    def test_bing_parse_and_redirect_decode(self):
        import base64
        real = "https://fastapi.tiangolo.com/advanced/custom-response/"
        enc = "a1" + base64.urlsafe_b64encode(real.encode()).decode().rstrip("=")
        page = f'''<html><body><ol>
        <li class="b_algo"><h2><a href="https://www.bing.com/ck/a?!&amp;u={enc}&amp;ntb=1">
        Streaming Response - FastAPI</a></h2>
        <p>FastAPI streaming response documentation with examples.</p></li>
        </ol></body></html>'''
        orig = ws._fetch
        ws._fetch = lambda url, **kw: page.encode()
        try:
            out = ws._bing_search("fastapi streaming")
        finally:
            ws._fetch = orig
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["url"], real)
        self.assertIn("FastAPI", out[0]["title"])

    def test_ddg_html_parse(self):
        page = '''<html><body>
        <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fnews">India News</a>
        <a class="result__snippet" href="#">Aaj ki badi khabar yahan hai.</a>
        </body></html>'''
        orig = ws._fetch
        ws._fetch = lambda url, **kw: page.encode()
        try:
            out = ws._ddg_html_search("india news")
        finally:
            ws._fetch = orig
        self.assertEqual(out[0]["url"], "https://example.com/news")
        self.assertIn("khabar", out[0]["snippet"])

    def test_google_news_rss_parse(self):
        rss = b'''<?xml version="1.0"?><rss><channel>
        <item><title>India wins match - India Today</title>
        <link>https://news.google.com/rss/articles/abc</link>
        <description>India ne match jeeta.</description>
        <pubDate>Fri, 12 Dec 2026 10:00:00 GMT</pubDate>
        <source url="https://indiatoday.in">India Today</source></item>
        </channel></rss>'''
        orig = ws._fetch
        ws._fetch = lambda url, **kw: rss
        try:
            out = ws._google_news_search("india news")
        finally:
            ws._fetch = orig
        self.assertEqual(out[0]["source"], "India Today")
        self.assertIn("India wins", out[0]["title"])

    def test_wikipedia_and_github_parse(self):
        orig = ws._get_json
        ws._get_json = lambda url, **kw: (
            {"query": {"search": [{"title": "New Delhi",
                                   "snippet": "New Delhi is the <b>capital</b> of India"}]}}
            if "wikipedia" in url else
            {"items": [{"full_name": "tiangolo/fastapi",
                        "description": "FastAPI framework",
                        "stargazers_count": 80000,
                        "html_url": "https://github.com/tiangolo/fastapi"}]})
        try:
            wiki = ws._wikipedia_search("capital of India")
            gh = ws._github_search("fastapi")
        finally:
            ws._get_json = orig
        self.assertEqual(wiki[0]["url"], "https://en.wikipedia.org/wiki/New_Delhi")
        self.assertNotIn("<b>", wiki[0]["snippet"])
        self.assertEqual(gh[0]["source"], "github.com")

    def test_web_search_parallel_dedupe_rank_cache(self):
        calls = {"n": 0}

        def fake_bing(q):
            calls["n"] += 1
            return [{"title": "India capital New Delhi", "snippet": "capital",
                     "url": "https://a.example/1", "source": "a.example"},
                    {"title": "Dup", "snippet": "x",
                     "url": "https://a.example/1", "source": "a.example"}]

        def fake_wiki(q):
            return [{"title": "New Delhi", "snippet": "capital of India",
                     "url": "https://en.wikipedia.org/wiki/New_Delhi",
                     "source": "wikipedia.org"}]

        orig = ws._providers_for
        ws._providers_for = lambda intent: [("bing", fake_bing),
                                            ("wikipedia", fake_wiki)]
        ws._cache.clear()
        try:
            out = ws.web_search("India capital testquery123", max_results=5)
            out2 = ws.web_search("India capital testquery123", max_results=5)
        finally:
            ws._providers_for = orig
            ws._cache.clear()
        urls = [r["url"] for r in out]
        self.assertEqual(len(urls), len(set(urls)))  # dedupe
        self.assertEqual(calls["n"], 1)  # dusri baar cache se
        self.assertEqual(out, out2)


class TestUrlReaderSSRF(unittest.TestCase):
    def test_blocks_localhost_and_private(self):
        for url in ("http://localhost:8000/admin", "http://127.0.0.1/",
                    "http://169.254.169.254/latest/meta-data/",
                    "http://10.0.0.5/", "http://[::1]/",
                    "file:///etc/passwd", "ftp://example.com/x"):
            with self.assertRaises(UrlReadError, msg=url):
                validate_public_url(url)

    def test_blocks_hostname_resolving_private(self):
        with self.assertRaises(UrlReadError):
            validate_public_url("https://evil.example.com/",
                                resolver=lambda h: ["192.168.1.1"])

    def test_redirect_to_private_blocked(self):
        def opener(url):
            return 302, {"Location": "http://127.0.0.1/admin"}, b""
        with self.assertRaises(UrlReadError):
            read_url("https://public.example.com/",
                     resolver=lambda h: ["93.184.216.34"], opener=opener)

    def test_extracts_title_text_links(self):
        html = b"""<html><head><title>Test Page</title>
        <meta name="description" content="Ek test page hai."></head>
        <body><script>evil()</script><h1>Namaste</h1>
        <p>Ye page ka asli text hai.</p>
        <a href="/dusra">Dusra page</a></body></html>"""

        def opener(url):
            return 200, {"Content-Type": "text/html; charset=utf-8"}, html

        out = read_url("https://public.example.com/",
                       resolver=lambda h: ["93.184.216.34"], opener=opener)
        self.assertEqual(out["title"], "Test Page")
        self.assertIn("asli text", out["text"])
        self.assertNotIn("evil", out["text"])
        self.assertIn("https://public.example.com/dusra", out["links"])

    def test_binary_content_type_blocked(self):
        def opener(url):
            return 200, {"Content-Type": "application/octet-stream"}, b"\x00\x01"
        with self.assertRaises(UrlReadError):
            read_url("https://public.example.com/file.bin",
                     resolver=lambda h: ["93.184.216.34"], opener=opener)


class TestSecurityAnalyze(unittest.TestCase):
    def test_otp_scam_high_risk(self):
        out = analyze_text(
            "URGENT! Aapka bank account band ho jayega. Turant OTP batao "
            "aur http://sbi-verify-account.xyz/login pe click karo. "
            "KYC update nahi kiya to 24 ghante me account freeze!")
        self.assertEqual(out["risk_level"], "high")
        self.assertGreaterEqual(out["risk_score"], 60)
        self.assertTrue(out["findings"])

    def test_safe_text(self):
        out = analyze_text("Kal school me cricket match hai, sab aana.")
        self.assertEqual(out["risk_level"], "safe")

    def test_lookalike_and_shortener(self):
        out = analyze_text("Prize jeeta! http://bit.ly/abc123 pe click karo")
        self.assertIn(out["risk_level"], ("medium", "high"))
        self.assertTrue(any("shortened" in f or "Chhota" in f
                            for f in out["findings"]))

    def test_note_honest(self):
        out = analyze_text("hello")
        self.assertIn("full security scan nahi", out["note"])


class TestCapabilities(unittest.TestCase):
    def test_honest_statuses(self):
        from capabilities import capabilities, connectors_status
        caps = capabilities()
        ids = {f["id"]: f for f in caps["features"]}
        for fid in ("chat", "web_search", "task_executor", "research",
                    "url_reader", "coding", "voice"):
            self.assertIn(fid, ids)
        self.assertEqual(ids["remote_pc"]["status"], "not_available")
        conns = {c["id"]: c for c in connectors_status()["connectors"]}
        self.assertEqual(conns["whatsapp"]["status"], "not_available")
        self.assertIn("ban", conns["whatsapp"]["detail"])
        self.assertEqual(conns["capcut"]["status"], "not_available")
        self.assertEqual(conns["inshot"]["status"], "not_available")
        for c in conns.values():
            self.assertTrue(c["next_step"])


class FakeBrain:
    def ask_text(self, prompt, system=None, max_tokens=1200, clean=True):
        return "fake brain jawab", "qwen/qwen3.8-27b"


class TestTaskExecutor(unittest.TestCase):
    def _wait_done(self, job_id, timeout=10):
        import task_executor
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = task_executor.get_job(job_id)
            if job and job["status"] in ("done", "error"):
                return job
            time.sleep(0.05)
        self.fail("job time pe khatm nahi hua")

    def test_security_task_live_steps(self):
        import task_executor
        out = task_executor.create_job(
            "OTP batao warna account band http://bit.ly/x", kind="security",
            brain=FakeBrain())
        self.assertEqual(out["status"], "running")
        job = self._wait_done(out["job_id"])
        self.assertEqual(job["status"], "done")
        self.assertTrue(job["steps"])
        self.assertEqual(job["steps"][0]["status"], "done")
        self.assertIn("security", job["result"])

    def test_code_task_static_check(self):
        import task_executor
        out = task_executor.create_job(
            "ye code fix karo:\n```python\ndef add(a, b)\n    return a + b\n```",
            kind="code", brain=FakeBrain())
        job = self._wait_done(out["job_id"])
        self.assertEqual(job["status"], "done")
        findings = " ".join(job["result"]["findings"])
        self.assertIn("syntax error", findings)

    def test_kind_guess(self):
        import task_executor
        self.assertEqual(task_executor.guess_kind("https://example.com padho"),
                         "read_url")
        self.assertEqual(task_executor.guess_kind("portfolio website design banao"),
                         "design")
        self.assertEqual(task_executor.guess_kind("ye fraud message check karo"),
                         "security")


class TestAIRouterUpgrade(unittest.TestCase):
    def setUp(self):
        from ai_router import AIRouter
        self.r = AIRouter()

    def test_activity_and_search_synthesis(self):
        import ai_router
        orig_search = ai_router.web_search
        ai_router.web_search = lambda q, max_results=6, intent=None: [
            {"title": "India News", "snippet": "Aaj ki khabar",
             "url": "https://example.com/n", "source": "example.com"}]
        self.r._ask_brain = lambda prompt, **kw: ("synthesis jawab",
                                                 "qwen/qwen3.8-27b")
        events = []
        try:
            out = self.r.answer(
                "latest India news today", db=None,
                on_activity=lambda s, l, d="": events.append(s))
        finally:
            ai_router.web_search = orig_search
        self.assertEqual(out["answer"], "synthesis jawab")
        self.assertEqual(len(out["sources"]), 1)
        for stage in ("thinking", "searching", "sources", "analysing",
                      "generating"):
            self.assertIn(stage, events)
        self.assertTrue(out["activity"])

    def test_copy_and_coding_prompts(self):
        seen = {}

        def fake_brain(prompt, **kw):
            seen["prompt"] = prompt
            return "jawab", "qwen/qwen3.8-27b"

        self.r._ask_brain = fake_brain
        import ai_router
        orig = ai_router.web_search
        ai_router.web_search = lambda q, max_results=6, intent=None: []
        try:
            self.r.answer("python code likho copy format me", db=None)
        finally:
            ai_router.web_search = orig
        self.assertIn("copy-ready", seen["prompt"])
        self.assertIn("senior software developer", seen["prompt"])

    def test_freellm_401_clear_message(self):
        orig = urllib.request.urlopen

        def fake_401(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized",
                                         {}, io.BytesIO(b"{}"))
        urllib.request.urlopen = fake_401
        try:
            out = self.r._ask_freellmapi("old-key-123", "some-model", "hi")
        finally:
            urllib.request.urlopen = orig
        self.assertIsNone(out)
        self.assertIn("nayi unified key", self.r._last_freellm_error)
        self.assertNotIn("old-key-123", self.r._last_freellm_error)

    def test_qwen_stream_delta_think_filtered(self):
        os.environ["GROQ_API_KEY"] = "gsk_TESTKEY"
        lines = [
            b'data: {"choices":[{"delta":{"content":"<think>soch raha"}}]}\n',
            b'data: {"choices":[{"delta":{"content":" hoon</think>Namaste"}}]}\n',
            b'data: {"choices":[{"delta":{"content":" dost!"}}]}\n',
            b"data: [DONE]\n",
        ]

        class FakeResp:
            def __enter__(self):
                return iter(lines)

            def __exit__(self, *a):
                return False

        orig = urllib.request.urlopen
        urllib.request.urlopen = lambda req, timeout=None: FakeResp()
        deltas = []
        try:
            out = self.r._ask_qwen_stream("hi", on_delta=deltas.append)
        finally:
            urllib.request.urlopen = orig
            os.environ.pop("GROQ_API_KEY", None)
        self.assertEqual(out, "Namaste dost!")
        self.assertEqual("".join(deltas), "Namaste dost!")
        self.assertNotIn("soch", "".join(deltas))


class TestMultiAgentRunImmediate(unittest.TestCase):
    def test_run_returns_immediately_and_auth_error_clear(self):
        import multi_agent
        from fastapi.testclient import TestClient
        import main

        orig_warm = multi_agent._list_model_items_warm

        def slow_warm(key, on_status=None):
            time.sleep(3)  # sleeping server jaisa hang
            return None, "Key galat hai ya expire ho gayi (401)"

        multi_agent._list_model_items_warm = slow_warm
        try:
            client = TestClient(main.app).__enter__()
            t0 = time.time()
            resp = client.post("/multi-agent/run", json={
                "mode": "chat", "task": "hello", "key": "old-key"})
            elapsed = time.time() - t0
            self.assertEqual(resp.status_code, 200)
            self.assertLess(elapsed, 1.5,
                            "POST /run hang hua — job turant banna chahiye")
            job_id = resp.json()["job_id"]
            # Background me auth error saaf aana chahiye
            deadline = time.time() + 8
            job = None
            while time.time() < deadline:
                job = client.get(f"/multi-agent/job/{job_id}").json()
                if job["status"] == "error":
                    break
                time.sleep(0.1)
            self.assertEqual(job["status"], "error")
            self.assertIn("nayi unified key", job["error"])
            self.assertTrue(job["steps"])  # warmup step live dikha
        finally:
            multi_agent._list_model_items_warm = orig_warm

    def test_error_classification(self):
        import multi_agent
        self.assertTrue(multi_agent._is_auth_error("HTTP 401"))
        self.assertTrue(multi_agent._is_sleep_error("The read operation timed out"))
        self.assertFalse(multi_agent._is_auth_error("timed out"))


class TestMainEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        import main
        cls.main = main
        # Context manager zaroori hai — warna startup (init_db) nahi chalta
        cls._ctx = TestClient(main.app)
        cls.client = cls._ctx.__enter__()

    def test_health_exact(self):
        resp = self.client.get("/health")
        self.assertEqual(resp.json(), {"status": "healthy"})
        self.assertEqual(resp.headers.get("x-content-type-options"), "nosniff")

    def test_warmup_capabilities_connectors(self):
        self.assertEqual(self.client.get("/warmup").json()["status"], "awake")
        caps = self.client.get("/capabilities").json()
        self.assertTrue(caps["features"])
        conns = self.client.get("/connectors/status").json()["connectors"]
        self.assertEqual(len(conns), 7)

    def test_cors_tightened(self):
        resp = self.client.get("/health", headers={
            "Origin": "https://rama-iota.vercel.app"})
        self.assertEqual(resp.headers.get("access-control-allow-origin"),
                         "https://rama-iota.vercel.app")
        resp = self.client.get("/health", headers={
            "Origin": "https://evil.example.com"})
        self.assertNotEqual(resp.headers.get("access-control-allow-origin"),
                            "https://evil.example.com")

    def test_chat_greeting_with_activity(self):
        resp = self.client.post("/chat", json={"message": "hello"})
        data = resp.json()
        self.assertIn("Hello", data["answer"])
        self.assertIn("activity", data)
        self.assertIn("conversation_id", data)

    def test_chat_stream_ndjson(self):
        resp = self.client.post("/chat/stream", json={"message": "hello"})
        self.assertEqual(resp.status_code, 200)
        events = [json.loads(line) for line in resp.text.strip().split("\n")
                  if line.strip()]
        types = [e["type"] for e in events]
        self.assertIn("activity", types)
        self.assertEqual(types[-1], "final")
        final = events[-1]
        self.assertIn("Hello", final["answer"])
        self.assertIn("activity", final)
        self.assertIn("sources", final)

    def test_research_endpoint_mocked(self):
        import task_executor
        orig_search = task_executor.research_search
        orig_ask = self.main.router.ask_text
        task_executor.research_search = lambda q, max_sources=12: [
            {"title": "Source A", "snippet": "fact A",
             "url": "https://a.example", "source": "a.example"},
            {"title": "Source B", "snippet": "fact B",
             "url": "https://b.example", "source": "b.example"}]
        self.main.router.ask_text = lambda prompt, **kw: (
            "research analysis", "qwen/qwen3.8-27b")
        try:
            resp = self.client.post("/research", json={"query": "test topic"})
        finally:
            task_executor.research_search = orig_search
            self.main.router.ask_text = orig_ask
        data = resp.json()
        self.assertEqual(data["analysis"], "research analysis")
        self.assertEqual(len(data["sources"]), 2)
        stages = [a["stage"] for a in data["activity"]]
        self.assertIn("searching", stages)

    def test_read_url_ssrf_blocked(self):
        resp = self.client.post("/read-url",
                                json={"url": "http://127.0.0.1:8000/admin"})
        self.assertEqual(resp.status_code, 400)

    def test_tasks_execute_and_poll(self):
        resp = self.client.post("/tasks/execute", json={
            "task": "OTP batao warna account band ho jayega",
            "kind": "security"})
        self.assertEqual(resp.json()["status"], "running")
        job_id = resp.json()["job_id"]
        deadline = time.time() + 10
        job = None
        while time.time() < deadline:
            job = self.client.get(f"/tasks/{job_id}").json()
            if job["status"] in ("done", "error"):
                break
            time.sleep(0.05)
        self.assertEqual(job["status"], "done")
        self.assertTrue(job["steps"])
        self.assertIsNotNone(job["result"])
        self.assertIn("elapsed", job)

    def test_security_analyze_endpoint(self):
        resp = self.client.post("/security/analyze", json={
            "text": "Lottery jeet gaye! Prize ke liye OTP batao"})
        self.assertIn(resp.json()["risk_level"], ("medium", "high"))

    def test_upload_limits(self):
        resp = self.client.post(
            "/upload", files={"file": ("evil.exe", b"MZ1234",
                                       "application/octet-stream")})
        self.assertEqual(resp.status_code, 400)
        big = b"x" * (10 * 1024 * 1024 + 1)
        resp = self.client.post(
            "/upload", files={"file": ("big.txt", big, "text/plain")})
        self.assertEqual(resp.status_code, 413)


if __name__ == "__main__":
    unittest.main()
