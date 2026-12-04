"""RAMA — Multi-Agent mode (FreeLLMAPI hub se).

4 AI models milkar ek hi task karte hain — code, video ya chat.
Saare model calls FreeLLMAPI server (OpenAI-compatible /v1) se hote hain,
user ki apni unified API key se. Key:
- kabhi code/files/DB me save NAHI hoti,
- sirf us ek request/job ke liye memory me rehti hai,
- job khatam hote hi bhool jayi jati hai (job record me key kabhi nahi rakhi jati),
- error messages se bhi hata di jati hai.

Normal RAMA chat (Qwen -> Gemini -> web search) isse bilkul alag hai
aur jaise tha waise hi chalta hai.

Endpoints (prefix /multi-agent):
  GET  /models            -> FreeLLMAPI se live model list (key header me)
  POST /run               -> {mode, task, models?, key, aspect_ratio?, duration?} -> {job_id}
  GET  /job/{job_id}      -> job status + live steps + result
  GET  /video/{job_id}    -> bani hui video (MP4 download/stream)

Job pattern isliye hai kyunki multi-agent run minutes le sakta hai
(video to pakka) — HTTP request timeout se bachne ke liye frontend
job ko poll karta hai, aur har agent ka step live dikhta hai.
"""
import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from typing import List, Optional

router = APIRouter(prefix="/multi-agent", tags=["multi-agent"])

FREELLM_BASE = os.getenv(
    "FREELLMAPI_BASE_URL", "https://freellmapi-2ac5.onrender.com"
).rstrip("/")
VIDEO_MODEL = "cogvideox-flash"  # server pe ek hi video model hai (NovAI)
VIDEO_DIR = os.path.join(tempfile.gettempdir(), "rama_videos")

# Default 4 models — user ke working set se (sab FreeLLMAPI hub se).
# Exact model ID live /v1/models list se resolve hoti hai (neeche _resolve_model);
# list na mile to ye IDs jaise hain waise try hote hain, fail ho to fallback.
DEFAULT_MODELS = [
    "gpt-oss-120b",       # Groq — GPT-OSS 120B
    "qwen/qwen3.8-27b",   # Groq — Qwen3.8-27B
    "deepseek-v4.1-flash",  # DeepSeek V4.1 Flash
    "glm-5.3-flash",      # GLM 5.3 Flash
]
# Gemini is list me NAHI hai — Google Render Singapore server se requests
# block karta hai (400 'User location is not supported'), isliye Gemini
# FreeLLMAPI route se hamesha fail hoga.

CHAT_TIMEOUT = 120   # ek chat call ke liye (seconds)
VIDEO_TIMEOUT = 300  # video generation ke liye (server timeout ~5 min)
MAX_JOBS = 20        # memory me itne jobs rakho, purane hata do

JOBS = {}
JOBS_LOCK = threading.Lock()


# ---------------------------------------------------------------- helpers

def _scrub(text: str, key: str = "") -> str:
    """Error text se key hatao — key kabhi bahar na jaye."""
    s = str(text or "")[:300]
    if key:
        s = s.replace(key, "***")
    return s


def _clean(text: str) -> str:
    """<think> block aur extra blank lines hatao."""
    if not text:
        return ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _http_json(method: str, url: str, key: str, body=None, timeout: int = 60):
    """FreeLLMAPI ko JSON call karo -> (data_dict_or_None, error_str_or_None)."""
    headers = {
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
        "User-Agent": "RAMA/1.0",
    }
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            try:
                return json.loads(raw.decode()), None
            except Exception:
                return {"_raw": raw}, None
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode()[:400]
        except Exception:
            detail = ""
        msg = "HTTP %d" % e.code
        try:
            j = json.loads(detail)
            err = j.get("error")
            if isinstance(err, dict):
                msg = err.get("message") or msg
            elif isinstance(err, str):
                msg = err
        except Exception:
            if detail:
                msg = detail[:200]
        if e.code in (401, 403):
            msg = "Key galat hai ya expire ho gayi — RAMA Settings me nayi unified key daalo. (" + msg + ")"
        return None, _scrub(msg, key)
    except Exception as e:
        return None, _scrub(str(e), key)


def _list_model_ids(key: str):
    """Live model list -> (ids_list_or_None, error_or_None)."""
    data, err = _http_json("GET", FREELLM_BASE + "/v1/models", key, timeout=30)
    if err:
        return None, err
    items = []
    if isinstance(data, dict):
        items = data.get("data") or []
    if not isinstance(items, list):
        return None, "Model list samajh nahi aayi."
    ids = [str(m.get("id", "")) for m in items if isinstance(m, dict) and m.get("id")]
    return ids, None


