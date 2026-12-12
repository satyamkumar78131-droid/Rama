"""Rama — Task Executor (safe, in-app tasks, live steps).

POST /tasks/execute turant {job_id, status:"running"} deta hai; kaam
background thread me chalta hai aur har step live update hota hai
(GET /tasks/{job_id} poll karo).

Safe tasks hi chalte hain:
- research      : multi-source web research + synthesis
- read_url      : URL padh ke summary
- code          : code error analysis + static check (Python syntax/AST)
                  + fixed code (brain se) — code RUN nahi hota
- design        : portfolio/website/app design ka poora HTML/CSS/JS code
- generate      : koi bhi code/content generation (brain se)
- summarize     : lambe text ki summary
- security      : fraud/spam/link risk scan (text)
- automation    : instant-reply/FAQ/automation plan + ready templates
- general       : brain se seedha jawab

Koi arbitrary shell command, remote PC ya device control NAHI hai —
suraksha ke liye. Kind na diya ho to task ke shabdon se guess hota hai.
"""
import ast
import re
import threading
import time
import uuid

from security_analyze import analyze_text
from url_reader import UrlReadError, read_url
from web_search import clean_search_query, research_search, search_intent

MAX_JOBS = 30
JOBS = {}
JOBS_LOCK = threading.Lock()

_URL_RE = re.compile(r"https?://[^\s<>()\"']+|www\.[^\s<>()\"']+", re.I)

_KIND_GUESS = [
    ("read_url", re.compile(r"\b(url|link|website|page)\b.{0,20}\b(padho|padh|read|kholo|summary)\b"
                            r"|\b(padho|read)\b.{0,20}\b(url|link|website|page)\b", re.I)),
    ("security", re.compile(r"\b(fraud|spam|scam|phishing|safe hai|check karo ye message|"
                            r"ye message|link check|risk)\b", re.I)),
    ("research", re.compile(r"\b(research|khoj|jaankari|jankari|information|"
                            r"pata karo|dhundho|dhoondho|search)\b", re.I)),
    ("design", re.compile(r"\b(portfolio|website|web ?site|landing page|app design|"
                          r"ui design|design banao|design bana)\b", re.I)),
    ("code", re.compile(r"\b(code|error|bug|debug|fix|python|javascript|program|"
                        r"function|traceback|exception)\b", re.I)),
    ("summarize", re.compile(r"\b(summary|summarize|sankshep|short me|chhota karo)\b", re.I)),
    ("automation", re.compile(r"\b(automation|auto reply|instant reply|faq|"
                              r"welcome message|away message)\b", re.I)),
]


def guess_kind(task: str) -> str:
    text = task or ""
    if _URL_RE.search(text) and len(text) < 300:
        # Sirf URL (ya URL + chhoti baat) -> URL padho
        return "read_url"
    for kind, pattern in _KIND_GUESS:
        if pattern.search(text):
            return kind
    return "general"


def _prune():
    with JOBS_LOCK:
        if len(JOBS) <= MAX_JOBS:
            return
        old = sorted(JOBS.values(), key=lambda j: j["created"])[:len(JOBS) - MAX_JOBS]
        for job in old:
            JOBS.pop(job["job_id"], None)


def _step(job, label, detail=""):
    step = {"label": label, "status": "running", "detail": detail}
    with JOBS_LOCK:
        job["steps"].append(step)
    return step


def _finish(step, status="done", detail=""):
    step["status"] = status
    if detail:
        step["detail"] = detail


def create_job(task: str, kind: str = None, brain=None) -> dict:
    """Job banao, background me chalao, turant {job_id, status} do.
    brain: ai_router.AIRouter instance (ask_text ke liye)."""
    task = (task or "").strip()
    kind = (kind or "").strip().lower() or guess_kind(task)
    if kind not in ("research", "read_url", "code", "design", "generate",
                    "summarize", "security", "automation", "general"):
        kind = guess_kind(task)
    _prune()
    job_id = uuid.uuid4().hex[:12]
    job = {
        "job_id": job_id, "task": task, "kind": kind,
        "status": "running", "steps": [], "result": None,
        "error": None, "created": time.time(), "finished": None,
    }
    with JOBS_LOCK:
        JOBS[job_id] = job
    t = threading.Thread(target=_run_job, args=(job, brain), daemon=True)
    t.start()
    return {"job_id": job_id, "status": "running", "kind": kind}


def get_job(job_id: str):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            return None
        end = job["finished"] or time.time()
        return {
            "job_id": job["job_id"],
            "task": job["task"],
            "kind": job["kind"],
            "status": job["status"],
            "steps": [dict(s) for s in job["steps"]],
            "result": job["result"],
            "error": job["error"],
            "elapsed": round(end - job["created"], 1),
        }


