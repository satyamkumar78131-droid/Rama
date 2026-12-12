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
import hashlib
import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from typing import List, Optional

from security import get_api_key, get_freellm_key, get_groq_token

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

CHAT_TIMEOUT = 60    # ek chat call ke liye (seconds) — slow agent ka zyada wait nahi
CHAT_GATHER_SECONDS = 75  # parallel gather ki deadline — iske baad jo jawab mile usi se final
FAST_SWITCH_SECONDS = 3.0  # har model ko 1-3s — 3s me jawab na aaye to alternate fire (race)
SYNTH_TIMEOUT = 60   # synthesizer call ke liye (seconds)
MAX_ALTERNATES = 2   # ek slot pe fail hone par kitne alternate models try karein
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



# Model list / provider health cache — har request pe sleeping FreeLLMAPI
# server ko jagana slow tha (picker/run hang hota tha). 2 minute cache:
# key ka sirf hash rakha jata hai, key khud kabhi nahi.
_LIST_CACHE = {}
_LIST_CACHE_LOCK = threading.Lock()
_LIST_CACHE_TTL = 120


def _key_hash(key: str) -> str:
    return hashlib.sha256((key or "").encode()).hexdigest()[:16]


def _cache_get(bucket: str, key: str):
    with _LIST_CACHE_LOCK:
        hit = _LIST_CACHE.get((bucket, _key_hash(key)))
        if hit and time.time() - hit[0] < _LIST_CACHE_TTL:
            return hit[1]
    return None


def _cache_put(bucket: str, key: str, value):
    with _LIST_CACHE_LOCK:
        if len(_LIST_CACHE) > 64:
            _LIST_CACHE.clear()
        _LIST_CACHE[(bucket, _key_hash(key))] = (time.time(), value)


def _is_auth_error(err) -> bool:
    """401/403 — key galat/purani. Retry se kuch nahi hoga, key badalni hai."""
    s = str(err or "")
    return "Key galat" in s or "401" in s or "403" in s


def _is_sleep_error(err) -> bool:
    """Server so raha hai / jag raha hai — thoda ruk ke retry kaam karega."""
    s = str(err or "").lower()
    return any(w in s for w in ("timed out", "timeout", "502", "503", "504",
                                "connection", "temporarily", "eof occurred",
                                "remote end closed", "name or service"))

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


def _list_model_items(key: str, timeout: int = 30):
    """Live model list -> (items_list_or_None, error_or_None).
    items = /v1/models ke raw dicts (id, owned_by, type, ...).
    timeout: request path pe chhota (30s), background job me bada (75s) —
    sota hua FreeLLMAPI server ~50s me jaagta hai."""
    cached = _cache_get("models", key)
    if cached is not None:
        return cached, None
    data, err = _http_json("GET", FREELLM_BASE + "/v1/models", key, timeout=timeout)
    if err:
        return None, err
    items = []
    if isinstance(data, dict):
        items = data.get("data") or []
    if not isinstance(items, list):
        return None, "Model list samajh nahi aayi."
    _cache_put("models", key, items)
    return items, None


def _list_model_items_warm(key: str, on_status=None):
    """Model list — sote hue server ko jagakar lao (background job ke liye).

    Render free server pehli call pe ~50s leta hai; 30s timeout pehle hi
    haar jata tha, isliye dead default models chalte the aur video ka
    Prompt Writer 'No provider key' se fail hota tha. 75s timeout + ek
    retry — server jaag jaye to list mil jati hai.
    Returns (items_or_None, error_or_None)."""
    items, err = _list_model_items(key, timeout=60)
    if items is not None:
        return items, None
    if _is_auth_error(err):
        # Key galat/purani hai — server jagane se kuch nahi hoga,
        # turant saaf error do (pehle ye bhi 2x75s hang karta tha).
        return None, err
    if on_status:
        try:
            on_status("Server so raha tha — jag raha hai, dobara try kar raha hoon…")
        except Exception:
            pass
    time.sleep(5)
    items, err = _list_model_items(key, timeout=75)
    return items, err


def _list_model_ids(key: str):
    """Live model list -> (ids_list_or_None, error_or_None). (Abhi use nahi hota;
    _run_job seedha _list_model_items use karta hai taaki ek hi fetch kaafi ho.)"""
    items, err = _list_model_items(key)
    if err:
        return None, err
    ids = [str(m.get("id", "")) for m in items if isinstance(m, dict) and m.get("id")]
    return ids, None


# ---------------------------------------------------------------- health filter
# Sirf wahi models RAMA me dikhte hain jo user ki API keys se ACTUALLY chalte
# hain. Health ka source: FreeLLMAPI ka GET /v1/providers (unified-key auth) —
# har platform ka live status deta hai: healthy | rate_limited | invalid |
# unknown. Sirf 'healthy' kaam karta hai:
#   rate_limited = key paused hai (jaise Groq 24h) — pause khatm hote hi
#                  agle live check me wapas aa jata hai.
#   invalid      = key galat / region-blocked (jaise Gemini Singapore se).
#   unknown      = kabhi validate nahi hua / error — Gemini ki key bhi
#                  'unknown' hai aur nahi chalti, isliye unknown bhi bahar.
# Keyless platforms (server ke startup log se: aihorde, aisense, halx,
# keenable, kilo, ovh, parallel) ko koi key nahi chahiye — inke models
# hamesha working hote hain (jaise kilo-auto/free live chal raha tha).
# Retired models (410 / 'end of life') runtime pe blocklist me jate hain.
# 'auto' / 'freellmapi' wale virtual router models agent slots me nahi aate —
# wo asli model nahi, router hain; wo sirf tab working hote jab koi
# provider healthy ho, isliye unhe list se bahar rakha gaya hai.

KEYLESS_PLATFORMS = {"aihorde", "aisense", "halx", "keenable", "kilo", "ovh", "parallel"}
_BLOCKED_MODELS = {}  # model_id -> expiry epoch (retired / 410 models, 24h)
ROUTER_MODEL_IDS = {"auto", "fusion"}  # virtual router — asli model nahi, slow bhi
_MODEL_LATENCY = {}  # norm model id -> last good latency ms (fast switch ke liye)


def _norm_model_id(mid: str) -> str:
    """'anthropic/claude-opus-4-5' aur 'claude-opus-4-5' EK hi model hain.

    FreeLLMAPI kabhi prefix ke saath id deta hai, kabhi bina — bina
    normalize kiye wahi model do baar try ho jata hai (pehle fail, phir
    wahi se jawab — 'X fail hua → X se jawab mila'). Har comparison
    isi norm id se hoti hai.
    """
    s = str(mid or "").strip().lower()
    if "/" in s:
        s = s.split("/")[-1]
    return s