def _resolve_model(want: str, available):
    """Manga hua model ID live list se milao — exact, phir substring, phir last part."""
    if not available:
        return want
    if want in available:
        return want
    low = want.lower()
    for mid in available:
        if low in mid.lower() or mid.lower() in low:
            return mid
    tail = want.split("/")[-1].lower()
    for mid in available:
        if tail and tail in mid.lower():
            return mid
    return want


def _chat_once(key: str, model: str, messages, max_tokens: int = 1500, temperature: float = 0.7):
    """Ek chat call -> (text_or_None, error_or_None)."""
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    data, err = _http_json(
        "POST", FREELLM_BASE + "/v1/chat/completions", key, body, timeout=CHAT_TIMEOUT
    )
    if err:
        return None, err
    try:
        text = (data["choices"][0]["message"]["content"] or "").strip()
    except Exception:
        text = ""
    if not text:
        return None, "Model ne khaali jawab diya."
    return _clean(text), None


def _chat_with_fallback(key: str, models, messages, max_tokens: int = 1500, temperature: float = 0.7):
    """Models ek ke baad ek try karo — jo pehle chale wahi. Returns (text, model_used, note)."""
    last_err = "koi model try nahi hua"
    for i, model in enumerate(models):
        text, err = _chat_once(key, model, messages, max_tokens, temperature)
        if text:
            note = ""
            if i > 0:
                note = "%s fail hua, %s se kaam hua" % (models[0], model)
            return text, model, note
        last_err = err or "fail"
    return None, None, last_err


# ---------------------------------------------------------------- jobs

class RunRequest(BaseModel):
    mode: str  # "code" | "chat" | "video"
    task: str
    models: Optional[List[str]] = None
    key: str = ""
    aspect_ratio: str = "16:9"
    duration: str = "auto"  # "auto" | "5" | "10"


def _prune_jobs():
    """Purane jobs hatao (video file ke saath)."""
    with JOBS_LOCK:
        if len(JOBS) <= MAX_JOBS:
            return
        old = sorted(JOBS.values(), key=lambda j: j.get("created", 0))[: len(JOBS) - MAX_JOBS]
        for job in old:
            JOBS.pop(job["job_id"], None)
            try:
                path = os.path.join(VIDEO_DIR, job["job_id"] + ".mp4")
                if os.path.exists(path):
                    os.remove(path)
            except Exception:
                pass


def _step(job, agent: str, model: str = ""):
    """Naya step banao (status running) aur job me jodo."""
    step = {"agent": agent, "model": model, "status": "running", "text": "", "note": ""}
    with JOBS_LOCK:
        job["steps"].append(step)
    return step


def _finish_step(step, text: str = "", status: str = "done", note: str = ""):
    step["status"] = status
    if text:
        step["text"] = text
    if note:
        step["note"] = note


def _set_job(job, status: str, result=None, error: str = ""):
    with JOBS_LOCK:
        job["status"] = status
        if result is not None:
            job["result"] = result
        if error:
            job["error"] = error


# ---------------------------------------------------------------- chat mode

def _run_chat(job, models, key):
    """4 models ek hi sawal ka jawab alag-alag dete hain, phir Synthesizer
    best parts milakar ek final jawab banata hai."""
    task = job["task"]
    answers = [None] * len(models)

    def ask(i, model):
        return i, _chat_once(
            key,
            model,
            [
                {"role": "system", "content": "You are one of 4 AI agents answering the same question independently. Answer helpfully and accurately in the same language as the question. Do not invent facts."},
                {"role": "user", "content": task},
            ],
            max_tokens=1200,
        )

    steps = []
    for m in models:
        steps.append(_step(job, "Agent: " + m, m))

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(ask, i, m) for i, m in enumerate(models)]
        for fut in as_completed(futs):
            i, (text, err) = fut.result()
            answers[i] = {"model": models[i], "text": text or "", "error": err or ""}
            if text:
                _finish_step(steps[i], text, "done")
            else:
                _finish_step(steps[i], "", "failed", err or "fail")

    good = [a for a in answers if a["text"]]
    if not good:
        _set_job(job, "error", error="Charon models fail ho gaye: " + (answers[0]["error"] if answers else "pata nahi"))
        return

    # Synthesizer — pehla successful model hi combine karega
    synth_model = good[0]["model"]
    synth_step = _step(job, "Synthesizer — final jawab", synth_model)
    combined = "\n\n".join(
        "--- %s ---\n%s" % (a["model"], a["text"]) for a in good
    )
    synth_text, synth_err = _chat_once(
        key,
        synth_model,
        [
            {"role": "system", "content": "You are the SYNTHESIZER agent. Below are answers from several AI models to the same question. Combine the best, most accurate parts into ONE final answer in the same language as the question. Do not invent facts. Keep it clear and complete."},
            {"role": "user", "content": "Question: %s\n\nAnswers:\n%s\n\nGive ONE combined final answer." % (task, combined)},
        ],
        max_tokens=1500,
    )
    if synth_text:
        _finish_step(synth_step, synth_text, "done")
        final = synth_text
    else:
        _finish_step(synth_step, "", "failed", synth_err or "fail")
        # Synthesizer fail ho to bhi kaam kharab nahi — sabse pehle achhe jawab ko final banao
        final = good[0]["text"]

    contrib = ", ".join(a["model"] for a in good)
    _set_job(job, "done", result={
        "final": final,
        "answers": answers,
        "contributions": "Jawab in models ne diye: %s. Final jawab %s ne milakar banaya." % (contrib, synth_model if synth_text else good[0]["model"] + " (synthesizer fail hua, iska jawab hi final hai)"),
    })


