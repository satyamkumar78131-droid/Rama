"""Rama — FastAPI backend (entry point).

Run:
  pip install -r backend/requirements.txt
  # backend/.env me GEMINI_API_KEY / GROQ_API_KEY daalo
  uvicorn main:app --reload --app-dir backend

Endpoints:
  GET  /                  -> health check
  GET  /health            -> {"status": "healthy"} (Render health check)
  GET  /warmup            -> server status detail (cold-start visibility)
  POST /chat              -> {message, conversation_id?, mode?, model?}
  POST /chat/stream       -> NDJSON live activity + delta + final
  GET  /capabilities      -> imaandaar feature/status list
  GET  /connectors/status -> WhatsApp/Instagram/… connector status
  POST /research          -> {query, max_sources?} multi-source research
  POST /read-url          -> {url} SSRF-safe page reader
  POST /tasks/execute     -> {task, kind?} -> {job_id, status:"running"}
  GET  /abilities         -> Tasks tab abilities list
  POST /tasks             -> Tasks tab task (plan + abilities)
  GET  /tasks/{job_id}    -> live steps + result
  POST /security/analyze  -> {text} fraud/spam/link risk check
  POST /upload            -> multipart file -> {filename, chars}
  GET  /memories          -> saved memories
  POST /remember          -> {key, value} save
  GET  /conversations     -> list conversations
  /multi-agent/*          -> multi-agent mode (multi_agent.py)
"""
import json
import os
import queue
import threading
import time
from typing import Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

import task_abilities
import task_executor
from ai_router import AIRouter
from capabilities import capabilities as build_capabilities
from capabilities import connectors_status as build_connectors_status
from database import Conversation, Message, Memory, get_db, init_db
from file_reader import extract_text_from_upload
from memory import handle_memory_command, save_memory
from multi_agent import router as multi_agent_router
from security import CORS_ORIGINS, SECURITY_HEADERS, get_freellm_key, sanitize_input
from security_analyze import analyze_text
from url_reader import UrlReadError, read_url
from web_search import cache_stats as search_cache_stats

load_dotenv()

_STARTED_AT = time.time()

app = FastAPI(title="Rama", description="Rama — AI chat app")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-Freellm-Key", "Authorization"],
)
app.include_router(multi_agent_router)  # Multi-Agent mode (/multi-agent/*)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


router = AIRouter()


@app.on_event("startup")
def startup():
    init_db()


class ChatRequest(BaseModel):
    message: str = Field(max_length=8000)
    conversation_id: Optional[int] = None
    mode: str = "fast"  # "fast" (default) ya "deep" (step-by-step reasoning)
    model: str = "auto"  # "auto" (Best/autofall — Qwen pehle) ya koi model id


class RememberRequest(BaseModel):
    key: str = Field(max_length=200)
    value: str = Field(max_length=20000)


class ResearchRequest(BaseModel):
    query: str = Field(max_length=1000)
    max_sources: int = 12


class ReadUrlRequest(BaseModel):
    url: str = Field(max_length=2000)


class TaskRequest(BaseModel):
    task: str = Field(max_length=20000)
    kind: Optional[str] = None


class LegacyTaskRequest(BaseModel):
    # 11 Dec Tasks tab (TaskCenter) — /abilities + POST /tasks
    instruction: Optional[str] = Field(default=None, max_length=1000)
    task: Optional[str] = Field(default=None, max_length=1000)
    abilities: Optional[list] = None


class SecurityRequest(BaseModel):
    text: str = Field(max_length=20000)


@app.get("/")
def root():
    return {"status": "ok", "app": "Rama"}


@app.get("/health")
def health():
    """Render health check — iska response {"status": "healthy"} hona chahiye."""
    return {"status": "healthy"}


@app.get("/warmup")
def warmup():
    """Server jaag gaya hai ya nahi + basic status (koi secret nahi).
    Frontend app khulte hi ise bulata hai taaki cold start (free server
    ka sona, 15-50s) user ko 'kaam nahi kar raha' na lage."""
    from security import get_api_key, get_groq_token
    return {
        "status": "awake",
        "uptime_seconds": int(time.time() - _STARTED_AT),
        "brains": {
            "qwen_configured": bool(get_groq_token()),
            "gemini_configured": bool(get_api_key()),
        },
        "search_cache": search_cache_stats(),
        "note": ("Free server so jata hai — pehla jawab jaghne me "
                 "15-50 second le sakta hai, uske baad fast hota hai."),
    }