def _norm_platform(s) -> str:
    """'Google AI Studio' -> 'googleaistudio', 'NVIDIA NIM' -> 'nvidanim'."""
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _get_provider_health(key: str, timeout: int = 30):
    """GET /v1/providers -> ({norm_platform_or_name: status}, error_or_None).
    Live health — har call pe fresh, taaki recover hua model wapas aa jaye."""
    cached = _cache_get("health", key)
    if cached is not None:
        return cached, None
    data, err = _http_json("GET", FREELLM_BASE + "/v1/providers", key, timeout=timeout)
    if err:
        return None, err
    health = {}
    try:
        for p in (data.get("providers") or []):
            if not isinstance(p, dict):
                continue
            status = str(p.get("status") or "").lower()
            for field in ("platform", "name"):
                norm = _norm_platform(p.get(field))
                if norm:
                    health.setdefault(norm, status)
    except Exception:
        return None, "Provider health samajh nahi aayi."
    _cache_put("health", key, health)
    return health, None


def _model_candidates(model_id: str, owned_by: str):
    """Dono pehchan: owned_by aur id ka prefix.
    Video wale models me owned_by vendor bhi ho sakta hai (jaise 'Qwen')
    aur id ka prefix provider (jaise 'ovh') — isliye dono check karte hain."""
    cands = []
    for cand in (owned_by, (model_id or "").split("/")[0]):
        norm = _norm_platform(cand)
        if norm and norm not in cands:
            cands.append(norm)
    return cands


def _matches_keyless(plat: str) -> bool:
    """Keyless platform: exact ya prefix (jaise 'kiloauto' -> 'kilo')."""
    for kp in KEYLESS_PLATFORMS:
        if plat == kp or plat.startswith(kp) or kp.startswith(plat):
            return True
    return False


def _is_working(model_id: str, owned_by: str, health, now: float):
    """(working_bool, reason_str). reason sirf hidden-count ke liye."""
    if not model_id:
        return False, "unknown_platform"
    # Retired / 410 models — runtime blocklist
    exp = _BLOCKED_MODELS.get(model_id)
    if exp and exp > now:
        return False, "retired"
    if exp:
        _BLOCKED_MODELS.pop(model_id, None)
    # Virtual router models ('auto', 'fusion' — owned_by freellmapi ya id se):
    # asli model nahi hain, agent slots me nahi aane chahiye. Fusion slow bhi
    # hai (15s+), isliye id se bhi bahar — owned_by kuch bhi ho.
    if _norm_platform(owned_by) == "freellmapi" or _norm_model_id(model_id) in ROUTER_MODEL_IDS:
        return False, "router_model"
    plat_cands = _model_candidates(model_id, owned_by)
    if not plat_cands:
        return False, "unknown_platform"
    # Pehle keyless: video wale models (ovh/kilo/aihorde) bina key ke chalte hain.
    for plat in plat_cands:
        if _matches_keyless(plat):
            return True, ""
    # Phir keyed: kisi bhi candidate ka platform healthy ho to chalega.
    for plat in plat_cands:
        if health.get(plat) == "healthy":
            return True, ""
    for plat in plat_cands:
        status = health.get(plat)
        if status == "rate_limited":
            return False, "paused"
        if status in ("invalid", "unknown"):
            return False, "invalid"
    # Platform /v1/providers me hai hi nahi = uske liye koi enabled key nahi
    return False, "no_key"


def _list_working_models(key: str, items=None, timeout: int = 30):
    """(working_items_or_None, info_dict, error_or_None).
    working_items = sirf wahi models jo abhi user ki keys se chalte hain.
    info = {filtered, total, hidden, hidden_by_reason}.
    items pehle se mile hon to dobara fetch nahi hota (ek hi job me
    /v1/models do baar call karna bekaar hai — sleepy server pe slow hota hai).
    Agar /v1/providers na mile (purana server / network) to unfiltered list
    wapas milti hai aur filtered=False — frontend ko pata chal jata hai.
    Key galat ho (401/403) to error propagate hota hai, silent fallback nahi."""
    if items is None:
        items, err = _list_model_items(key, timeout=timeout)
        if err:
            return None, {}, err
    total = len(items)
    health, herr = _get_provider_health(key, timeout=timeout)
    if herr:
        if _is_auth_error(herr):
            return None, {}, herr
        # Providers endpoint nahi mila — bina filter ke list do (honest flag)
        return items, {"filtered": False, "total": total, "hidden": 0,
                       "hidden_by_reason": {}, "reason": herr}, None
    now = time.time()
    working = []
    hidden_by_reason = {}
    for m in items:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        ok, reason = _is_working(str(m["id"]), str(m.get("owned_by") or ""), health, now)
        if ok:
            working.append(m)
        else:
            hidden_by_reason[reason] = hidden_by_reason.get(reason, 0) + 1
    return working, {"filtered": True, "total": total,
                     "hidden": total - len(working),
                     "hidden_by_reason": hidden_by_reason}, None


def _resolve_working_models(key: str, models):
    """Run se pehle mange hue models ko live working list se milao.

    Frontend ke saved/default slots purane ho sakte hain (jaise keyed models
    jab server pe unki provider keys nahi hain) — aise dead slots ko working
    models se badlo, taaki planner pehle hi step pe fail na ho.
    Working list na mile to original models hi rakho — run ka error phir
    asli wajah batayega.
    """
    working, _info, err = _list_working_models(key)
    if err or not working:
        return models
    working_ids = [str(m.get("id")) for m in working if m.get("id")]
    if not working_ids:
        return models
    # Norm id -> canonical id: 'anthropic/claude-opus-4-5' aur
    # 'claude-opus-4-5' ek hi model — do baar try na ho.
    canon = {}
    for w in working_ids:
        canon.setdefault(_norm_model_id(w), w)
    out = [None] * len(models)
    used = set()
    # Pass 1: jo manga hua model chal raha hai, wahi apni jagah rakho.
    for i, want in enumerate(models):
        resolved = _resolve_model(want, working_ids)
        nid = _norm_model_id(resolved)
        if nid in canon and nid not in used:
            out[i] = canon[nid]
            used.add(nid)
    # Pass 2: baaki dead slots ko unused working models se bharo.
    spare = [w for w in working_ids if _norm_model_id(w) not in used]
    for i, want in enumerate(models):
        if out[i] is None:
            if spare:
                out[i] = spare.pop(0)
                used.add(_norm_model_id(out[i]))
            else:
                out[i] = want
    return out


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