# ---------------------------------------------------------------- code mode

def _extract_code(text: str) -> str:
    """Fenced code block ho to sabse bada block nikalo, warna poora text."""
    blocks = re.findall(r"```(?:\w+)?\n(.*?)```", text, flags=re.S)
    if blocks:
        return max(blocks, key=len).strip()
    return text.strip()


def _run_code(job, models, key):
    """Planner -> Coder -> Reviewer -> Tester (sequence, har step pe fallback)."""
    task = job["task"]

    # 1. Planner — task ko steps me todo
    step = _step(job, "Planner — task ko steps me todna", models[0])
    plan, used, note = _chat_with_fallback(
        key, models,
        [
            {"role": "system", "content": "You are the PLANNER agent in a 4-agent coding team. Break the user's coding task into clear, small steps. Output only the plan as a numbered list. Do not write code yet."},
            {"role": "user", "content": task},
        ],
        max_tokens=1000,
    )
    if not plan:
        _finish_step(step, "", "failed", note)
        _set_job(job, "error", error="Planner fail ho gaya: " + note)
        return
    _finish_step(step, plan, "done", note)
    step["model"] = used

    # 2. Coder — plan se poora code likho
    step = _step(job, "Coder — code likhna", models[1] if len(models) > 1 else models[0])
    code_text, used, note = _chat_with_fallback(
        key, models,
        [
            {"role": "system", "content": "You are the CODER agent in a 4-agent coding team. Write the COMPLETE working code for the task, following the plan below. Output ONLY the code in one fenced code block, no extra explanation."},
            {"role": "user", "content": "Task: %s\n\nPlan:\n%s" % (task, plan)},
        ],
        max_tokens=3000,
    )
    if not code_text:
        _finish_step(step, "", "failed", note)
        _set_job(job, "error", error="Coder fail ho gaya: " + note)
        return
    code = _extract_code(code_text)
    _finish_step(step, code_text, "done", note)
    step["model"] = used

    # 3. Reviewer — check karo, bugs sudharo, poora sudhra code do
    step = _step(job, "Reviewer — check + sudhaar", models[2] if len(models) > 2 else models[0])
    reviewed_text, used, note = _chat_with_fallback(
        key, models,
        [
            {"role": "system", "content": "You are the REVIEWER agent in a 4-agent coding team. Check the code below for bugs, edge cases and errors. Fix everything and output the FULL corrected code in one fenced code block. If there are no bugs, output the same code. No extra explanation outside the code block."},
            {"role": "user", "content": "Task: %s\n\nCode:\n%s" % (task, code)},
        ],
        max_tokens=3000,
    )
    if not reviewed_text:
        _finish_step(step, "", "failed", note)
        # Reviewer fail ho to coder ka code hi final — kaam rukega nahi
        reviewed_text = code_text
        _finish_step(step, code_text, "done", "Reviewer fail hua (" + note + ") — Coder ka code hi final hai.")
        final_code = code
    else:
        _finish_step(step, reviewed_text, "done", note)
        final_code = _extract_code(reviewed_text)
    step["model"] = used

    # 4. Tester — verify karo, verdict do (code run nahi karta, honestly batata hai)
    step = _step(job, "Tester — verify + verdict", models[3] if len(models) > 3 else models[0])
    verdict, used, note = _chat_with_fallback(
        key, models,
        [
            {"role": "system", "content": "You are the TESTER agent in a 4-agent coding team. Verify the code below by careful mental execution: list what you checked, any remaining issues, and a final verdict line starting with either PASS or NEEDS FIX. Be honest — you cannot run the code, so never claim you ran it."},
            {"role": "user", "content": "Task: %s\n\nCode:\n%s" % (task, final_code)},
        ],
        max_tokens=1200,
    )
    if verdict:
        _finish_step(step, verdict, "done", note)
    else:
        _finish_step(step, "", "failed", note)
        verdict = "Tester chal nahi paya — code ko khud check karke chalao."
    step["model"] = used

    _set_job(job, "done", result={
        "plan": plan,
        "code": final_code,
        "verdict": verdict,
    })


