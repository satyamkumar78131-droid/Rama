"""Safe, model-driven task abilities for Rama (11 Dec TaskCenter backend).

Kept alongside the 12 Dec task_executor jobs so /abilities, POST /tasks
and the Tasks tab keep working end-to-end.

The executor deliberately exposes a small allowlist of abilities. It does not
run arbitrary shell commands. File writes are opt-in through the environment.
"""

import asyncio
import json
import os
from html.parser import HTMLParser
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote_plus
from urllib.request import Request, urlopen
from uuid import uuid4

try:
    from playwright.async_api import async_playwright
except Exception:  # Playwright package/browser na ho to bhi baaki abilities chalein
    async_playwright = None
from google_grounding import gemini_grounded_search
from web_search import web_search

TASKS = {}
TASK_LOCK = asyncio.Lock()
MAX_STEPS = 8
MAX_FILE_BYTES = 200_000


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def _workspace() -> Path:
    root = Path(os.getenv("RAMA_WORKSPACE", os.getcwd())).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_path(relative: str) -> Path:
    candidate = (_workspace() / str(relative).lstrip("/\\")).resolve()
    if candidate != _workspace() and _workspace() not in candidate.parents:
        raise ValueError("Path workspace ke bahar hai")
    return candidate


async def web_research(query):
    try:
        grounded = await asyncio.wait_for(
            asyncio.to_thread(gemini_grounded_search, query), timeout=8)
    except Exception:
        grounded = None
    if grounded:
        return {
            "answer": grounded.get("answer", ""),
            "sources": grounded.get("sources", []),
            "search_queries": grounded.get("search_queries", []),
            "model": grounded.get("model"),
            "provider": "gemini_google_search",
        }
    # Render/free instances may not have Chromium downloaded. Use the
    # dependency-free search path first, then keep browser search as fallback.
    lightweight = await asyncio.to_thread(web_search, query)
    if lightweight:
        return lightweight[:5]
    html_results = await asyncio.to_thread(_html_search, query)
    if html_results:
        return html_results[:5]
    if async_playwright is None or os.getenv("RAMA_USE_BROWSER_SEARCH", "false").lower() != "true":
        return [{
            "title": f"Google search: {query}",
            "url": "https://www.google.com/search?q=" + quote_plus(str(query)),
            "snippet": "Search results open karne ke liye link use karo.",
            "source": "google.com",
        }]
    results = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = await browser.new_page()
            url = "https://html.duckduckgo.com/html/?q=" + quote_plus(query)
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            items = page.locator(".result")
            for i in range(min(await items.count(), 5)):
                item = items.nth(i)
                link = item.locator("a.result__a")
                title = (await link.inner_text()).strip()
                href = await link.get_attribute("href")
                snippet = ""
                snip = item.locator(".result__snippet")
                if await snip.count():
                    snippet = (await snip.first.inner_text()).strip()
                if title and href:
                    results.append({"title": title, "url": href, "snippet": snippet})
        finally:
            await browser.close()
    return results


class _DuckParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.results = []
        self._current = None
        self._capture = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and "result__a" in attrs.get("class", ""):
            self._current = {"title": "", "url": attrs.get("href", ""), "snippet": ""}
            self._capture = "title"
        elif tag in {"a", "div"} and "result__snippet" in attrs.get("class", "") and self._current:
            self._capture = "snippet"

    def handle_data(self, data):
        if self._current and self._capture:
            self._current[self._capture] += data

    def handle_endtag(self, tag):
        if tag == "a" and self._current and self._capture == "title":
            self._capture = None
        if tag == "div" and self._current and self._capture == "snippet":
            item = {key: value.strip() for key, value in self._current.items()}
            if item["title"] and item["url"]:
                self.results.append(item)
            self._current = None
            self._capture = None


def _html_search(query):
    url = "https://html.duckduckgo.com/html/?q=" + quote_plus(str(query))
    req = Request(url, headers={"User-Agent": "RAMA/1.0"})
    try:
        with urlopen(req, timeout=20) as response:
            parser = _DuckParser()
            parser.feed(response.read().decode("utf-8", "replace"))
            return parser.results
    except Exception:
        return []