def _chat_once(key: str, model: str, messages, max_tokens: int = 1500, temperature: float = 0.7, timeout: int = None):
    """Ek chat call -> (text_or_None, error_or_None, latency_ms)."""
    t0 = time.monotonic()
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    data, err = _http_json(
        "POST", FREELLM_BASE + "/v1/chat/completions", key, body,
        timeout=timeout or CHAT_TIMEOUT,
    )
    ms = int((time.monotonic() - t0) * 1000)
    if err:
        # Retired / end-of-life model — 24h ke liye blocklist me daalo,
        # taaki ye model dobara list ya auto-switch me na aaye.
        low = err.lower()
        if "retir" in low or "end of life" in low or "410" in low:
            _BLOCKED_MODELS[model] = time.time() + 24 * 3600
        return None, err, ms
    try:
        text = (data["choices"][0]["message"]["content"] or "").strip()
    except Exception:
        text = ""
    if not text:
        return None, "Model ne khaali jawab diya.", ms
    # Fast switch ke liye yaad rakho: ye model kitne fast tha.
    _MODEL_LATENCY[_norm_model_id(model)] = ms
    return _clean(text), None, ms


def _chat_with_fallback(key: str, models, messages, max_tokens: int = 1500, temperature: float = 0.7):
    """Models ek ke baad ek try karo — jo pehle chale wahi.
    Returns (text, model_used, note, latency_ms).
    Fail hone par agla model AUTOMATICALLY switch hota hai (auto-switch).
    Wahi model do id se (prefix ke saath/bina) do baar try nahi hota."""
    seen = set()
    uniq = []
    for m in models:
        nid = _norm_model_id(m)
        if nid not in seen:
            seen.add(nid)
            uniq.append(m)
    models = uniq
    last_err = "koi model try nahi hua"
    last_ms = 0
    for i, model in enumerate(models):
        text, err, ms = _chat_once(key, model, messages, max_tokens, temperature)
        last_ms = ms
        if text:
            note = ""
            if i > 0:
                note = "%s fail hua, %s se kaam hua" % (models[0], model)
            return text, model, note, ms
        last_err = err or "fail"
    return None, None, last_err, last_ms


# ---------------------------------------------------------------- jobs

class RunRequest(BaseModel):
    mode: str  # "code" | "chat" | "video" | "group"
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
    step = {"agent": agent, "model": model, "status": "running", "text": "", "note": "", "latency_ms": None}
    with JOBS_LOCK:
        job["steps"].append(step)
    return step


def _finish_step(step, text: str = "", status: str = "done", note: str = "", latency_ms=None):
    step["status"] = status
    if text:
        step["text"] = text
    if note:
        step["note"] = note
    if latency_ms is not None:
        step["latency_ms"] = latency_ms


def _set_job(job, status: str, result=None, error: str = ""):
    with JOBS_LOCK:
        job["status"] = status
        if result is not None:
            job["result"] = result
        if error:
            job["error"] = error


# ---------------------------------------------------------------- chat mode