@app.get("/capabilities")
def get_capabilities():
    return build_capabilities()


@app.get("/connectors/status")
def get_connectors_status():
    return build_connectors_status()


def _do_chat(req: ChatRequest, db: Session, freellm_key: str,
             on_activity=None, on_delta=None) -> dict:
    """Chat ka asal kaam — /chat aur /chat/stream dono yahi use karte hain."""
    message = sanitize_input(req.message)
    if not message:
        raise HTTPException(status_code=400, detail="Message khali hai.")

    # Conversation + user message — kam se kam DB round-trip (speed):
    # nayi chat me dono ek hi commit me; purani chat me id par bharosa
    # karke seedha message save (FK fail ho to nayi chat bana lo).
    conv = None
    is_new_conv = False
    if req.conversation_id:
        conv_id = req.conversation_id
        try:
            db.add(Message(conversation_id=conv_id, role="user",
                           content=message))
            db.commit()
            conv = Conversation(id=conv_id)
        except Exception:
            db.rollback()
            conv = None
    if conv is None:
        conv = Conversation(title=message[:60])
        db.add(conv)
        db.add(Message(conversation=conv, role="user", content=message))
        db.commit()
        is_new_conv = True

    mode = (req.mode or "fast").lower()
    if mode not in ("fast", "deep"):
        mode = "fast"

    # Memory command? ("yaad rakho ...", "mera naam X hai")
    mem_reply = handle_memory_command(message, db)
    if mem_reply:
        db.add(Message(conversation_id=conv.id, role="assistant", content=mem_reply))
        db.commit()
        return {"answer": mem_reply, "sources": [], "conversation_id": conv.id,
                "mode": mode, "brain": None, "model_used": None,
                "activity": [{"stage": "processing", "label": "Yaad rakh liya"}]}

    # History (aakhri 10 messages) — context ke liye
    history = []
    if is_new_conv:
        history = [{"role": "user", "content": message}]
    try:
        past = [] if is_new_conv else (
            db.query(Message)
            .filter(Message.conversation_id == conv.id)
            .order_by(Message.id.desc())
            .limit(10)
            .all()
        )
        if past:
            history = [{"role": m.role, "content": m.content} for m in reversed(past)]
    except Exception:
        history = []

    # AI se jawab (mode: fast = seedha short jawab, deep = step-by-step detail)
    # model: "auto" (Best/autofall — Qwen pehle) ya picker se chuna model.
    # FreeLLMAPI key header se aati hai, kahin save nahi hoti.
    result = router.answer(message, db, history=history, mode=mode,
                           model=(req.model or "auto"),
                           freellm_key=(freellm_key or "").strip() or None,
                           on_activity=on_activity, on_delta=on_delta)
    # Safety net: router kabhi None/dict-ke-bina na laute — warna 500 aata hai
    if not isinstance(result, dict):
        result = {
            "answer": "Mujhe iska sahi jawab nahi pata. Dobara poochho ya kuch aur poochho!",
            "sources": [],
        }
    answer = result.get("answer", "")
    sources = result.get("sources", [])
    brain = result.get("brain")  # 'qwen' | 'gemini' | None (local/memory/web jawab pe None)
    model_used = result.get("model_used")  # asli model id jisne jawab diya
    debug = result.get("debug")  # sirf "nahi pata" jawab pe — brain fail hone ki wajah
    activity = result.get("activity", [])

    # Assistant message background me save — final jawab DB wait me
    # na atke (streaming text pehle hi dikh chuka hota hai).
    def _save_answer(conv_id=conv.id, text=answer):
        from database import SessionLocal
        _db = SessionLocal()
        try:
            _db.add(Message(conversation_id=conv_id, role="assistant",
                            content=text))
            _db.commit()
        except Exception:
            _db.rollback()
        finally:
            _db.close()
    threading.Thread(target=_save_answer, daemon=True).start()

    return {"answer": answer, "sources": sources, "conversation_id": conv.id,
            "mode": mode, "brain": brain, "debug": debug,
            "model_used": model_used, "activity": activity}