# ---------------------------------------------------------------- video mode

def _run_video(job, models, key, aspect_ratio, duration):
    """Prompt-writer -> CogVideoX Flash generation -> Caption/title writer."""
    task = job["task"]

    # 1. Prompt-writer — idea ko detailed video prompt banao
    step = _step(job, "Prompt Writer — video prompt likhna", models[0])
    refined, used, note = _chat_with_fallback(
        key, models,
        [
            {"role": "system", "content": "You are the PROMPT WRITER agent for video generation. Rewrite the user's idea into ONE detailed, vivid video prompt (subject, action, setting, camera, lighting, style). Keep it under 60 words. Output only the prompt."},
            {"role": "user", "content": task},
        ],
        max_tokens=400,
    )
    if not refined:
        _finish_step(step, "", "failed", note)
        _set_job(job, "error", error="Prompt Writer fail ho gaya: " + note)
        return
    _finish_step(step, refined, "done", note)
    step["model"] = used

    # 2. Generator — CogVideoX Flash (server pe ek hi video model)
    step = _step(job, "Generator — video bana raha hai (CogVideoX Flash)", VIDEO_MODEL)
    body = {"prompt": refined, "model": VIDEO_MODEL, "aspect_ratio": aspect_ratio}
    if duration in ("5", "10"):
        body["duration"] = int(duration)
    os.makedirs(VIDEO_DIR, exist_ok=True)
    out_path = os.path.join(VIDEO_DIR, job["job_id"] + ".mp4")

    headers = {
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
        "User-Agent": "RAMA/1.0",
    }
    req = urllib.request.Request(
        FREELLM_BASE + "/v1/videos/generations",
        data=json.dumps(body).encode(),
        headers=headers,
        method="POST",
    )
    video_err = None
    try:
        with urllib.request.urlopen(req, timeout=VIDEO_TIMEOUT) as resp:
            ctype = resp.headers.get("Content-Type", "")
            raw = resp.read()
        if "json" in ctype:
            try:
                j = json.loads(raw.decode())
                err = j.get("error")
                video_err = (err.get("message") if isinstance(err, dict) else str(err))[:300]
            except Exception:
                video_err = "Server ne video ki jagah error bheja."
        elif not raw:
            video_err = "Server ne khaali video bheji."
        else:
            with open(out_path, "wb") as f:
                f.write(raw)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode()[:400]
        except Exception:
            detail = ""
        msg = "HTTP %d" % e.code
        try:
            j = json.loads(detail)
            err = j.get("error")
            msg = (err.get("message") if isinstance(err, dict) else str(err))[:300]
        except Exception:
            if detail:
                msg = detail[:200]
        video_err = _scrub(msg, key)
    except Exception as e:
        video_err = _scrub(str(e), key)

    if video_err:
        _finish_step(step, "", "failed", video_err)
        _set_job(job, "error", error="Video nahi bani: " + video_err)
        return
    _finish_step(step, "Video ban gayi.", "done")

    # 3. Caption/title writer
    step = _step(job, "Caption Writer — title + caption", models[1] if len(models) > 1 else models[0])
    caption, used, note = _chat_with_fallback(
        key, models,
        [
            {"role": "system", "content": "You are the CAPTION agent. Write a short catchy title (one line), a 1-2 line caption, and 5 viral hashtags for this video. Output title, then caption, then hashtags."},
            {"role": "user", "content": "Video idea: %s\n\nVideo prompt used: %s" % (task, refined)},
        ],
        max_tokens=500,
    )
    if caption:
        _finish_step(step, caption, "done", note)
    else:
        _finish_step(step, "", "failed", note)
        caption = "Caption nahi ban paya — video phir bhi taiyar hai."
    step["model"] = used

    _set_job(job, "done", result={
        "video_url": "/multi-agent/video/" + job["job_id"],
        "prompt_used": refined,
        "caption": caption,
    })


# ---------------------------------------------------------------- runner