def _brain_text(brain, prompt, system=None, max_tokens=1600, clean=True):
    if brain is None:
        return None, None
    try:
        return brain.ask_text(prompt, system=system,
                              max_tokens=max_tokens, clean=clean)
    except Exception:
        return None, None


def _run_job(job, brain):
    try:
        kind = job["kind"]
        task = job["task"]
        if kind == "research":
            result = _do_research(job, task, brain)
        elif kind == "read_url":
            result = _do_read_url(job, task, brain)
        elif kind == "code":
            result = _do_code(job, task, brain)
        elif kind == "design":
            result = _do_design(job, task, brain)
        elif kind == "summarize":
            result = _do_summarize(job, task, brain)
        elif kind == "security":
            result = _do_security(job, task)
        elif kind == "automation":
            result = _do_automation(job, task, brain)
        elif kind == "generate":
            result = _do_generate(job, task, brain)
        else:
            result = _do_general(job, task, brain)
        with JOBS_LOCK:
            job["status"] = "done"
            job["result"] = result
    except Exception as e:
        with JOBS_LOCK:
            job["status"] = "error"
            job["error"] = f"Task ruk gaya: {type(e).__name__}: {str(e)[:200]}"
    finally:
        with JOBS_LOCK:
            job["finished"] = time.time()


# --------------------------------------------------------------- task kinds

def research_with_activity(query, brain, max_sources=12, emit=None):
    """Research core — /research endpoint aur task executor dono use karte hain.
    emit(stage, label, detail) live activity ke liye."""
    def _emit(stage, label, detail=""):
        if emit:
            try:
                emit(stage, label, detail)
            except Exception:
                pass

    _emit("thinking", "Research plan bana raha hoon…")
    search_q = clean_search_query(query)
    _emit("searching", "Kai sources pe search kar raha hoon…",
          "web + news + Wikipedia + GitHub")
    sources = research_search(search_q, max_sources=max_sources)
    if not sources:
        _emit("sources", "Web pe sources nahi mile")
        text, used = _brain_text(
            brain,
            f"Question: {query}\n\nWeb search se kuch nahi mila. Apne "
            "knowledge se jawab do aur saaf batao ki ye web-verified nahi hai. "
            "Answer in the same language as the question.")
        return {
            "query": query, "sources": [],
            "analysis": text or "Is topic pe abhi jaankari nahi mil payi. "
                                "Thodi der baad dobara try karo.",
            "model_used": used,
        }
    _emit("sources", f"{len(sources)} sources mile",
          ", ".join(sorted({s.get('source', '') for s in sources
                            if s.get('source')}))[:140])
    _emit("analysing", "Sources ko compare karke analysis bana raha hoon…")
    web_text = "\n".join(
        f"[{i + 1}] {s.get('title', '')} ({s.get('source', '')}): "
        f"{s.get('snippet', '')}"
        for i, s in enumerate(sources))
    _emit("generating", "Final analysis likh raha hoon…")
    text, used = _brain_text(
        brain,
        f"Research question: {query}\n\nSources:\n{web_text}\n\n"
        "Write a clear research analysis in the same language as the "
        "question (Hindi/Hinglish/English): main findings first, then "
        "details. Mention source names for key facts. If sources "
        "disagree, point it out. Do not invent facts not in the sources.",
        max_tokens=1800)
    if not text:
        # Brain fail — sources ka saaf summary hi analysis hai
        lines = [f"• {s.get('title', '')} ({s.get('source', '')})\n"
                 f"  {(s.get('snippet') or '')[:280]}" for s in sources[:6]]
        text = "Sources se ye mila:\n\n" + "\n\n".join(lines)
    return {"query": query, "sources": sources, "analysis": text,
            "model_used": used}


def _do_research(job, task, brain):
    activity_steps = {}

    def emit(stage, label, detail=""):
        # Har stage ka ek step — naya stage aaye to purana done
        for s in activity_steps.values():
            if s["status"] == "running":
                _finish(s)
        activity_steps[stage] = _step(job, label, detail)

    result = research_with_activity(task, brain, emit=emit)
    for s in activity_steps.values():
        if s["status"] == "running":
            _finish(s)
    return {"kind": "research", "answer": result["analysis"],
            "sources": result["sources"], "model_used": result["model_used"]}