def _run_chat(job, models, key, available=None, working_ids=None):
    """4 models ek hi sawal ka jawab PARALLEL dete hain, phir Synthesizer
    best parts milakar EK final jawab banata hai.

    ULTRA FAST rules:
    - 4 calls ek saath (ThreadPool) — kabhi sequential nahi.
    - 1-3s FAST SWITCH (race): har slot ko 3 second — 3s me jawab na aaye to
      alternate model turant fire hota hai; pehla call bhi chalta rehta hai,
      jo pehle jawab de wahi slot ka jawab. Slow model ka wait nahi.
    - Gather ki deadline (CHAT_GATHER_SECONDS) — slow agent ka wait nahi;
      deadline ke baad jo jawab mile unhi se final banta hai.
    - AUTO-SWITCH: koi model fail ho (no key / paused / error / timeout)
      to us slot pe live /v1/models list se dusra model AUTOMATICALLY
      try hota hai (max MAX_ALTERNATES). Slot khaali nahi chhoda jata.
    - Failed agents final ko block NAHI karte — jo chale unse final banta hai.
    - Sirf 1 jawab mile to synthesizer ka extra call nahi — wahi final hai.
    - JUDGE: sabse ACCURATE jawab jeetta hai (speed se nahi) — judge ko
      model ke naam nahi dikhte (A/B/C/D), jeetne wala jawab VERBATIM final.
    Har answer ke saath real latency_ms milti hai."""
    task = job["task"]
    t_start = time.monotonic()
    deadline = t_start + CHAT_GATHER_SECONDS

    # Alternate pool: SIRF working models (live health se) — failed slot pe
    # sirf aisa model switch hota hai jo user ki keys se ACTUALLY chalta hai.
    # working_ids na mile to live list (purana behaviour).
    pool = []
    source = working_ids if working_ids else available
    if source:
        assigned = {_norm_model_id(m) for m in models}
        seen = set()
        for mid in source:
            nid = _norm_model_id(mid)
            # Slot wala model (kisi bhi id se) dobara pool me nahi — wahi
            # model do baar try hona hi 'X fail hua → X se jawab mila' tha.
            if nid in assigned or nid in seen:
                continue
            seen.add(nid)
            # Virtual router ('auto'/'fusion') pool me nahi — ye asli model
            # nahi, router aksar Sonnet ko chun leta hai, isliye final
            # hamesha Sonnet jaisa lagta tha.
            if nid in ROUTER_MODEL_IDS:
                continue
            low = mid.lower()
            if "gemini" in low or "google" in low:
                continue
            pool.append(mid)
        # FAST SWITCH: pehle wo alternate jo pehle sabse fast jawab de chuka
        # hai — fail hote hi slow model ka wait nahi, fast model pe switch.
        pool.sort(key=lambda m: _MODEL_LATENCY.get(_norm_model_id(m), 10 ** 9))
    failed_models = set()

    def next_alternate():
        while pool:
            cand = pool.pop(0)
            if cand not in failed_models:
                return cand
        return None

    def ask(slot, model):
        text, err, ms = _chat_once(
            key,
            model,
            [
                {"role": "system", "content": "You are one of 4 AI agents answering the same question independently. Answer helpfully and accurately in the same language as the question. Do not invent facts."},
                {"role": "user", "content": task},
            ],
            max_tokens=1200,
        )
        return slot, model, text, err, ms

    answers = [None] * len(models)
    steps = []
    for m in models:
        steps.append(_step(job, "Agent: " + m, m))

    def mark_failed_slot(i, err, ms):
        answers[i] = {"model": models[i], "used_model": None, "text": "", "error": err or "fail", "latency_ms": ms, "switched_from": None}
        _finish_step(steps[i], "", "failed", err or "fail", ms)

    # NOTE: `with ThreadPoolExecutor` yahan NAHI — uska exit slow stragglers
    # ka wait karta hai aur deadline bekaar ho jati. Explicit shutdown
    # (wait=False) se job deadline pe hi khatam hota hai; bacha hua call
    # background thread me khatam hota hai, job ko rokta nahi.
    ex = ThreadPoolExecutor(max_workers=12)
    submitted_at = {}  # future -> submit time (1s race ke liye)
    raced = set()  # futures jinke liye alternate pehle hi fire ho chuka
    try:
        futs = {}
        for i, m in enumerate(models):
            f = ex.submit(ask, i, m)
            futs[f] = (i, m, 0)
            submitted_at[f] = time.monotonic()
        while futs:
            # Sab slots ko jawab mil gaya — slow bache hue calls ka wait nahi.
            if all(a is not None and a.get("text") for a in answers):
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            # 1s FAST SWITCH (race): jo future 1s se pending hai, us slot pe
            # alternate fire karo — pehla call bhi chalta rehta hai, jo pehle
            # jawab de wahi slot ka jawab. Har future pe sirf ek baar.
            now = time.monotonic()
            for fut, (slot, model, alt_n) in list(futs.items()):
                if fut in raced:
                    continue
                if answers[slot] is not None and answers[slot].get("text"):
                    continue
                if alt_n < MAX_ALTERNATES and now - submitted_at.get(fut, now) >= FAST_SWITCH_SECONDS and now < deadline:
                    alt = next_alternate()
                    if alt:
                        raced.add(fut)
                        steps[slot]["note"] = "%s %ss me jawab nahi diya → %s try kar raha hai" % (model, "%g" % FAST_SWITCH_SECONDS, alt)
                        nf = ex.submit(ask, slot, alt)
                        futs[nf] = (slot, alt, alt_n + 1)
                        submitted_at[nf] = now
            done, _ = wait(set(futs.keys()), timeout=min(remaining, 0.25), return_when=FIRST_COMPLETED)
            if not done:
                continue
            for fut in done:
                slot, model, alt_n = futs.pop(fut)
                submitted_at.pop(fut, None)
                try:
                    _s, _m, text, err, ms = fut.result()
                except Exception as e:
                    text, err, ms = None, _scrub(str(e), key), 0
                # Race: alternate pehle jeet chuka ho to ye slow jawab ignore.
                if answers[slot] is not None and answers[slot].get("text"):
                    continue
                if text:
                    switched = models[slot] if _norm_model_id(model) != _norm_model_id(models[slot]) else None
                    answers[slot] = {"model": models[slot], "used_model": model, "text": text, "error": "", "latency_ms": ms, "switched_from": switched}
                    note = ""
                    if switched:
                        note = "%s fail hua → %s se jawab mila" % (models[slot], model)
                    _finish_step(steps[slot], text, "done", note, ms)
                    steps[slot]["model"] = model
                else:
                    failed_models.add(model)
                    # AUTO-SWITCH: alternate try karo (deadline ke andar, max 2)
                    if alt_n < MAX_ALTERNATES and time.monotonic() < deadline:
                        alt = next_alternate()
                        if alt:
                            steps[slot]["note"] = "%s fail (%s) → %s try kar raha hai" % (
                                model, (err or "fail")[:80], alt)
                            nf = ex.submit(ask, slot, alt)
                            futs[nf] = (slot, alt, alt_n + 1)
                            submitted_at[nf] = time.monotonic()
                            continue
                    mark_failed_slot(slot, err, ms)
        # Deadline khatam ya sab done — bache hue pending ko timeout mark karo
        for fut, (slot, model, alt_n) in list(futs.items()):
            if answers[slot] is None:
                mark_failed_slot(
                    slot,
                    "Slow tha — %ds me jawab nahi aaya" % CHAT_GATHER_SECONDS,
                    int((time.monotonic() - t_start) * 1000),
                )
            try:
                fut.cancel()
            except Exception:
                pass
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    good = [a for a in answers if a and a["text"]]
    if not good:
        _set_job(job, "error", error="Charon models fail ho gaye: " + (answers[0]["error"] if answers and answers[0] else "pata nahi"))
        return

    total_ms = int((time.monotonic() - t_start) * 1000)

    agents_meta = []
    for a in good:
        agents_meta.append({
            "model": a["used_model"],
            "latency_ms": a["latency_ms"],
            "switched_from": a["switched_from"],
        })
    failed_meta = [
        {"model": a["model"], "error": (a["error"] or "fail")[:120]}
        for a in answers if a and not a["text"]
    ]
    contrib = ", ".join(
        ("%s (%d ms%s)" % (a["used_model"], a["latency_ms"],
                           (", %s ki jagah" % a["switched_from"]) if a["switched_from"] else ""))
        for a in good
    )

    # Sirf 1 jawab mila — synthesizer ka extra call mat karo, wahi final hai (fast)
    if len(good) == 1:
        _set_job(job, "done", result={
            "final": good[0]["text"],
            "answers": answers,
            "agents": agents_meta,
            "failed": failed_meta,
            "total_ms": total_ms,
            "contributions": "Jawab: %s · kul %d ms · sirf %s ka jawab mila, wahi final hai." % (
                contrib, total_ms, good[0]["used_model"]),
        })
        return

    # JUDGE — sabse ACCURATE jawab jeetta hai, speed se nahi.
    # Judge ko model ke naam NAHI dikhte (sirf A/B/C/D) — apna jawab
    # pehchan ke chunne ka bias nahi. Jeetne wala jawab VERBATIM final
    # hota hai, dobara likha nahi jata.
    good_sorted = sorted(good, key=lambda a: a["latency_ms"] if a["latency_ms"] is not None else 10 ** 9)
    judge_model = good_sorted[0]["used_model"]
    judge_step = _step(job, "Judge — sabse accurate jawab chun raha hai", judge_model)
    labels = ["A", "B", "C", "D", "E", "F", "G", "H"]
    labelled = "\n\n".join(
        "--- Answer %s ---\n%s" % (labels[i], a["text"]) for i, a in enumerate(good)
    )
    judge_text, judge_err, judge_ms = _chat_once(
        key,
        judge_model,
        [
            {"role": "system", "content": "You are an impartial JUDGE. Below are answers from different AI models to the same question. Score each on factual accuracy, completeness, and clarity. Reply with ONLY JSON, nothing else: {\"best\": \"B\", \"reason\": \"one short sentence\"}. The labels are anonymous — do not guess which model wrote which."},
            {"role": "user", "content": "Question: %s\n\nAnswers:\n%s\n\nWhich answer is the most accurate and complete? Reply ONLY with the JSON." % (task, labelled)},
        ],
        max_tokens=300,
        temperature=0.2,
        timeout=30,
    )
    winner = None
    reason = ""
    if judge_text:
        m = re.search(r'"best"\s*:\s*"([A-H])"', judge_text)
        if m:
            idx = labels.index(m.group(1))
            if idx < len(good):
                winner = good[idx]
        rm = re.search(r'"reason"\s*:\s*"([^"]*)"', judge_text)
        if rm:
            reason = rm.group(1)
    if winner is not None:
        _finish_step(judge_step, judge_text, "done", "", judge_ms)
        final = winner["text"]
        final_note = "Best answer: %s ka jawab%s." % (
            winner["used_model"], (" — " + reason) if reason else "")
    else:
        # Judge fail / parse nahi hua — purana tareeka: fastest model
        # sabke best parts milakar ek final jawab banayega.
        _finish_step(judge_step, "", "failed", judge_err or "parse fail", judge_ms)
        synth_model = judge_model
        synth_step = _step(job, "Synthesizer — ek final jawab", synth_model)
        combined = "\n\n".join(
            "--- %s ---\n%s" % (a["used_model"], a["text"]) for a in good
        )
        synth_text, synth_err, synth_ms = _chat_once(
            key,
            synth_model,
            [
                {"role": "system", "content": "You are the SYNTHESIZER agent. Below are answers from several AI models to the same question. Combine the best, most accurate parts into ONE final answer in the same language as the question. Do not invent facts. Keep it clear and complete."},
                {"role": "user", "content": "Question: %s\n\nAnswers:\n%s\n\nGive ONE combined final answer." % (task, combined)},
            ],
            max_tokens=1500,
            timeout=SYNTH_TIMEOUT,
        )
        if synth_text:
            _finish_step(synth_step, synth_text, "done", "", synth_ms)
            final = synth_text
            final_note = "Judge fail hua — final jawab %s ne milakar banaya." % synth_model
        else:
            _finish_step(synth_step, "", "failed", synth_err or "fail", synth_ms)
            # Synthesizer fail ho to bhi kaam kharab nahi — sabse fast jawab ko final banao
            final = good_sorted[0]["text"]
            final_note = "Judge + Synthesizer fail hue — %s ka jawab hi final hai." % good_sorted[0]["used_model"]

    _set_job(job, "done", result={
        "final": final,
        "answers": answers,
        "agents": agents_meta,
        "failed": failed_meta,
        "total_ms": total_ms,
        "contributions": "Jawab: %s · kul %d ms · %s" % (contrib, total_ms, final_note),
    })