async def list_files(path="."):
    root = _safe_path(path)
    if not root.is_dir():
        raise ValueError("Directory nahi mili")
    files = []
    for item in sorted(root.rglob("*")):
        if item.is_file() and ".git" not in item.parts:
            files.append(str(item.relative_to(_workspace())))
            if len(files) >= 200:
                break
    return files


async def read_file(path):
    target = _safe_path(path)
    if not target.is_file():
        raise ValueError("File nahi mili")
    if target.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("File bahut badi hai")
    return target.read_text(encoding="utf-8", errors="replace")


async def write_file(path, content):
    if os.getenv("RAMA_ALLOW_FILE_WRITE", "false").lower() != "true":
        raise PermissionError("File writing disabled hai; RAMA_ALLOW_FILE_WRITE=true set karo")
    target = _safe_path(path)
    text = str(content)
    if len(text.encode("utf-8")) > MAX_FILE_BYTES:
        raise ValueError("File bahut badi hai")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return {"path": str(target.relative_to(_workspace())), "bytes": len(text.encode("utf-8"))}


async def http_get(url):
    if not (url.startswith("https://") or url.startswith("http://")):
        raise ValueError("Sirf http/https URL allowed hai")
    req = Request(url, headers={"User-Agent": "RAMA/1.0"})
    with urlopen(req, timeout=20) as response:
        body = response.read(MAX_FILE_BYTES + 1)
        if len(body) > MAX_FILE_BYTES:
            raise ValueError("Response bahut badi hai")
        return {"status": response.status, "url": response.geturl(), "body": body.decode("utf-8", errors="replace")}


async def github_search(query):
    """Search public GitHub repositories and return compact results."""
    url = "https://api.github.com/search/repositories?q=" + quote_plus(str(query)) + "&per_page=5"
    req = Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "RAMA/1.0"})
    with urlopen(req, timeout=20) as response:
        data = json.loads(response.read().decode())
    return [
        {
            "name": item.get("full_name"),
            "description": item.get("description"),
            "url": item.get("html_url"),
            "stars": item.get("stargazers_count", 0),
        }
        for item in data.get("items", [])[:5]
    ]


ABILITIES = {
    "web_research": web_research,
    "list_files": list_files,
    "read_file": read_file,
    "write_file": write_file,
    "http_get": http_get,
    "github_search": github_search,
}

ABILITY_DESCRIPTIONS = {
    "web_research": "Search the public web with Gemini Google Search grounding and return a synthesized answer with sources.",
    "list_files": "List files inside the configured Rama workspace.",
    "read_file": "Read a UTF-8 text file inside the workspace.",
    "write_file": "Write a text file inside the workspace (requires explicit server opt-in).",
    "http_get": "Fetch a small HTTP/HTTPS resource.",
    "github_search": "Search public GitHub repositories by keyword.",
}


def _extract_json(text):
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Model ne valid JSON plan nahi diya")
    return json.loads(text[start:end + 1])


def _local_plan(instruction, allowed):
    base = os.getenv("LOCAL_LLM_BASE_URL", "http://localhost:11434/v1").rstrip("/")
    model = os.getenv("LOCAL_LLM_MODEL", "qwen2.5:27b")
    prompt = {
        "model": model,
        "temperature": 0.1,
        "max_tokens": 700,
        "messages": [
            {"role": "system", "content": "You are a task planner. Return JSON only: {\"steps\":[{\"ability\":\"name\",\"args\":{}}]}. Use only the listed abilities. Keep it short and never invent abilities."},
            {"role": "user", "content": f"Abilities: {json.dumps(allowed)}\nTask: {instruction}"},
        ],
    }
    headers = {"Content-Type": "application/json"}
    key = os.getenv("LOCAL_LLM_API_KEY", "").strip()
    if key:
        headers["Authorization"] = "Bearer " + key
    req = Request(base + "/chat/completions", data=json.dumps(prompt).encode(), headers=headers, method="POST")
    with urlopen(req, timeout=90) as response:
        data = json.loads(response.read().decode())
    return _extract_json(data["choices"][0]["message"]["content"])


