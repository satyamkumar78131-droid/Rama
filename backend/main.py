"""RAMA — FastAPI backend with AI Chat + Task Executor."""

from typing import Optional
import glob
import os
import subprocess
import sys
import threading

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

# Task Executor
from task_executor import (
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


# =========================
# PLAYWRIGHT BROWSER INSTALL
# =========================

BROWSER_STATUS = {"state": "not_started", "detail": ""}


def _install_browser():
    """Download Chromium in background so the server starts fast."""
    BROWSER_STATUS["state"] = "installing"

    try:
        result = subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            capture_output=True,
            text=True,
            timeout=600,
        )

        BROWSER_STATUS["state"] = (
            "done" if result.returncode == 0 else "failed"
        )
        BROWSER_STATUS["detail"] = (
            (result.stdout or "") + (result.stderr or "")
        )[-1500:]

    except Exception as exc:
        BROWSER_STATUS["state"] = "failed"
        BROWSER_STATUS["detail"] = str(exc)


@app.on_event("startup")
def startup():
    init_db()
    threading.Thread(
        target=_install_browser,
        daemon=True,
    ).start()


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


class TaskRequest(BaseModel):
    instruction: str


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


@app.get("/browser-check")
def browser_check():
    """Debug: shows if Chromium is installed and where."""
    custom = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")

    paths = [
        "/opt/render/.cache/ms-playwright/*",
        "/opt/render/project/.cache/ms-playwright/*",
        "/root/.cache/ms-playwright/*",
    ]

    if custom and custom != "0":
        paths.append(os.path.join(custom, "*"))

    found = []
    for p in paths:
        found.extend(glob.glob(p))

    return {
        "install_status": BROWSER_STATUS["state"],
        "install_log": BROWSER_STATUS["detail"],
        "PLAYWRIGHT_BROWSERS_PATH": custom,
        "browsers_found": found,
    }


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
            role=