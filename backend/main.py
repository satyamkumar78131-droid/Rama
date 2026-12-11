
"""RAMA — FastAPI backend with AI Chat + Task Executor."""

from typing import Optional
import os

from dotenv import load_dotenv
from fastapi import (
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    UploadFile,
)
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ai_router import AIRouter
from database import (
    Conversation,
    Message,
    Memory,
    get_db,
    init_db,
)
from file_reader import extract_text_from_upload
from memory import handle_memory_command, save_memory
from multi_agent import router as multi_agent_router
from security import CORS_ORIGINS, sanitize_input

# NEW: Task Executor
from task_executor import (
    ABILITY_DESCRIPTIONS,
    create_task as create_execution,
    get_task,
)

load_dotenv()

app = FastAPI(
    title="Rama",
    description="Rama AI — Chat + Multi-Agent + Task Executor",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Existing Multi-Agent system
app.include_router(multi_agent_router)

router = AIRouter()


@app.on_event("startup")
def startup():
    init_db()


# =========================
# REQUEST MODELS
# =========================

class ChatRequest(BaseModel):
    message: str
    conversation_id: Optional[int] = None
    mode: str = "fast"
    model: str = "auto"


class RememberRequest(BaseModel):
    key: str
    value: str


# NEW: Task Request
class TaskRequest(BaseModel):
    instruction: Optional[str] = None
    task: Optional[str] = None
    abilities: Optional[list[str]] = None


# =========================
# HEALTH CHECK
# =========================

@app.get("/")
def root():
    return {
        "status": "ok",
        "app": "Rama",
        "features": [
            "AI Chat",
            "Memory",
            "File Upload",
            "Multi-Agent",
            "Task Executor",
        ],
    }


@app.get("/health")
def health():
    return {"status": "healthy"}


# =========================
# AI CHAT
# =========================

@app.post("/chat")
def chat(
    req: ChatRequest,
    db: Session = Depends(get_db),
    x_freellm_key: str = Header(default=""),
):
    message = sanitize_input(req.message)

    if not message:
        raise HTTPException(
            status_code=400,
            detail="Message khali hai.",
        )

    conv = None

    if req.conversation_id:
        conv = (
            db.query(Conversation)
            .filter(
                Conversation.id == req.conversation_id
            )
            .first()
        )

    if conv is None:
        conv = Conversation(title=message[:60])
        db.add(conv)
        db.commit()
        db.refresh(conv)

    db.add(
        Message(
            conversation_id=conv.id,
            role="user",
            content=message,
        )
    )
    db.commit()

    # Memory command
    mem_reply = handle_memory_command(message, db)

    if mem_reply:
        db.add(
            Message(
                conversation_id=conv.id,
                role="assistant",
                content=mem_reply,
            )
        )
        db.commit()

        return {
            "answer": mem_reply,
            "sources": [],
            "conversation_id": conv.id,
        }

    # Conversation history
    history = []

    try:
        past = (
            db.query(Message)
            .filter(
                Message.conversation_id == conv.id
            )
            .order_by(Message.id.desc())
            .limit(10)
            .all()
        )

        history = [
            {
                "role": m.role,
                "content": m.content,
            }
            for m in reversed(past)
        ]

    except Exception:
        history = []

    # AI Router
    mode = (req.mode or "fast").lower()

    if mode not in ("fast", "deep"):
        mode = "fast"

    result = router.answer(
        message,
        db,
        history=history,
        mode=mode,
        model=req.model or "auto",
        freellm_key=(
            (x_freellm_key or "").strip() or None
        ),
    )

    if not isinstance(result, dict):
        result = {
            "answer": (
                "Mujhe iska sahi jawab nahi pata. "
                "Dobara poochho ya kuch aur poochho!"
            ),
            "sources": [],
        }

    answer = result.get("answer", "")
    sources = result.get("sources", [])
    brain = result.get("brain")
    model_used = result.get("model_used")
    debug = result.get("debug")

    db.add(
        Message(
            conversation_id=conv.id,
            role="assistant",
            content=answer,
        )
    )
    db.commit()

    return {
        "answer": answer,
        "sources": sources,
        "conversation_id": conv.id,
        "mode": mode,
        "brain": brain,
        "debug": debug,
        "model_used": model_used,
    }


# =========================
# FILE UPLOAD
# =========================

IMAGE_EXTS = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


@app.post("/upload")
async def upload(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    data = await file.read()

    ext = os.path.splitext(
        file.filename or ""
    )[1].lower()

    if ext in IMAGE_EXTS:
        desc = router.describe_image(
            data,
            IMAGE_EXTS[ext],
        )

        if desc:
            save_memory(
                db,
                f"file:{file.filename}",
                desc[:20000],
            )

            return {
                "filename": file.filename,
                "chars": len(desc),
                "description": desc,
            }

        return {
            "filename": file.filename,
            "chars": 0,
            "description": None,
        }

    text = extract_text_from_upload(
        data,
        file.filename or "",
    )

    if (
        not text.startswith("PDF support")
        and not text.startswith("Sorry, sirf")
    ):
        save_memory(
            db,
            f"file:{file.filename}",
            text[:20000],
        )

    return {
        "filename": file.filename,
        "chars": len(text),
    }


# =========================
# MEMORY
# =========================

@app.get("/memories")
def list_memories(
    db: Session = Depends(get_db),
):
    memories = (
        db.query(Memory)
        .order_by(Memory.id.desc())
        .all()
    )

    return [
        {
            "id": m.id,
            "key": m.key,
            "value": m.value,
        }
        for m in memories
    ]


@app.post("/remember")
def remember(
    req: RememberRequest,
    db: Session = Depends(get_db),
):
    key = (req.key or "").strip()
    value = (req.value or "").strip()

    if not key or not value:
        raise HTTPException(
            status_code=400,
            detail="key aur value dono chahiye.",
        )

    mem = save_memory(db, key, value)

    return {
        "id": mem.id,
        "key": mem.key,
        "value": mem.value,
    }


# =========================
# CONVERSATIONS
# =========================

@app.get("/conversations")
def list_conversations(
    db: Session = Depends(get_db),
):
    convs = (
        db.query(Conversation)
        .order_by(Conversation.id.desc())
        .all()
    )

    return [
        {
            "id": c.id,
            "title": c.title,
        }
        for c in convs
    ]


# =========================
# NEW: RAMA TASK EXECUTOR
# =========================

@app.get("/abilities")
def list_abilities():
    """Return the abilities that the planner is allowed to use."""
    return {
        "abilities": [
            {"name": name, "description": description}
            for name, description in ABILITY_DESCRIPTIONS.items()
        ],
        "file_writes_enabled": os.getenv("RAMA_ALLOW_FILE_WRITE", "false").lower() == "true",
    }

@app.post("/tasks")
async def submit_task(req: TaskRequest):
    instruction = sanitize_input(req.instruction or req.task or "")

    if not instruction or len(instruction) > 1000:
        raise HTTPException(
            status_code=400,
            detail="Valid instruction required (max 1000 characters).",
        )

    abilities = req.abilities
    if abilities is not None:
        abilities = list(dict.fromkeys(abilities))
        unknown = [name for name in abilities if name not in ABILITY_DESCRIPTIONS]
        if unknown:
            raise HTTPException(status_code=400, detail=f"Unknown abilities: {', '.join(unknown)}")
    try:
        task = await create_execution(instruction, abilities)
        return task

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail="Task could not be created.",
        ) from exc


@app.get("/tasks/{task_id}")
def check_task(task_id: str):
    task = get_task(task_id)

    if not task:
        raise HTTPException(
            status_code=404,
            detail="Task not found.",
        )

    return task
