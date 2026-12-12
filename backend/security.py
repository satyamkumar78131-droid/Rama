"""Rama — security helpers.

- API keys sirf env se (backend/.env file se bhi load hoti hain) —
  code me kabhi hardcode nahi.
- Input sanitize: strip + max 4000 chars
- CORS: sirf RAMA frontend (Vercel) + localhost. Env CORS_ORIGINS
  (comma-separated) se badla ja sakta hai. Pehle "*" tha — koi bhi
  website user ke browser se RAMA API bula sakti thi, ab nahi.
"""
import os

from dotenv import load_dotenv
from fastapi import HTTPException

load_dotenv()

_DEFAULT_ORIGINS = [
    "https://rama-iota.vercel.app",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
]


def _cors_origins():
    env = os.getenv("CORS_ORIGINS", "").strip()
    if env:
        origins = [o.strip().rstrip("/") for o in env.split(",") if o.strip()]
        if origins:
            return origins
    return list(_DEFAULT_ORIGINS)


CORS_ORIGINS = _cors_origins()

# Har response pe ye headers — clickjacking/MIME-sniffing se bachav,
# aur API jawab cache me na rahe (conversations private hain).
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


def get_api_key() -> str:
    """GEMINI_API_KEY env se lo; na ho to empty string."""
    return os.getenv("GEMINI_API_KEY", "").strip()


def get_hf_token() -> str:
    """HF_TOKEN env se lo (Hugging Face Inference — PAUSED: account me inference
    credits $0 hain, isliye HF router hamesha 400 deta hai); na ho to empty string."""
    return os.getenv("HF_TOKEN", "").strip()


def get_freellm_key(header_key: str = "") -> str:
    """FreeLLMAPI unified key: phone Settings header pehle, warna server
    env FREELLMAPI_UNIFIED_KEY (Render dashboard me ek baar set karo —
    phir phone me key daalna optional hai). Value kabhi log nahi hoti."""
    return (header_key or "").strip() or os.getenv(
        "FREELLMAPI_UNIFIED_KEY", "").strip()


def get_groq_token() -> str:
    """GROQ_API_KEY env se lo (Groq free tier — Qwen brain ke liye); na ho to empty string."""
    return os.getenv("GROQ_API_KEY", "").strip()


def check_api_key() -> bool:
    """Key set hai ya nahi."""
    return bool(get_api_key())


def require_key() -> str:
    """Key chahiye — na ho to 500 error (frontend ko saaf message milega)."""
    key = get_api_key()
    if not key:
        raise HTTPException(
            status_code=500,
            detail="GEMINI_API_KEY set nahi hai. backend/.env me apni Gemini key daalo.",
        )
    return key


def sanitize_input(text: str, max_chars: int = 4000) -> str:
    """User input saaf karo: strip + max chars (abuse rokne ke liye)."""
    if not text:
        return ""
    text = str(text).strip()
    if len(text) > max_chars:
        text = text[:max_chars]
    return text