# ---------------------------------------------------------------- code mode

def _run_group(job, models, key, available=None, working_ids=None):
    """GROUP DISCUSSION — WhatsApp group jaisi baat-cheet.
    4 agents ek ke baad ek bolte hain (ek bolega, baaki sunenge):
    - Agent A pehle jawab deta hai.
    - Agent B, A ka jawab SUN kar jawab deta hai (sehmat / jod / asahmat).
    - Agent C, A+B ko sun kar; Agent D, A+B+C ko sun kar.
    Sequential hai — parallel nahi. Har slot pe fail ho to alternate model.
    Result: answers (slot order) + final (aakhri agent ka jawab)."""
    task = job["task"]

    # Alternate pool — chat jaisa (working models, router/gemini bahar)
    pool = []
    source = working_ids if working_ids else available
    if source:
        assigned = {_norm_model_id(m) for m in models}
        seen = set()
        for mid in source:
            nid = _norm_model_id(mid)
            if nid in assigned or nid in seen:
                continue
            seen.add(nid)
            if nid in ROUTER_MODEL_IDS:
                continue
            low = mid.lower()
            if "gemini" in low or "google" in low:
                continue
            pool.append(mid)
        pool.sort(key=lambda m: _MODEL_LATENCY.get(_norm_model_id(m), 10 ** 9))
    failed_models = set()

    def next_alternate():
        while pool:
            cand = pool.pop(0)
            if cand not in failed_models:
                return cand
        return None

    answers = [None] * len(models)
    steps = []
    for i, m in enumerate(models):
        steps.append(_step(job, "Agent " + chr(65 + i), m))

    heard = []  # pehle agents ke jawab (letter, text)
    for i, m in enumerate(models):
        letter = chr(65 + i)
        if heard:
            context = "\n\n".join("Agent %s ne kaha: %s" % (l, t) for l, t in heard)
            user_text = "Sawal: %s\n\n%s\n\nAb tum (Agent %s) jawab do — pehle agents ki baat sun kar. Sehemat ho to jodo, asahmat ho to wajah ke saath batao. Jawab 2-4 line me, usi bhasha me jis me sawal hai." % (task, context, letter)
        else:
            user_text = task
        system = "You are Agent %s in a group discussion with 4 AI agents (Agent A, B, C, D). The user asked a question. Answer in the same language as the question, in 2-4 lines. Do not invent facts." % letter
        cands = [m]
        for _ in range(MAX_ALTERNATES):
            alt = next_alternate()
            if alt:
                cands.append(alt)
        text, used, note, ms = _chat_with_fallback(key, cands, [
            {"role": "system", "content": system},
            {"role": "user", "content": user_text},
        ], max_tokens=800)
        if text:
            answers[i] = {"model": m, "used_model": used, "text": text, "error": "", "latency_ms": ms, "switched_from": (m if used and _norm_model_id(used) != _norm_model_id(m) else None)}
            heard.append((letter, text))
            _finish_step(steps[i], text, "done", note or "", ms)
        else:
            failed_models.add(_norm_model_id(m))
            answers[i] = {"model": m, "used_model": None, "text": "", "error": note or "fail", "latency_ms": ms, "switched_from": None}
            _finish_step(steps[i], "", "failed", note or "fail", ms)

    good = [a for a in answers if a and a.get("text")]
    if not good:
        _set_job(job, "error", error="Koi agent jawab nahi de paya.")
        return
    total_ms = int(sum((a.get("latency_ms") or 0) for a in answers))
    _set_job(job, "done", result={
        "answers": answers,
        "agents": [{"model": (a.get("used_model") or a.get("model")), "latency_ms": a.get("latency_ms"), "switched_from": a.get("switched_from")} for a in good],
        "failed": [{"model": a.get("model"), "error": a.get("error")} for a in answers if a and not a.get("text")],
        "final": good[-1]["text"],
        "total_ms": total_ms,
    })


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
    plan, used, note, plan_ms = _chat_with_fallback(
        key, models,
        [
            {"role": "system", "content": "You are the PLANNER agent in a 4-agent coding team. Break the user's coding task into clear, small steps. Output only the plan as a numbered list. Do not write code yet."},
            {"role": "user", "content": task},
        ],
        max_tokens=1000,
    )
    if not plan:
        _finish_step(step, "", "failed", note, plan_ms)
        _set_job(job, "error", error="Planner fail ho gaya: " + note)
        return
    _finish_step(step, plan, "done", note, plan_ms)
    step["model"] = used

    # 2. Coder — plan se poora code likho
    step = _step(job, "Coder — code likhna", models[1] if len(models) > 1 else models[0])
    code_text, used, note, code_ms = _chat_with_fallback(
        key, models,
        [
            {"role": "system", "content": "You are the CODER agent in a 4-agent coding team. Write the COMPLETE working code for the task, following the plan below. Output ONLY the code in one fenced code block, no extra explanation."},
            {"role": "user", "content": "Task: %s\n\nPlan:\n%s" % (task, plan)},
        ],
        max_tokens=3000,
    )
    if not code_text:
        _finish_step(step, "", "failed", note, code_ms)
        _set_job(job, "error", error="Coder fail ho gaya: " + note)
        return
    code = _extract_code(code_text)
    _finish_step(step, code_text, "done", note, code_ms)
    step["model"] = used

    # 3. Reviewer — check karo, bugs sudharo, poora sudhra code do
    step = _step(job, "Reviewer — check + sudhaar", models[2] if len(models) > 2 else models[0])
    reviewed_text, used, note, rev_ms = _chat_with_fallback(
        key, models,
        [
            {"role": "system", "content": "You are the REVIEWER agent in a 4-agent coding team. Check the code below for bugs, edge cases and errors. Fix everything and output the FULL corrected code in one fenced code block. If there are no bugs, output the same code. No extra explanation outside the code block."},
            {"role": "user", "content": "Task: %s\n\nCode:\n%s" % (task, code)},
        ],
        max_tokens=3000,
    )
    if not reviewed_text:
        _finish_step(step, "", "failed", note, rev_ms)
        # Reviewer fail ho to coder ka code hi final — kaam rukega nahi
        reviewed_text = code_text
        _finish_step(step, code_text, "done", "Reviewer fail hua (" + note + ") — Coder ka code hi final hai.", rev_ms)
        final_code = code
    else:
        _finish_step(step, reviewed_text, "done", note, rev_ms)
        final_code = _extract_code(reviewed_text)
    step["model"] = used

    # 4. Tester — verify karo, verdict do (code run nahi karta, honestly batata hai)
    step = _step(job, "Tester — verify + verdict", models[3] if len(models) > 3 else models[0])
    verdict, used, note, ver_ms = _chat_with_fallback(
        key, models,
        [
            {"role": "system", "content": "You are the TESTER agent in a 4-agent coding team. Verify the code below by careful mental execution: list what you checked, any remaining issues, and a final verdict line starting with either PASS or NEEDS FIX. Be honest — you cannot run the code, so never claim you ran it."},
            {"role": "user", "content": "Task: %s\n\nCode:\n%s" % (task, final_code)},
        ],
        max_tokens=1200,
    )
    if verdict:
        _finish_step(step, verdict, "done", note, ver_ms)
    else:
        _finish_step(step, "", "failed", note, ver_ms)
        verdict = "Tester chal nahi paya — code ko khud check karke chalao."
    step["model"] = used

    _set_job(job, "done", result={
        "plan": plan,
        "code": final_code,
        "verdict": verdict,
        "total_ms": int((time.time() - job["created"]) * 1000),
    })