def _fallback_plan(instruction, allowed):
    low = instruction.lower()
    if ("github" in low or "git hub" in low) and "github_search" in allowed:
        ability = "github_search"
    elif "search" in low or "research" in low or "खोज" in low:
        ability = "web_research"
    elif "list" in low and "file" in low:
        ability = "list_files"
    else:
        return {"steps": []}
    if ability in {"web_research", "github_search"}:
        # "github search fastapi" -> query sirf "fastapi" (relevant results)
        import re as _re
        q = _re.sub(r"^\s*(github\s*search|web\s*research|search|research|khojo?)\b[:\s-]*",
                    "", instruction, flags=_re.I).strip() or instruction
        args = {"query": q}
    else:
        args = {"path": "."}
    return {"steps": [{"ability": ability, "args": args}]}


async def plan_task(instruction, allowed_abilities=None):
    allowed = [a for a in (allowed_abilities or list(ABILITIES)) if a in ABILITIES]
    if not allowed:
        raise ValueError("Koi valid ability select nahi hui")
    # Local planner sirf tab try karo jab LOCAL_LLM_BASE_URL set ho —
    # warna localhost pe latak kar task executor slow/hang lagta tha.
    if os.getenv("LOCAL_LLM_BASE_URL", "").strip():
        try:
            plan = await asyncio.to_thread(_local_plan, instruction, {a: ABILITY_DESCRIPTIONS[a] for a in allowed})
        except Exception:
            plan = _fallback_plan(instruction, allowed)
    else:
        plan = _fallback_plan(instruction, allowed)
    steps = plan.get("steps", []) if isinstance(plan, dict) else []
    clean = []
    for step in steps[:MAX_STEPS]:
        if not isinstance(step, dict) or step.get("ability") not in allowed:
            continue
        clean.append({"ability": step["ability"], "args": step.get("args") if isinstance(step.get("args"), dict) else {}})
    # Model kabhi valid JSON ke saath empty steps return kar deta hai. Clear
    # search/file tasks ko deterministic fallback se executable banao.
    if not clean:
        fallback = _fallback_plan(instruction, allowed)
        fallback_steps = fallback.get("steps", []) if isinstance(fallback, dict) else []
        for step in fallback_steps[:MAX_STEPS]:
            if isinstance(step, dict) and step.get("ability") in allowed:
                clean.append({
                    "ability": step["ability"],
                    "args": step.get("args") if isinstance(step.get("args"), dict) else {},
                })
    return {"steps": clean}


async def run_task(task_id, instruction, allowed_abilities=None):
    TASKS[task_id]["status"] = "running"
    TASKS[task_id]["started_at"] = timestamp()
    try:
        plan = await plan_task(instruction, allowed_abilities)
        TASKS[task_id]["plan"] = plan
        if not plan["steps"]:
            raise ValueError("Task ke liye koi executable step nahi bana")
        results = []
        for step in plan["steps"]:
            ability = step["ability"]
            result = await ABILITIES[ability](**step["args"])
            results.append({"ability": ability, "result": result})
        TASKS[task_id]["result"] = results
        TASKS[task_id]["status"] = "completed"
    except Exception as error:
        TASKS[task_id]["status"] = "failed"
        TASKS[task_id]["error"] = str(error)[:500]
    TASKS[task_id]["completed_at"] = timestamp()


async def create_task(instruction, allowed_abilities=None):
    task_id = str(uuid4())
    TASKS[task_id] = {
        "id": task_id, "instruction": instruction, "status": "queued",
        "created_at": timestamp(), "started_at": None, "completed_at": None,
        "plan": None, "result": None, "error": None,
        "allowed_abilities": [a for a in (allowed_abilities or list(ABILITIES)) if a in ABILITIES],
    }
    asyncio.create_task(run_task(task_id, instruction, allowed_abilities))
    return TASKS[task_id]


def get_task(task_id):
    return TASKS.get(task_id)