@app.post("/chat")
def chat(req: ChatRequest, db: Session = Depends(get_db),
         x_freellm_key: str = Header(default="")):
    return _do_chat(req, db, get_freellm_key(x_freellm_key))


@app.post("/chat/stream")
def chat_stream(req: ChatRequest, x_freellm_key: str = Header(default="")):
    """NDJSON stream — har line ek JSON event:
    {"type":"activity","stage":"thinking|searching|sources|analysing|generating|processing","label":"...","detail":"..."}
    {"type":"delta","text":"..."}           (Qwen streaming token)
    {"type":"final","answer":...,"sources":[...],"conversation_id":...,
     "mode":...,"brain":...,"model_used":...,"activity":[...]}
    Kaam background thread me hota hai; beech me heartbeat activity aati
    rehti hai taaki slow/cold server pe bhi user ko progress dikhe."""
    if not sanitize_input(req.message):
        raise HTTPException(status_code=400, detail="Message khali hai.")

    events: "queue.Queue" = queue.Queue()

    def on_activity(stage, label, detail=""):
        event = {"type": "activity", "stage": stage, "label": label}
        if detail:
            event["detail"] = detail
        events.put(event)

    def on_delta(text):
        events.put({"type": "delta", "text": text})

    def worker():
        # Apna DB session — request wala session thread me share nahi hota
        from database import SessionLocal
        db = SessionLocal()
        try:
            result = _do_chat(req, db, get_freellm_key(x_freellm_key),
                              on_activity=on_activity, on_delta=on_delta)
            events.put({"type": "final", **result})
        except HTTPException as e:
            events.put({"type": "final", "answer": str(e.detail),
                        "sources": [], "conversation_id": req.conversation_id,
                        "mode": "fast", "brain": None, "model_used": None,
                        "activity": [], "error": str(e.detail)})
        except Exception as e:
            events.put({"type": "final",
                        "answer": "Kuch gadbad ho gayi — dobara try karo.",
                        "sources": [], "conversation_id": req.conversation_id,
                        "mode": "fast", "brain": None, "model_used": None,
                        "activity": [], "error": type(e).__name__})
        finally:
            db.close()
            events.put(None)  # stream khatm

    threading.Thread(target=worker, daemon=True).start()

    def generate():
        # Pehla event turant — server jaag gaya hai, kaam shuru hai
        yield json.dumps({"type": "activity", "stage": "thinking",
                          "label": "Soch raha hoon…"},
                         ensure_ascii=False) + "\n"
        while True:
            try:
                event = events.get(timeout=5)
            except queue.Empty:
                # Heartbeat — lamba kaam chal raha hai, connection zinda hai
                yield json.dumps(
                    {"type": "activity", "stage": "processing",
                     "label": "Kaam chal raha hai…",
                     "detail": "free server slow ho sakta hai"},
                    ensure_ascii=False) + "\n"
                continue
            if event is None:
                break
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(
        generate(), media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/research")
def research(req: ResearchRequest):
    query = sanitize_input(req.query, max_chars=1000)
    if not query:
        raise HTTPException(status_code=400, detail="Research query khali hai.")
    max_sources = max(3, min(int(req.max_sources or 12), 20))
    activity = []

    def emit(stage, label, detail=""):
        event = {"stage": stage, "label": label}
        if detail:
            event["detail"] = detail
        activity.append(event)

    result = task_executor.research_with_activity(
        query, router, max_sources=max_sources, emit=emit)
    return {**result, "activity": activity}


@app.post("/read-url")
def read_url_endpoint(req: ReadUrlRequest):
    url = (req.url or "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="URL khali hai.")
    try:
        return read_url(url)
    except UrlReadError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/tasks/execute")
def execute_task(req: TaskRequest):
    task = sanitize_input(req.task, max_chars=20000)
    if not task:
        raise HTTPException(status_code=400, detail="Task khali hai — pehle likho kya karwana hai.")
    return task_executor.create_job(task, kind=req.kind, brain=router)


@app.get("/tasks/{job_id}")
def get_task(job_id: str):
    # Naye Tools task jobs aur purane Tasks-tab tasks dono yahi se milte hain
    job = task_executor.get_job(job_id)
    if job is not None:
        return job
    legacy = task_abilities.get_task(job_id)
    if legacy is not None:
        return legacy
    raise HTTPException(status_code=404, detail="Task nahi mila — purana ho sakta hai, dobara chalao.")


@app.get("/abilities")
def list_abilities():
    """11 Dec Tasks tab: planner kin abilities ko use kar sakta hai."""
    return {
        "abilities": [
            {"name": name, "description": description}
            for name, description in task_abilities.ABILITY_DESCRIPTIONS.items()
        ],
        "file_writes_enabled": os.getenv("RAMA_ALLOW_FILE_WRITE", "false").lower() == "true",
    }


@app.post("/tasks")
async def submit_legacy_task(req: LegacyTaskRequest):
    """11 Dec Tasks tab ka task chalao (plan + abilities, live status)."""
    instruction = sanitize_input(req.instruction or req.task or "", max_chars=1000)
    if not instruction:
        raise HTTPException(status_code=400, detail="Valid instruction required (max 1000 characters).")
    abilities = req.abilities
    if abilities is not None:
        abilities = list(dict.fromkeys(abilities))
        unknown = [name for name in abilities
                   if name not in task_abilities.ABILITY_DESCRIPTIONS]
        if unknown:
            raise HTTPException(status_code=400,
                                detail=f"Unknown abilities: {', '.join(unknown)}")
    try:
        return await task_abilities.create_task(instruction, abilities)
    except Exception as exc:
        raise HTTPException(status_code=500, detail="Task could not be created.") from exc


@app.post("/security/analyze")
def security_analyze(req: SecurityRequest):
    return analyze_text(sanitize_input(req.text, max_chars=20000))


# Photo upload ke liye image types (Gemini vision se describe hoti hai)
IMAGE_EXTS = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}
TEXT_EXTS = {".txt", ".md", ".csv"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


@app.post("/upload")
async def upload(file: UploadFile = File(...), db: Session = Depends(get_db)):
    filename = os.path.basename(file.filename or "file")
    ext = os.path.splitext(filename)[1].lower()
    if ext not in IMAGE_EXTS and ext not in TEXT_EXTS:
        raise HTTPException(
            status_code=400,
            detail="Sirf photo (.jpg/.png/.webp/.gif) ya text file (.txt/.md/.csv) upload karo.")
    # Size limit — poori file memory me lene se pehle cap lagao
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413,
                            detail="File bahut badi hai — 10 MB se chhoti file bhejo.")
    # Photo ho to Gemini vision se describe karwao (Qwen text-only hai);
    # description memory me save hoti hai, taaki photo ke baare me baad me poochh sako
    if ext in IMAGE_EXTS:
        desc = router.describe_image(data, IMAGE_EXTS[ext])
        if desc:
            save_memory(db, f"file:{filename}", desc[:20000])
            return {"filename": filename, "chars": len(desc), "description": desc}
        return {"filename": filename, "chars": 0, "description": None}
    text = extract_text_from_upload(data, filename)
    # File ka content memory me save karo taaki uske baare me poochh sako
    # (error message ho to save mat karo — sirf asli content)
    if not text.startswith("PDF support") and not text.startswith("Sorry, sirf"):
        save_memory(db, f"file:{filename}", text[:20000])
    return {"filename": filename, "chars": len(text)}


@app.get("/memories")
def list_memories(db: Session = Depends(get_db)):
    memories = db.query(Memory).order_by(Memory.id.desc()).limit(200).all()
    return [{"id": m.id, "key": m.key, "value": m.value} for m in memories]


@app.post("/remember")
def remember(req: RememberRequest, db: Session = Depends(get_db)):
    key = (req.key or "").strip()
    value = (req.value or "").strip()
    if not key or not value:
        raise HTTPException(status_code=400, detail="key aur value dono chahiye.")
    mem = save_memory(db, key, value)
    return {"id": mem.id, "key": mem.key, "value": mem.value}


@app.get("/conversations")
def list_conversations(db: Session = Depends(get_db)):
    convs = db.query(Conversation).order_by(Conversation.id.desc()).limit(100).all()
    return [{"id": c.id, "title": c.title} for c in convs]