# ---------------------------------------------------------------- video mode

def _run_video(job, models, key, aspect_ratio, duration):
    """Prompt-writer -> CogVideoX Flash generation -> Caption/title writer."""
    task = job["task"]

    # 1. Prompt-writer — idea ko detailed video prompt banao
    step = _step(job, "Prompt Writer — video prompt likhna", models[0])
    refined, used, note, pw_ms = _chat_with_fallback(
        key, models,
        [
            {"role": "system", "content": "You are the PROMPT WRITER agent for video generation. Rewrite the user's idea into ONE detailed, vivid video prompt (subject, action, setting, camera, lighting, style). Keep it under 60 words. Output only the prompt."},
            {"role": "user", "content": task},
        ],
        max_tokens=400,
    )
    if not refined:
        _finish_step(step, "", "failed", note, pw_ms)
        _set_job(job, "error", error="Prompt Writer fail ho gaya: " + note)
        return
    _finish_step(step, refined, "done", note, pw_ms)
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
    gen_t0 = time.monotonic()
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
        _finish_step(step, "", "failed", video_err, int((time.monotonic() - gen_t0) * 1000))
        _set_job(job, "error", error="Video nahi bani: " + video_err)
        return
    _finish_step(step, "Video ban gayi.", "done", "", int((time.monotonic() - gen_t0) * 1000))

    # 3. Caption/title writer
    step = _step(job, "Caption Writer — title + caption", models[1] if len(models) > 1 else models[0])
    caption, used, note, cap_ms = _chat_with_fallback(
        key, models,
        [
            {"role": "system", "content": "You are the CAPTION agent. Write a short catchy title (one line), a 1-2 line caption, and 5 viral hashtags for this video. Output title, then caption, then hashtags."},
            {"role": "user", "content": "Video idea: %s\n\nVideo prompt used: %s" % (task, refined)},
        ],
        max_tokens=500,
    )
    if caption:
        _finish_step(step, caption, "done", note, cap_ms)
    else:
        _finish_step(step, "", "failed", note, cap_ms)
        caption = "Caption nahi ban paya — video phir bhi taiyar hai."
    step["model"] = used

    _set_job(job, "done", result={
        "video_url": "/multi-agent/video/" + job["job_id"],
        "prompt_used": refined,
        "caption": caption,
        "total_ms": int((time.time() - job["created"]) * 1000),
    })