def _run_job(job, models, key, aspect_ratio, duration):
    """Background thread — mode ke hisaab se pipeline chalao. Key yahan
    sirf local variable hai; job record me kabhi save nahi hoti."""
    try:
        # Live list se model IDs resolve karo (galat ID ho to sahi wala mile)
        available, _err = _list_model_ids(key)
        resolved = [_resolve_model(m, available) for m in models]
        job["models_used"] = resolved
        if job["mode"] == "chat":
            _run_chat(job, resolved, key)
        elif job["mode"] == "code":
            _run_code(job, resolved, key)
        elif job["mode"] == "video":
            _run_video(job, resolved, key, aspect_ratio, duration)
        else:
            _set_job(job, "error", error="Galat mode.")
    except Exception as e:
        _set_job(job, "error", error="Multi-agent run ruk gaya: " + _scrub(str(e), key))
    finally:
        # Key ko memory se bhool jao — job khatam, key khatam
        with JOBS_LOCK:
            job.pop("key", None)


# ---------------------------------------------------------------- endpoints

@router.get("/models")
def list_models(x_freellm_key: str = Header(default="")):
    """FreeLLMAPI se live model list. Key header me aati hai, kahin save nahi hoti."""
    key = (x_freellm_key or "").strip()
    if not key:
        raise HTTPException(
            status_code=400,
            detail="FreeLLMAPI key nahi set hai — RAMA Settings me apni unified key daalo.",
        )
    data, err = _http_json("GET", FREELLM_BASE + "/v1/models", key, timeout=30)
    if err:
        if "Key galat" in err:
            raise HTTPException(status_code=401, detail=err)
        raise HTTPException(status_code=502, detail="Model list nahi mili: " + err)
    items = []
    if isinstance(data, dict):
        items = data.get("data") or []
    models = [
        {"id": str(m.get("id", "")), "owned_by": str(m.get("owned_by") or "")}
        for m in items
        if isinstance(m, dict) and m.get("id")
    ]
    return {"models": models}


@router.post("/run")
def start_run(req: RunRequest):
    """Multi-agent run shuru karo — turant {job_id} milta hai, kaam background me."""
    mode = (req.mode or "").lower()
    if mode not in ("code", "chat", "video"):
        raise HTTPException(status_code=400, detail="Mode code, chat ya video hona chahiye.")
    task = (req.task or "").strip()
    if not task:
        raise HTTPException(status_code=400, detail="Task khali hai — pehle likho kya karwana hai.")
    if len(task) > 2000:
        task = task[:2000]
    key = (req.key or "").strip()
    if not key:
        raise HTTPException(
            status_code=400,
            detail="FreeLLMAPI key nahi set hai — RAMA Settings me apni unified key daalo.",
        )
    models = [str(m).strip() for m in (req.models or []) if str(m).strip()][:4]
    if not models:
        models = list(DEFAULT_MODELS)
    while len(models) < 4:
        models.append(DEFAULT_MODELS[len(models) % len(DEFAULT_MODELS)])
    aspect = req.aspect_ratio if req.aspect_ratio in ("16:9", "9:16") else "16:9"
    duration = req.duration if req.duration in ("auto", "5", "10") else "auto"

    _prune_jobs()
    job_id = uuid.uuid4().hex[:12]
    job = {
        "job_id": job_id,
        "mode": mode,
        "task": task,
        "status": "running",
        "steps": [],
        "result": None,
        "error": None,
        "models_used": models,
        "created": time.time(),
    }
    with JOBS_LOCK:
        JOBS[job_id] = job
    t = threading.Thread(
        target=_run_job, args=(job, models, key, aspect, duration), daemon=True
    )
    t.start()
    return {"job_id": job_id}


@router.get("/job/{job_id}")
def get_job(job_id: str):
    """Job ki live status — steps + result. Key isme kabhi nahi hoti."""
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job nahi mila.")
        return {
            "job_id": job["job_id"],
            "mode": job["mode"],
            "task": job["task"],
            "status": job["status"],
            "steps": list(job["steps"]),
            "result": job["result"],
            "error": job["error"],
            "models_used": job.get("models_used", []),
            "elapsed": int(time.time() - job.get("created", time.time())),
        }


@router.get("/video/{job_id}")
def get_video(job_id: str):
    """Bani hui video download/stream karo."""
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Video nahi mili.")
    if job.get("status") != "done":
        raise HTTPException(status_code=409, detail="Video abhi ban rahi hai.")
    path = os.path.join(VIDEO_DIR, job_id + ".mp4")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Video file nahi mili.")
    return FileResponse(path, media_type="video/mp4", filename="rama-video-%s.mp4" % job_id)