def _do_read_url(job, task, brain):
    m = _URL_RE.search(task)
    if not m:
        raise ValueError("Task me koi URL nahi mila — link paste karke bhejo.")
    url = m.group(0).rstrip(".,)")
    step = _step(job, "URL khol raha hoon…", url[:120])
    try:
        page = read_url(url)
    except UrlReadError as e:
        _finish(step, "failed", str(e))
        raise ValueError(str(e))
    _finish(step, "done", page.get("title") or page["final_url"])
    step = _step(job, "Page ka summary bana raha hoon…",
                 f"{page['chars']} characters mile")
    text, used = _brain_text(
        brain,
        f"Web page title: {page.get('title', '')}\nURL: {page['final_url']}\n\n"
        f"Page text:\n{page['text'][:9000]}\n\n"
        "Is page ka saaf summary do Hinglish me: page kis baare me hai, "
        "main points bullet me, aur koi important date/number ho to wo bhi.")
    _finish(step)
    return {
        "kind": "read_url",
        "answer": text or page["summary"],
        "title": page.get("title", ""),
        "url": page["final_url"],
        "links": page["links"][:20],
        "model_used": used,
    }


def _static_check_code(task: str):
    """Code block nikalo, Python ho to syntax/AST check karo (run NAHI)."""
    blocks = re.findall(r"```(?:\w+)?\n(.*?)```", task, flags=re.S)
    code = max(blocks, key=len) if blocks else ""
    findings = []
    if not code:
        return "", findings
    try:
        tree = ast.parse(code)
        findings.append("Python syntax sahi hai (parse ho gaya).")
        funcs = [n.name for n in ast.walk(tree)
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        if funcs:
            findings.append(f"Functions mile: {', '.join(funcs[:10])}")
        # Aam galtiyaan
        if re.search(r"except\s*:", code):
            findings.append("Bare 'except:' hai — specific exception pakdo, warna asli error chhup jata hai.")
        if re.search(r"\beval\s*\(|\bexec\s*\(", code):
            findings.append("eval/exec use ho raha hai — suraksha risk, ho sake to hatao.")
        if re.search(r"(password|api[_-]?key|secret|token)\s*=\s*['\"][^'\"]+['\"]",
                     code, flags=re.I):
            findings.append("Code me password/key seedha likha hai — env variable me rakho, share mat karo.")
    except SyntaxError as e:
        findings.append(f"Python syntax error — line {e.lineno}: {e.msg}")
    return code, findings


def _do_code(job, task, brain):
    step = _step(job, "Code check kar raha hoon (static check, run nahi hota)…")
    code, findings = _static_check_code(task)
    _finish(step, "done",
            " · ".join(findings)[:300] if findings else "Code block nahi mila — sawal se samjhunga")
    sources = []
    intent = search_intent(task)
    if intent["code"]:
        step = _step(job, "GitHub/docs pe related jaankari dhundh raha hoon…")
        try:
            from web_search import web_search
            sources = web_search(clean_search_query(task)[:120],
                                 max_results=5, intent=intent)
        except Exception:
            sources = []
        _finish(step, "done", f"{len(sources)} sources mile" if sources else "Sources nahi mile")
    step = _step(job, "Error ki wajah + fixed code bana raha hoon…")
    src_text = ""
    if sources:
        src_text = "\n\nRelated sources:\n" + "\n".join(
            f"- {s.get('title', '')} ({s.get('source', '')}): {s.get('snippet', '')}"
            for s in sources[:4])
    text, used = _brain_text(
        brain,
        f"Task/question:\n{task}\n\nStatic check findings: "
        f"{'; '.join(findings) if findings else 'none'}{src_text}\n\n"
        "Jawab Hinglish me do: 1) Error/problem ki asli wajah, "
        "2) Poora fixed code ek fenced code block me, "
        "3) Kya badla aur kyun — short me. "
        "Code run karne ka daava mat karo.",
        system=("You are RAMA, an expert senior software developer and "
                "debugger. Never invent APIs that do not exist."),
        max_tokens=2000, clean=False)
    _finish(step)
    if not text:
        answer = ("Brain abhi jawab nahi de pa raha. Static check se ye mila:\n- "
                  + "\n- ".join(findings)) if findings else \
            "Brain abhi jawab nahi de pa raha — thodi der baad dobara try karo."
        return {"kind": "code", "answer": answer, "findings": findings,
                "sources": sources, "model_used": used}
    return {"kind": "code", "answer": text, "findings": findings,
            "sources": sources, "model_used": used}


def _do_design(job, task, brain):
    step = _step(job, "Design plan bana raha hoon…")
    _finish(step)
    step = _step(job, "Poora HTML/CSS/JS code likh raha hoon…")
    text, used = _brain_text(
        brain,
        f"Design task: {task}\n\n"
        "Ek hi HTML file me poora, chalne wala design banao: modern look, "
        "mobile-first responsive, sundar colors/gradient, smooth animation. "
        "Pehle 2-3 line me batao design kaisa hai, phir poora code ek "
        "fenced html code block me do. Koi external paid cheez nahi — "
        "sirf HTML/CSS/JS. Jawab Hinglish me, code comments simple English me.",
        system=("You are RAMA, an expert web/app UI designer and frontend "
                "developer."),
        max_tokens=3000, clean=False)
    _finish(step)
    if not text:
        raise ValueError("Brain abhi design nahi bana pa raha — dobara try karo.")
    return {"kind": "design", "answer": text, "model_used": used,
            "note": "Code ko .html file me save karke browser me kholo. "
                    "Phone pe app jaisa chahiye to PWA bana ke install karo."}


def _do_generate(job, task, brain):
    step = _step(job, "Bana raha hoon…")
    text, used = _brain_text(
        brain,
        f"Task: {task}\n\nPoora, ready-to-use jawab do Hinglish me. "
        "Code ho to fenced code block me do.",
        max_tokens=2500, clean=False)
    _finish(step)
    if not text:
        raise ValueError("Brain abhi jawab nahi de pa raha — dobara try karo.")
    return {"kind": "generate", "answer": text, "model_used": used}


def _do_summarize(job, task, brain):
    step = _step(job, "Summary bana raha hoon…")
    text, used = _brain_text(
        brain,
        f"Is text ki saaf summary do Hinglish me — main points bullet me:\n\n{task[:12000]}",
        max_tokens=1000)
    _finish(step)
    if not text:
        raise ValueError("Brain abhi summary nahi bana pa raha — dobara try karo.")
    return {"kind": "summarize", "answer": text, "model_used": used}


def _do_security(job, task):
    step = _step(job, "Fraud/spam ke signs check kar raha hoon…")
    result = analyze_text(task)
    _finish(step, "done",
            f"Risk: {result['risk_level']} ({result['risk_score']}/100)")
    return {"kind": "security", "answer": result["advice"],
            "security": result}


def _do_automation(job, task, brain):
    step = _step(job, "Automation plan + ready templates bana raha hoon…")
    text, used = _brain_text(
        brain,
        f"Automation task: {task}\n\n"
        "Ek practical plan do Hinglish me:\n"
        "1) Official/safe tareeka kya hai (WhatsApp Business Away Message, "
        "Instagram Welcome/FAQ/Instant Reply, YouTube community post — jo "
        "lage). Unofficial bot/automation suggest MAT karo (ban risk).\n"
        "2) Ready-to-paste message templates (welcome, away, FAQ jawab) — "
        "copy format me, alag-alag code block me taaki copy aasan ho.\n"
        "3) Step-by-step setup (phone se, 1-2-3 me).",
        max_tokens=1800)
    _finish(step)
    if not text:
        raise ValueError("Brain abhi plan nahi bana pa raha — dobara try karo.")
    return {"kind": "automation", "answer": text, "model_used": used}


def _do_general(job, task, brain):
    step = _step(job, "Soch raha hoon…")
    intent = search_intent(task)
    sources = []
    if intent["needs_search"]:
        _finish(step)
        step = _step(job, "Web pe search kar raha hoon…")
        try:
            from web_search import web_search
            sources = web_search(clean_search_query(task),
                                 max_results=6, intent=intent)
        except Exception:
            sources = []
        _finish(step, "done", f"{len(sources)} sources mile" if sources else "Sources nahi mile")
        step = _step(job, "Jawab bana raha hoon…")
    src_text = ""
    if sources:
        src_text = "\n\nWeb sources:\n" + "\n".join(
            f"- {s.get('title', '')} ({s.get('source', '')}): {s.get('snippet', '')}"
            for s in sources[:5])
    text, used = _brain_text(
        brain,
        f"Task: {task}{src_text}\n\nPoora jawab do, usi bhasha me jis me "
        "task hai (Hindi/Hinglish/English). Sources hon to unhi par based "
        "raho, facts invent mat karo.",
        max_tokens=1600)
    _finish(step)
    if not text and sources:
        lines = [f"• {s.get('title', '')} ({s.get('source', '')})\n"
                 f"  {(s.get('snippet') or '')[:280]}" for s in sources[:4]]
        text = "Web sources se ye mila:\n\n" + "\n\n".join(lines)
    if not text:
        raise ValueError("Brain abhi jawab nahi de pa raha — dobara try karo.")
    return {"kind": "general", "answer": text, "sources": sources,
            "model_used": used}