# ---------------------------------------------------------------- runner

def _save_multi_memory(job):
    """Memory saver: multi-agent ki baat-cheet bhi permanent yaad (Supabase)
    me save karo — normal Chat ki tarah. DB fail ho to job ko kuch nahi hoga."""
    try:
        from database import Conversation, Message, SessionLocal
    except Exception:
        return
    try:
        mode = job.get("mode")
        result = job.get("result") or {}
        task = (job.get("task") or "").strip()
        if not task:
            return
        if mode == "chat":
            answer = (result.get("final") or "").strip()
        elif mode == "code":
            answer = (result.get("code") or "").strip()
        elif mode == "group":
            parts = []
            for idx, a in enumerate(result.get("answers") or []):
                if a and a.get("text"):
                    parts.append("Agent %s: %s" % (chr(65 + idx), a["text"]))
            answer = "\n\n".join(parts).strip()
        else:
            return  # video ka text jawab nahi hota
        if not answer:
            return
        db = SessionLocal()
        try:
            conv = Conversation(title="[Multi] " + task[:50])
            db.add(conv)
            db.commit()
            db.refresh(conv)
            db.add(Message(conversation_id=conv.id, role="user", content=task))
            db.add(Message(conversation_id=conv.id, role="assistant", content=answer))
            db.commit()
        finally:
            db.close()
    except Exception:
        return


def _run_job(job, models, key, aspect_ratio, duration):
    """Background thread — mode ke hisaab se pipeline chalao. Key yahan
    sirf local variable hai; job record me kabhi save nahi hoti."""
    try:
        # Model list EK baar fetch karo, phir resolve + health filter dono
        # usi se karo (do baar /v1/models call karna sleepy server pe slow hai).
        # Warm fetch: sota hua server ~50s me jaagta hai — list na mile to
        # dead models chalakar galat 'No provider key' error dene se behtar
        # hai saaf bata do ke server se list nahi mili.
        warm_step = _step(job, "FreeLLMAPI server ko jaga raha hai / models check kar raha hai…")
        items, _err = _list_model_items_warm(
            key, on_status=lambda msg: warm_step.__setitem__("note", msg))
        if items is None:
            if _is_auth_error(_err):
                _finish_step(warm_step, "", "failed",
                             "Key galat/purani hai (401/403)")
                _set_job(job, "error", error=(
                    "FreeLLMAPI key galat hai ya purani/expire ho gayi hai — "
                    "RAMA Settings me nayi unified key daalo, phir dobara chalao."))
            else:
                _finish_step(warm_step, "", "failed",
                             "Server se model list nahi mili")
                _set_job(job, "error", error=(
                    "FreeLLMAPI server se model list nahi mili — free server "
                    "so raha hoga aur jag nahi paya. 1 min baad dobara try karo."))
            return
        _finish_step(warm_step, "", "done", "%d models mile" % len(items))
        available = [str(m.get("id", "")) for m in (items or [])]
        resolved = [_resolve_model(m, available) for m in models]
        # Health filter: jo slot working nahi hai (key nahi / paused / invalid /
        # retired), use working model se badlo — honest switch, job me darj.
        working_items, _winfo, _werr = _list_working_models(key, items, timeout=75)
        working_ids = [str(m.get("id", "")) for m in (working_items or [])]
        final_models = []
        used = set()  # norm model ids — prefix wali duplicate id dobara na aaye
        switches = []
        for i, m in enumerate(resolved):
            if working_ids and _norm_model_id(m) not in {_norm_model_id(w) for w in working_ids}:
                repl = next((w for w in working_ids if _norm_model_id(w) not in used), None)
                if repl:
                    switches.append({"slot": i + 1, "from": m, "to": repl,
                                     "reason": "working nahi hai (key nahi / paused / invalid)"})
                    m = repl
            final_models.append(m)
            used.add(_norm_model_id(m))
        job["models_used"] = final_models
        job["model_switches"] = switches
        if job["mode"] == "chat":
            _run_chat(job, final_models, key, available, working_ids)
        elif job["mode"] == "group":
            _run_group(job, final_models, key, available, working_ids)
        elif job["mode"] == "code":
            _run_code(job, final_models, key)
        elif job["mode"] == "video":
            _run_video(job, final_models, key, aspect_ratio, duration)
        else:
            _set_job(job, "error", error="Galat mode.")
        # Memory saver: done hua to baat-cheet permanent yaad me save karo
        if job.get("status") == "done":
            _save_multi_memory(job)
    except Exception as e:
        _set_job(job, "error", error="Multi-agent run ruk gaya: " + _scrub(str(e), key))
    finally:
        # Key ko memory se bhool jao — job khatam, key khatam
        with JOBS_LOCK:
            job.pop("key", None)


# ---------------------------------------------------------------- endpoints

@router.get("/models")
def list_models(x_freellm_key: str = Header(default="")):
    """FreeLLMAPI se live model list — SIRF working models.
    Live /v1/providers health se filter hoti hai: jin models ke liye koi
    enabled+healthy key nahi hai (key nahi / paused / invalid / retired),
    wo list me aate hi nahi. Key add ho ya pause khatm ho to agle live
    check me model wapas aa jata hai. Key header me aati hai, kahin save nahi hoti."""
    key = get_freellm_key(x_freellm_key)
    if not key:
        raise HTTPException(
            status_code=400,
            detail="FreeLLMAPI key nahi set hai — RAMA Settings me unified key daalo, ya server env FREELLMAPI_UNIFIED_KEY set karo.",
        )
    working, info, err = _list_working_models(key, timeout=60)
    if err:
        if _is_auth_error(err):
            raise HTTPException(status_code=401, detail=err)
        raise HTTPException(status_code=502, detail="Model list nahi mili: " + err)
    models = [
        {"id": str(m.get("id", "")), "owned_by": str(m.get("owned_by") or "")}
        for m in (working or [])
        if isinstance(m, dict) and m.get("id")
    ]
    return {"models": models, "filtered": info.get("filtered", False),
            "total": info.get("total", len(models)),
            "hidden": info.get("hidden", 0),
            "hidden_by_reason": info.get("hidden_by_reason", {})}


# ---------------------------------------------------------------- chat models
# Chat tab ka "Models" picker (screenshot wali bottom sheet) ke liye.
# List hamesha LIVE keys se banti hai — koi fake naam hardcode nahi.
# Sources: (i) FreeLLMAPI /v1/models (unified key, header se aati hai),
# (ii) direct routes — Groq Qwen + Gemini (server env keys).
# Key header me aati hai, kahin save nahi hoti, log me kabhi nahi aati.
# Router ids (auto/fusion), Google models (FreeLLMAPI route se
# region-blocked) aur non-chat models (guard/safety/tts/whisper/...)
# list me aate hi nahi. Paid-risk models (Claude / GPT-4/5) locked
# dikhte hain, unse call kabhi nahi hoti.

_CHAT_NON_CHAT = ("guard", "safety", "tts", "whisper", "embedding", "translate", "parse")
_CHAT_GEMINI_MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash"]
# ai_router.GEMINI_MODELS wahi list hai — yahan duplicate hai taaki
# multi_agent ai_router par depend na kare.


def _chat_display_name(mid: str) -> str:
    """Model id se dikhane wala naam — sirf prettify, koi fake naam nahi.
    'gpt-oss-120b' -> 'GPT OSS 120B'; 'glm-5.3-flash' -> 'GLM 5.3 Flash'."""
    s = str(mid or "").strip()
    if "/" in s:
        s = s.split("/")[-1]
    out = []
    for p in s.split("-"):
        if not p:
            continue
        if re.match(r"^\d+(\.\d+)?$", p):
            out.append(p)
        elif re.match(r"^\d+[a-z]$", p):
            out.append(p.upper())
        elif len(p) <= 3:
            out.append(p.upper())
        else:
            out.append(p[:1].upper() + p[1:])
    return " ".join(out) or s


def _chat_is_paid(norm_id: str) -> bool:
    """Paid-risk model — Claude / GPT-4 / GPT-5 (no-paid rule: kabhi call mat karo)."""
    return (
        norm_id.startswith("claude")
        or norm_id.startswith("gpt-4")
        or norm_id.startswith("gpt-5")
    )


def _chat_skip_item(norm_id: str) -> bool:
    """List me aana hi nahi chahiye: router, Google (FreeLLMAPI route se
    region-blocked), non-chat model."""
    if norm_id in ROUTER_MODEL_IDS:
        return True
    if norm_id.startswith("gemini-") or norm_id.startswith("gemma-"):
        return True
    for bad in _CHAT_NON_CHAT:
        if bad in norm_id:
            return True
    return False


@router.get("/chat-models")
def list_chat_models(x_freellm_key: str = Header(default="")):
    """Chat tab ke Models picker ke liye model list.
    {models: [{id, name, provider, locked, reason?}]}.
    Order: Qwen pehle, baaki provider phir naam se sorted.
    Key optional hai — na ho to sirf direct routes (server env keys) milte hain;
    key bhi na ho aur koi direct route bhi na chale to list khaali hoti hai
    (frontend key ka note dikhata hai)."""
    key = get_freellm_key(x_freellm_key)
    models = []
    seen = set()

    def _add(mid, provider, locked, reason=None):
        nid = _norm_model_id(mid)
        if not nid or nid in seen:
            return
        seen.add(nid)
        m = {"id": mid, "name": _chat_display_name(mid),
             "provider": provider, "locked": bool(locked)}
        if reason:
            m["reason"] = reason
        models.append(m)

    # (ii) Direct routes pehle — Qwen (Groq), Gemini (direct key).
    groq_ok = bool(get_groq_token())
    _add("qwen/qwen3.8-27b", "groq", not groq_ok,
         None if groq_ok else "no_key")
    gemini_ok = bool(get_api_key())
    for gid in _CHAT_GEMINI_MODELS:
        _add(gid, "gemini", not gemini_ok,
             None if gemini_ok else "no_key")

    # (i) FreeLLMAPI models (key ho to hi).
    freellm_error = None
    if key:
        items, err = _list_model_items(key, timeout=75)
        if err:
            freellm_error = err
        elif items:
            for m in items:
                if not isinstance(m, dict) or not m.get("id"):
                    continue
                mid = str(m["id"])
                nid = _norm_model_id(mid)
                if _chat_skip_item(nid):
                    continue
                if _chat_is_paid(nid):
                    _add(mid, str(m.get("owned_by") or ""), True, "paid")
                    continue
                if m.get("available") is True:
                    _add(mid, str(m.get("owned_by") or ""), False)
                else:
                    _add(mid, str(m.get("owned_by") or ""), True,
                         str(m.get("unavailable_reason") or "unknown"))

    # Qwen pehle, baaki provider phir naam se sorted.
    qwen_first = [m for m in models if _norm_model_id(m["id"]) == "qwen3.8-27b"]
    rest = [m for m in models if _norm_model_id(m["id"]) != "qwen3.8-27b"]
    rest.sort(key=lambda m: (str(m.get("provider") or "").lower(),
                             str(m.get("name") or "").lower()))
    models = qwen_first + rest

    # Key bhi nahi aur koi direct route bhi nahi chal raha — khaali list
    # (frontend Settings me key daalne ka note dikhata hai).
    if not key and not any(not m["locked"] for m in models):
        models = []

    out = {"models": models}
    if freellm_error:
        out["error"] = freellm_error
    return out


@router.post("/run")
def start_run(req: RunRequest):
    """Multi-agent run shuru karo — turant {job_id} milta hai, kaam background me."""
    mode = (req.mode or "").lower()
    if mode not in ("code", "chat", "video", "group"):
        raise HTTPException(status_code=400, detail="Mode code, chat, video ya group hona chahiye.")
    task = (req.task or "").strip()
    if not task:
        raise HTTPException(status_code=400, detail="Task khali hai — pehle likho kya karwana hai.")
    if len(task) > 2000:
        task = task[:2000]
    key = get_freellm_key(req.key or "")
    if not key:
        raise HTTPException(
            status_code=400,
            detail="FreeLLMAPI key nahi set hai — RAMA Settings me unified key daalo, ya server env FREELLMAPI_UNIFIED_KEY set karo.",
        )
    models = [str(m).strip() for m in (req.models or []) if str(m).strip()][:4]
    if not models:
        models = list(DEFAULT_MODELS)
    while len(models) < 4:
        models.append(DEFAULT_MODELS[len(models) % len(DEFAULT_MODELS)])
    # NOTE: models yahan resolve NAHI hote — pehle ye synchronous call
    # sleeping FreeLLMAPI server pe request ko minutes hang kar deti thi
    # (user ko lagta tha task executor kaam hi nahi kar raha). Ab job
    # turant banta hai; model resolve/health-check background job ke
    # pehle step me hota hai, live step ke saath.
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
    return {"job_id": job_id, "status": "running"}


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
            "model_switches": job.get("model_switches", []),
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
