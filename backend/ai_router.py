"""Rama — AI router (SAIME wala proven flow).

Order (hamesha yahi):
1. Naam wale sawal — "tumhara naam kya hai" -> "Main Rama hoon";
   "mera naam kya hai" -> user_name memory se. Kabhi web search nahi.
2. Personal memory pehle — saved memory jawab de (>= 2 content words
   overlap) to web search BILKUL nahi.
3. Current/factual sawal — web_search + sources.
4. Warna BRAIN se jawab — pehle Qwen3.8-27B (Groq free tier), na chale to
   Gemini fallback (models ek ke baad ek try hote hain: 3.8 Flash, phir
   3.5 Flash-Lite, phir 2.5 Flash — jo mile wahi). Step by step, facts
   invent nahi karta. Chat tab se koi model chuna ho to pehle wahi try
   hota hai, fail ho to yahi order (autofall); jawab ke saath model_used
   aata hai (asli model id jisne jawab diya).
5. Brain na ho / fail ho — web search ya imaandaar "nahi pata".

Jawab me kabhi HTML entities (&#x27;) ya citation markers ([1], [12]) nahi aate.
Har external call try/except me hai — kuch bhi crash nahi karta.
"""
import json
import os
import re
import urllib.error
import urllib.request

try:
    from google import genai
    from google.genai import types
except Exception:  # google-genai install na ho to bhi app chalegi
    genai = None
    types = None

from memory import content_words, get_memory, search_memories
from security import get_api_key, get_groq_token, get_hf_token
from google_grounding import gemini_grounded_search
from web_search import clean_search_query, search_intent, web_search

# Gemini models, try karne ka order. gemini-2.0-flash band ho gaya hai
# ("no longer available") — isliye naye models pehle; jo mile wahi use hoga.
GEMINI_MODELS = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash"]

# Qwen brain — Groq free tier (OpenAI-compatible). Koi nayi dependency
# nahi — sirf stdlib urllib. GROQ_API_KEY Render env me set ho to Qwen
# pehle try hota hai, warna Gemini fallback.
# NOTE: HF Inference PAUSED hai — HF account me inference credits $0 hain,
# isliye HF router hamesha HTTP 400 deta hai ("not supported by any provider
# you have enabled"). Qwen ab Groq se chalega.
# Groq pe Qwen3-32B band ho gaya (July 2026) — isliye qwen3.8-27b use ho raha hai.
QWEN_MODEL = "qwen/qwen3.8-27b"
QWEN_ROUTER_URL = "https://api.groq.com/openai/v1/chat/completions"
# FreeLLMAPI hub (Chat tab ke picked model ke liye) — multi_agent.py wala
# FREELLM_BASE hi hai; key user ke phone se header me aati hai, yahan
# kabhi save nahi hoti, log me kabhi nahi aati.
FREELLM_BASE = os.getenv(
    "FREELLMAPI_BASE_URL", "https://freellmapi-2ac5.onrender.com"
).rstrip("/")
QWEN_SYSTEM = (
    "You are RAMA, an intelligent, helpful AI assistant. "
    "Answer accurately in Hindi, English or Hinglish."
)

# Koi specific model chuna ho to use "Rama" mat banao — model khud ki
# pehchan se jawab de (user ki demand: "jo model uske answers").
NEUTRAL_SYSTEM = (
    "You are a helpful AI assistant. "
    "Answer accurately in Hindi, English or Hinglish."
)

SYSTEM_PROMPT = (
    "You are Rama, a helpful AI assistant. "
    "Think step by step. "
    "Never invent facts, citations, URLs or statistics. "
    "If you do not know, say so honestly."
)

# Fast mode: seedha, short jawab. Deep mode: step-by-step detail reasoning.
FAST_PROMPT = SYSTEM_PROMPT + " Give a short, direct answer."
DEEP_PROMPT = (
    "You are Rama, a helpful AI assistant. "
    "Think step by step and explain in detail: break the problem into parts, "
    "show your reasoning, then give the final answer with examples where useful. "
    "Never invent facts, citations, URLs or statistics. "
    "If you do not know, say so honestly."
)

# Coding sawalon ke liye strong prompt — root cause + sahi code + samjhaya hua
CODING_PROMPT = (
    "You are RAMA, an expert senior software developer and debugger. "
    "For coding questions: find the root cause first, then give correct, "
    "complete, working code in a fenced code block, then a short explanation "
    "of what was wrong and how the fix works. Mention edge cases. "
    "Never invent APIs, functions or library features that do not exist. "
    "Answer in the same language as the question (Hindi/Hinglish/English), "
    "code comments in simple English."
)

# Copy-format: saaf, ready-to-copy jawab — koi extra baat nahi
COPY_INSTRUCTION = (
    "\n\nIMPORTANT FORMAT: The user wants copy-ready text. Output ONLY the "
    "final text they asked for — no greeting, no 'here is', no explanation "
    "before or after, no markdown headings. If it is code, output only the "
    "code block."
)


def _clean_answer(text: str) -> str:
    """HTML entities aur citation markers hatao."""
    if not text:
        return ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)  # Qwen thinking block
    text = re.sub(r"&#\w+;", "", text)
    text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = text.replace("&quot;", '"').replace("&#39;", "'").replace("&nbsp;", " ")
    text = re.sub(r"\[\d+\]", "", text)  # [1], [12] jaise citations
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _is_user_name_question(question: str) -> bool:
    """User apna naam poochh raha hai? ("mera naam kya hai" / "what is my name")"""
    low = question.lower()
    return bool(
        re.search(r"mera\s+naa?m\s+kya", low)
        or re.search(r"what\s+is\s+my\s+name", low)
        or re.search(r"what'?s\s+my\s+name", low)
    )


def _is_ai_name_question(question: str) -> bool:
    """AI ka naam/pehchan poochh raha hai? ("tumhara naam kya hai" / "what is your name" / "who are you")"""
    low = question.lower()
    return bool(
        re.search(r"tumhara\s+naa?m\s+kya", low)
        or re.search(r"aapka\s+naa?m\s+kya", low)
        or re.search(r"what\s+is\s+your\s+name", low)
        or re.search(r"what'?s\s+your\s+name", low)
        # "who are you" — sirf jab uske baad sawal khatm ho (punctuation/end),
        # warna "who are you talking about" galat pakda jayega
        or re.search(r"who\s+are\s+you\s*(?:[?.!]|$)", low)
        or re.search(r"\bwho\s+r\s+(u|you)\b", low)
        or re.search(r"what\s+are\s+you\s*(?:[?.!]|$)", low)
        or re.search(r"introduce\s+yourself\b", low)
        or re.search(r"tum\s+kaun\s+(ho|hai|hain)\b", low)
        or re.search(r"aap\s+kaun\s+(ho|hain)\b", low)
        or re.search(r"tu\s+kaun\s+hai\b", low)
        or re.search(r"tum\s+kya\s+ho\s*(?:[?.!]|$)", low)
        or re.search(r"apna\s+naam\s+batao\b", low)
    )


def _is_creator_question(question: str) -> bool:
    """RAMA ko kisne banaya — ye sawal? ("tumhe kisne banaya" / "who made you")
    Dhyaan: "Taj Mahal kisne banaya" / "Python kisne banaya" isme NAHI aane chahiye —
    isliye 'tumhe/tumko/aapko' ya 'you' ka hona zaroori hai."""
    low = question.lower()
    return bool(
        re.search(r"(tumhe|tumko|tujhe|aapko)\s+(kisne|kis\s+ne)\s+banaya", low)
        or re.search(r"kisne\s+banaya\s+(tumhe|tumko|tujhe|aapko)", low)
        or re.search(r"(tumhe|tumko|tujhe|aapko)\s+kisne\s+(develop|create|design)\s+kiya", low)
        or re.search(r"who\s+(made|created|built|developed|designed)\s+you\b", low)
        or re.search(r"who\s+is\s+your\s+(creator|developer|maker)\b", low)
        or re.search(r"\bwho\s+made\s+u\b", low)
        or re.search(r"tumhara\s+(creator|developer)\b", low)
        or re.search(r"tum\s+kisne\s+banaya", low)
    )


def _is_greeting(question: str) -> bool:
    """Natural greeting? ("hello" / "hi" / "namaste" — poora message greeting ho)."""
    low = re.sub(r"[^\w\s]", "", question.lower()).strip()
    greetings = {
        "hi", "hii", "hello", "helo", "hey", "hlo",
        "namaste", "namaskar", "namaste ji",
        "good morning", "good afternoon", "good evening",
        "salam", "salaam", "ram ram", "radhe radhe",
    }
    return low in greetings


def _needs_fresh_info(question: str) -> bool:
    """Sawal ko web search chahiye? (web_search.search_intent se)"""
    return bool(search_intent(question)["needs_search"])


def _sources_summary(results) -> str:
    """Brain na chale to sources ka saaf, padhne layak summary —
    sirf pehla snippet chipkane se behtar."""
    lines = []
    for r in (results or [])[:4]:
        title = (r.get("title") or "").strip()
        snippet = _clean_answer(r.get("snippet") or "")
        source = (r.get("source") or "").strip()
        if not (title or snippet):
            continue
        head = f"• {title}" if title else "•"
        if source:
            head += f" ({source})"
        lines.append(head + (f"\n  {snippet[:300]}" if snippet else ""))
    if not lines:
        return "Mujhe iska sahi jawab nahi pata. Dobara poochho ya kuch aur poochho!"
    return "Web sources se ye mila:\n\n" + "\n\n".join(lines)


class _ThinkFilter:
    """Streaming me <think>...</think> block ko rokta hai — user ko sirf
    asli jawab dikhta hai, model ki andar ki soch nahi."""

    def __init__(self):
        self._buf = ""
        self._in_think = False
        self._decided = False  # shuru me think aayega ya nahi, pakka ho gaya?

    def feed(self, chunk: str) -> str:
        if self._decided and not self._in_think:
            return chunk
        self._buf += chunk
        out = ""
        while True:
            if not self._decided:
                stripped = self._buf.lstrip()
                if not stripped:
                    return out
                if stripped.startswith("<think>"):
                    self._in_think = True
                    self._decided = True
                    self._buf = stripped[len("<think>"):]
                    continue
                if "<think>".startswith(stripped) and len(stripped) < len("<think>"):
                    return out  # aur data ka wait karo
                self._decided = True
                out += self._buf
                self._buf = ""
                return out
            if self._in_think:
                idx = self._buf.find("</think>")
                if idx < 0:
                    # tag aadha kata ho sakta hai — aakhri hissa rakho
                    self._buf = self._buf[-10:]
                    return out
                self._buf = self._buf[idx + len("</think>"):]
                self._in_think = False
                out += self._buf.lstrip("\n")
                self._buf = ""
                return out
            return out

    def flush(self) -> str:
        if self._in_think:
            return ""
        out, self._buf = self._buf, ""
        return out


class AIRouter:
    def __init__(self):
        self._client = None
        self._last_qwen_error = None
        self._last_gemini_error = None
        self._last_freellm_error = None

    @staticmethod
    def _safe_err(e):
        """Error ko chhota + safe rakho — token/key kabhi isme na aaye."""
        s = str(e)[:120]
        for secret in (get_api_key(), get_hf_token(), get_groq_token()):
            if secret:
                s = s.replace(secret, "***")
        return s or type(e).__name__

    def _get_client(self):
        """Gemini client (lazy — key ho to hi banao)."""
        if genai is None:
            self._last_gemini_error = "no genai lib"
            return None
        if self._client is None:
            key = get_api_key()
            if not key:
                self._last_gemini_error = "no key"
                return None
            try:
                self._client = genai.Client(api_key=key)
            except Exception as e:
                self._last_gemini_error = self._safe_err(e)
                return None
        return self._client

    def _ask_gemini_one(self, prompt: str, model: str, max_tokens: int = 800):
        """Ek Gemini model se jawab lo; fail ho to None."""
        client = self._get_client()
        if client is None:
            return None
        try:
            kwargs = {}
            if types is not None:
                try:
                    kwargs["config"] = types.GenerateContentConfig(
                        max_output_tokens=max_tokens)
                except Exception:
                    kwargs = {}
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    **kwargs,
                )
            except TypeError:
                # Purana SDK / mock config nahi leta — bina config ke chalao
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                )
            text = (resp.text or "").strip()
            if text:
                self._last_gemini_error = None
                return text
            self._last_gemini_error = "empty response"
            return None
        except Exception as e:
            self._last_gemini_error = self._safe_err(e)
            return None

    def _ask_gemini(self, prompt: str, skip=(), max_tokens: int = 800):
        """Gemini se jawab lo (models ek ke baad ek try hote hain);
        sab fail hon to (None, None).
        Returns (text_or_None, model_used_or_None)."""
        for model in GEMINI_MODELS:
            if model in (skip or ()):
                continue
            try:
                text = self._ask_gemini_one(prompt, model, max_tokens=max_tokens)
            except TypeError:
                text = self._ask_gemini_one(prompt, model)
            if text:
                return text, model
        return None, None

    def describe_image(self, data: bytes, mime: str):
        """Photo ko Gemini se describe karwao (vision — Qwen text-only hai);
        fail ho to None (wajah _last_gemini_error me)."""
        client = self._get_client()
        if client is None or types is None:
            return None
        last_err = None
        for model in GEMINI_MODELS:
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=[
                        types.Part.from_bytes(data=data, mime_type=mime),
                        "Is photo ko detail me describe karo — Hindi/Hinglish me, "
                        "ek friendly assistant ki tarah. Photo me kya dikh raha hai, "
                        "kaun/kaise log ya cheezein hain, aur mahaul kaisa hai — sab batao.",
                    ],
                )
                text = (resp.text or "").strip()
                if text:
                    self._last_gemini_error = None
                    return text
                last_err = "empty response"
            except Exception as e:
                last_err = self._safe_err(e)
        self._last_gemini_error = last_err
        return None

    def _ask_qwen(self, prompt: str, system: str = None, max_tokens: int = 800):
        """Qwen se jawab lo. Local OpenAI-compatible server preferred hai jab
        LOCAL_LLM_BASE_URL set ho; warna Groq Qwen3.8-27B. Fail ho ya token
        na ho to None (wajah _last_qwen_error me). system=None -> RAMA
        identity (auto mode); system diya ho to wahi (picked-model mode)."""
        local_base = os.getenv("LOCAL_LLM_BASE_URL", "").strip().rstrip("/")
        if local_base:
            body = {
                "model": os.getenv("LOCAL_LLM_MODEL", "qwen2.5:27b"),
                "messages": [
                    {"role": "system", "content": system or QWEN_SYSTEM},
                    {"role": "user", "content": prompt},
                ],
                "max_tokens": max_tokens,
                "temperature": 0.7,
            }
            headers = {"Content-Type": "application/json", "User-Agent": "RAMA/1.0"}
            local_key = os.getenv("LOCAL_LLM_API_KEY", "").strip()
            if local_key:
                headers["Authorization"] = f"Bearer {local_key}"
            req = urllib.request.Request(
                local_base + "/chat/completions",
                data=json.dumps(body).encode(), headers=headers, method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read().decode())
                text = (data["choices"][0]["message"]["content"] or "").strip()
                if text:
                    self._last_qwen_error = None
                    return text
                self._last_qwen_error = "local model returned empty response"
            except Exception as e:
                self._last_qwen_error = self._safe_err(e)
            return None
        token = get_groq_token()
        if not token:
            self._last_qwen_error = "no token"
            return None
        body = {
            "model": QWEN_MODEL,
            "messages": [
                {"role": "system", "content": system or QWEN_SYSTEM},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": max_tokens,
            "temperature": 0.7,
            "top_p": 0.8,
            # NOTE: Groq ko "provider" field nahi chahiye (HF router wala field
            # tha). Qwen3.8-27B thinking model hai — <think> block aaye to
            # _clean_answer use hata deta hai.
        }
        req = urllib.request.Request(
            QWEN_ROUTER_URL,
            data=json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                # NOTE: Groq Cloudflare ke peeche hai — Python-urllib ka default
                # User-Agent 403 (error 1010) deta hai, isliye apna UA bhejte hain.
                "User-Agent": "RAMA/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                data = json.loads(resp.read().decode())
            text = (data["choices"][0]["message"]["content"] or "").strip()
            if text:
                self._last_qwen_error = None
                return text
            self._last_qwen_error = "empty response"
            return None
        except urllib.error.HTTPError as e:
            # Groq ka error body (jaise {"error": "..."}) — asli wajah isme hoti hai
            detail = ""
            try:
                detail = e.read().decode()[:200]
            except Exception:
                detail = ""
            self._last_qwen_error = self._safe_err(
                f"HTTP Error {e.code}: {detail or e.reason}"
            )
            return None
        except Exception as e:
            self._last_qwen_error = self._safe_err(e)
            return None

    def _ask_qwen_stream(self, prompt: str, system: str = None,
                         max_tokens: int = 800, on_delta=None):
        """Qwen se STREAMING jawab — token aate hi on_delta(text) bulata hai,
        taaki user ko jawab banta hua dikhe (perceived speed). <think> block
        stream me nahi bheja jata. Poora text return hota hai; fail pe None."""
        token = get_groq_token()
        if not token:
            self._last_qwen_error = "no token"
            return None
        body = {
            "model": QWEN_MODEL,
            "messages": [
                {"role": "system", "content": system or QWEN_SYSTEM},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": max_tokens,
            "temperature": 0.7,
            "top_p": 0.8,
            "stream": True,
        }
        req = urllib.request.Request(
            QWEN_ROUTER_URL,
            data=json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "User-Agent": "RAMA/1.0",
            },
            method="POST",
        )
        think = _ThinkFilter()
        parts = []
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                        delta = (chunk["choices"][0].get("delta") or {}).get("content") or ""
                    except Exception:
                        continue
                    if not delta:
                        continue
                    visible = think.feed(delta)
                    if visible:
                        parts.append(visible)
                        if on_delta:
                            try:
                                on_delta(visible)
                            except Exception:
                                pass
            tail = think.flush()
            if tail:
                parts.append(tail)
                if on_delta:
                    try:
                        on_delta(tail)
                    except Exception:
                        pass
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode()[:200]
            except Exception:
                detail = ""
            self._last_qwen_error = self._safe_err(
                f"HTTP Error {e.code}: {detail or e.reason}")
            return None
        except Exception as e:
            self._last_qwen_error = self._safe_err(e)
            return None
        text = "".join(parts).strip()
        if text:
            self._last_qwen_error = None
            return text
        self._last_qwen_error = "empty stream"
        return None

    def _ask_freellmapi(self, key: str, model: str, prompt: str, system: str = None,
                        max_tokens: int = 800):
        """FreeLLMAPI hub se ek model se jawab lo (Chat tab ka picked model);
        fail ho to None. Key kabhi log nahi hoti — yahan kuch log hota hi nahi.
        system=None -> RAMA identity; system diya ho to model apni pehchan se
        jawab deta hai (picked-model mode)."""
        if not key or not model:
            self._last_freellm_error = "no freellm key"
            return None
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": system or QWEN_SYSTEM},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": max_tokens,
            "temperature": 0.7,
        }
        # Sota hua FreeLLMAPI server (Render free) pehli call pe ~50s le sakta
        # hai ya 502/503 deta hai — 502/503/504 pe ek retry (server jag raha
        # hota hai). 401/403 = key galat/purani — retry bekaar, saaf message.
        for attempt in range(2):
            req = urllib.request.Request(
                FREELLM_BASE + "/v1/chat/completions",
                data=json.dumps(body).encode(),
                headers={
                    "Authorization": "Bearer " + key,
                    "Content-Type": "application/json",
                    "User-Agent": "RAMA/1.0",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=55) as resp:
                    data = json.loads(resp.read().decode())
                text = (data["choices"][0]["message"]["content"] or "").strip()
                if text:
                    self._last_freellm_error = None
                    return text
                self._last_freellm_error = "empty response"
                return None
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    self._last_freellm_error = (
                        "FreeLLMAPI key galat hai ya purani/expire ho gayi "
                        f"(HTTP {e.code}) — RAMA Settings me nayi unified key daalo.")
                    return None
                if e.code in (502, 503, 504) and attempt == 0:
                    self._last_freellm_error = "server jag raha hai, dobara try"
                    continue
                self._last_freellm_error = f"HTTP {e.code}"
                return None
            except Exception as e:
                # Timeout/connection — server so raha ho sakta hai
                self._last_freellm_error = self._safe_err(e).replace(key, "***")
                return None
        return None

    def _call_qwen(self, prompt, system=None, max_tokens=800, on_delta=None):
        """Qwen call — on_delta ho to streaming, warna normal.
        (Purane test mocks sirf (prompt, system) lete hain — TypeError pe
        bina max_tokens ke dobara try, taaki signature badalne se kuch toote na.)"""
        if on_delta is not None:
            try:
                return self._ask_qwen_stream(prompt, system=system,
                                             max_tokens=max_tokens,
                                             on_delta=on_delta)
            except TypeError:
                pass
        try:
            return self._ask_qwen(prompt, system=system, max_tokens=max_tokens)
        except TypeError:
            return self._ask_qwen(prompt, system=system)

    def _ask_brain(self, prompt: str, model: str = "auto", freellm_key: str = None,
                   system: str = None, max_tokens: int = 800, on_delta=None):
        """Brain — (answer_or_None, model_used_or_None).
        model="auto" (Best/autofall): Qwen pehle, phir Gemini (EXISTING behavior).
        Specific model: pehle wahi try karo; fail ho to auto chain (autofall).
        Jo model abhi fail hua, use auto chain me dobara try nahi karte.
        model_used HAMESHA asli model id hai jisne jawab diya.
        system: picked-model mode me neutral system (model apni pehchan se
        jawab de); None -> RAMA identity (auto mode).
        on_delta: Qwen streaming ke liye (token aate hi bulata hai)."""
        self._last_freellm_error = None
        want = (model or "auto").strip()
        tried_qwen = False
        tried_gemini = set()
        if want and want.lower() != "auto":
            base = want.lower().split("/")[-1]
            if base == "qwen3.8-27b":
                tried_qwen = True
                ans = self._call_qwen(prompt, system=system,
                                      max_tokens=max_tokens, on_delta=on_delta)
                if ans:
                    return ans, QWEN_MODEL
            elif base in GEMINI_MODELS:
                tried_gemini.add(base)
                try:
                    ans = self._ask_gemini_one(prompt, base, max_tokens=max_tokens)
                except TypeError:
                    ans = self._ask_gemini_one(prompt, base)
                if ans:
                    return ans, base
            elif freellm_key:
                try:
                    ans = self._ask_freellmapi(freellm_key, want, prompt,
                                               system=system,
                                               max_tokens=max_tokens)
                except TypeError:
                    ans = self._ask_freellmapi(freellm_key, want, prompt,
                                               system=system)
                if ans:
                    return ans, want
            else:
                # FreeLLMAPI model chuna, par key nahi bheji gayi — auto chain
                # pe jao, aur wajah debug me rakho.
                self._last_freellm_error = "no freellm key"
        # Auto chain: Qwen pehle (agar abhi try nahi hua), phir Gemini.
        if not tried_qwen:
            ans = self._call_qwen(prompt, system=system,
                                  max_tokens=max_tokens, on_delta=on_delta)
            if ans:
                return ans, QWEN_MODEL
        try:
            ans, used = self._ask_gemini(prompt, skip=tried_gemini,
                                         max_tokens=max_tokens)
        except TypeError:
            ans, used = self._ask_gemini(prompt, skip=tried_gemini)
        if ans:
            return ans, used
        return None, None

    def ask_text(self, prompt: str, system: str = None,
                 max_tokens: int = 1200, clean: bool = True):
        """Task executor / research ke liye seedha brain call (auto chain:
        Qwen -> Gemini). Returns (text_or_None, model_used_or_None).
        clean=False code ke liye hai — warna a[1] jaise code hisse
        citation samajh ke kat jayenge; sirf <think> block hat-ta hai."""
        text, used = self._ask_brain(prompt, model="auto", system=system,
                                     max_tokens=max_tokens)
        if text:
            if clean:
                return _clean_answer(text), used
            return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip(), used
        return None, None

    def _brain_out(self, answer: str, sources, model_used):
        """Brain ke jawab ko response dict banao: coarse 'brain' label
        ('qwen' | 'gemini' | None) + exact 'model_used' id + debug notes."""
        if model_used == QWEN_MODEL:
            brain = "qwen"
        elif (model_used or "").startswith("gemini-"):
            brain = "gemini"
        else:
            brain = None
        out = {"answer": _clean_answer(answer), "sources": sources,
               "brain": brain, "model_used": model_used}
        debug = {}
        if brain == "gemini" and self._last_qwen_error:
            debug["qwen"] = self._last_qwen_error
        if self._last_freellm_error:
            debug["freellm"] = self._last_freellm_error
        if debug:
            out["debug"] = debug
        return out

    def answer(self, question: str, db, history=None, mode: str = "fast",
               model: str = "auto", freellm_key: str = None,
               on_activity=None, on_delta=None) -> dict:
        """Sawal ka jawab do -> {answer, sources, brain, model_used, activity, debug?}.
        mode: fast | deep. model: "auto" (Best/autofall — Qwen pehle) ya koi
        model id (pehle wahi, fail ho to autofall). freellm_key: FreeLLMAPI
        unified key (header se aati hai, kabhi save nahi hoti).
        Picked model: koi fixed RAMA text / memory shortcut / web snippet
        nahi — model khud apni pehchan se jawab deta hai (neutral prompt).
        on_activity(stage, label, detail): live progress (thinking/searching/
        sources/analysing/generating/processing) — frontend ko dikhta hai.
        on_delta(text): Qwen streaming token (jawab banta hua dikhta hai)."""
        activity = []

        def emit(stage, label, detail=""):
            event = {"stage": stage, "label": label}
            if detail:
                event["detail"] = detail
            activity.append(event)
            if on_activity:
                try:
                    on_activity(stage, label, detail)
                except Exception:
                    pass

        def done(result):
            result.setdefault("activity", activity)
            return result

        question = (question or "").strip()
        if not question:
            return done({"answer": "Kuch poochho to sahi! 😊", "sources": []})
        emit("thinking", "Soch raha hoon…")
        # Picked model (Best nahi): model khud jawab de — koi fixed RAMA text
        # nahi, koi memory shortcut nahi, aur "You are RAMA" prompt bhi nahi.
        picked = bool(model) and model.strip().lower() != "auto"
        intent = search_intent(question)
        if picked:
            system_prompt = NEUTRAL_SYSTEM
        elif intent["code"]:
            system_prompt = CODING_PROMPT
        else:
            system_prompt = DEEP_PROMPT if mode == "deep" else FAST_PROMPT
        if intent["copy_format"]:
            system_prompt = system_prompt + COPY_INSTRUCTION
        # Coding/deep jawab lambe hote hain; fast chat chhota aur tez
        max_tokens = 1600 if (intent["code"] or mode == "deep") else 700

        # 1a. AI ka naam poochh raha hai (sirf auto mode me fixed jawab)
        if not picked and _is_ai_name_question(question):
            return done({"answer": "Main Rama hoon. 😊 Tumhara AI dost!", "sources": []})

        # 1a2. RAMA ko kisne banaya — fixed jawab, warna Qwen/Gemini alag-alag batate hain
        if not picked and _is_creator_question(question):
            return done({"answer": "Mujhe Satya ne banaya hai — main RAMA, unka AI assistant hoon. 😊", "sources": []})

        # 1b. User ka naam — memory se, kabhi web search nahi
        if not picked and _is_user_name_question(question):
            mem = get_memory(db, "user_name")
            if mem:
                return done({"answer": f"Tumhara naam {mem.value} hai. 😊", "sources": []})
            return done({
                "answer": "Mujhe tumhara naam abhi pata nahi. Batao — 'mera naam X hai' likh ke yaad kara do!",
                "sources": [],
            })

        # 1c. Natural greeting — friendly reply, no web search, no Gemini
        # (sirf auto mode; picked model khud greeting ka jawab dega)
        if not picked and _is_greeting(question):
            return done({
                "answer": "Hello! 👋 Kaise ho? Batao, main tumhari kya madad kar sakta hoon?",
                "sources": [],
            })

        # 2. Personal memory pehle — >= 2 content words match ho to seedha wahi jawab
        # (sirf auto mode; picked model khud jawab dega, memory se nahi;
        #  explicit search bola ho to memory shortcut nahi — web hi chalega)
        if not picked and not intent["explicit"]:
            try:
                memories = search_memories(db, question)
            except Exception:
                memories = []
            q_words = set(content_words(question))
            for mem in memories:
                hay_words = set(content_words(f"{mem.key} {mem.value}"))
                overlap = q_words & hay_words
                if len(overlap) >= 2:
                    emit("processing", "Yaad se jawab mila")
                    return done({"answer": _clean_answer(mem.value), "sources": []})

        # 3. Web search — explicit bola ho, current/factual ho, ya coding
        #    docs/error wala sawal ho. Sources se synthesis, citations ke saath.
        sources = []
        if intent["needs_search"]:
            query = clean_search_query(question)
            emit("searching", "Web pe search kar raha hoon…", query)
            # 11 Dec feature: Gemini Google Search grounding pehle try karo
            # (citations ke saath). Na chale (region/key) to neeche parallel
            # free web search chalega — jawab khaali nahi rahega.
            if not picked and not intent["code"] and not intent["copy_format"]:
                # Grounding ko sirf 6 second do — Gemini region/SDK hang ho
                # to jawab latakta tha (web search "kaam nahi karta" lagta
                # tha). Time khatm -> turant parallel web search pe jao.
                try:
                    from concurrent.futures import ThreadPoolExecutor
                    _ex = ThreadPoolExecutor(max_workers=1)
                    try:
                        grounded = _ex.submit(
                            gemini_grounded_search, question).result(timeout=6)
                    finally:
                        _ex.shutdown(wait=False, cancel_futures=True)
                except Exception:
                    grounded = None
                if grounded and grounded.get("answer"):
                    emit("sources", f"{len(grounded.get('sources', []))} sources mile",
                         "Google Search grounding")
                    emit("generating", "Jawab likh raha hoon…")
                    return done(self._brain_out(
                        grounded["answer"], grounded.get("sources", []),
                        grounded.get("model")))
            try:
                results = web_search(query, max_results=8, intent=intent)
            except Exception:
                results = []
            if results:
                sources = results
                emit("sources", f"{len(results)} sources mile",
                     ", ".join(sorted({r.get("source", "") for r in results
                                       if r.get("source")}))[:120])
                emit("analysing", "Sources ko padh ke jawab bana raha hoon…")
                web_text = "\n".join(
                    f"[{i + 1}] {r.get('title', '')} ({r.get('source', '')}): "
                    f"{r.get('snippet', '')}"
                    for i, r in enumerate(results[:6])
                )
                emit("generating", "Jawab likh raha hoon…")
                brain_answer, model_used = self._ask_brain(
                    f"{system_prompt}\n\n"
                    f"Web search results:\n{web_text}\n\n"
                    f"Question: {question}\n\n"
                    "Answer mainly from the search results above, in the same "
                    "language as the question (Hindi/Hinglish/English). "
                    "Combine facts from multiple sources when they agree; if "
                    "sources disagree, say so. Mention the source name "
                    "(like 'India Today ke mutabik') for key facts. "
                    "Do not invent facts, dates or numbers that are not in "
                    "the results. If the results do not contain the answer, "
                    "say so honestly.",
                    model=model, freellm_key=freellm_key,
                    system=NEUTRAL_SYSTEM if picked else None,
                    max_tokens=max_tokens, on_delta=on_delta,
                )
                if brain_answer:
                    return done(self._brain_out(brain_answer, sources, model_used))
                # Brain nahi chala to sources ka saaf summary do (sirf auto;
                # picked mode me snippet nahi — aage brain dobara try hoga)
                if not picked:
                    emit("processing", "Brain slow hai — sources ka summary de raha hoon")
                    return done({"answer": _sources_summary(results),
                                 "sources": sources})
            else:
                emit("sources", "Web pe kuch nahi mila — apne knowledge se jawab de raha hoon")

        # 4. Warna brain se jawab (Qwen pehle, Gemini fallback)
        history_text = ""
        if history:
            try:
                lines = []
                for h in history[-6:]:
                    role = h.get("role", "user")
                    content = h.get("content", "")
                    lines.append(f"{role}: {content}")
                history_text = "\n".join(lines)
            except Exception:
                history_text = ""
        prompt = system_prompt + "\n\n"
        if history_text:
            prompt += f"Conversation so far:\n{history_text}\n\n"
        prompt += (
            f"Question: {question}\n\n"
            "Answer in the same language as the question (Hindi/Hinglish/English)."
        )
        emit("generating", "Jawab likh raha hoon…")
        brain_answer, model_used = self._ask_brain(
            prompt, model=model, freellm_key=freellm_key,
            system=NEUTRAL_SYSTEM if picked else None,
            max_tokens=max_tokens, on_delta=on_delta,
        )
        if brain_answer:
            return done(self._brain_out(brain_answer, sources, model_used))

        # 5. Last fallback — web search ya imaandaar "nahi pata"
        # Picked mode: chuna hua model + autofall sab fail — koi snippet nahi,
        # saaf batao ki model nahi chala (key galat ho to wahi batao).
        if picked:
            debug = {"qwen": self._last_qwen_error, "gemini": self._last_gemini_error}
            if self._last_freellm_error:
                debug["freellm"] = self._last_freellm_error
            if self._last_freellm_error and "key galat" in self._last_freellm_error:
                answer_text = (self._last_freellm_error
                               + " Tab tak Best (auto) mode chalega.")
            else:
                answer_text = ("Ye model abhi jawab nahi de pa raha. Dobara try karo, "
                               "ya Best (auto) pe wapas jao!")
            return done({"answer": answer_text, "sources": [], "debug": debug})
        if not sources:
            emit("searching", "Web pe search kar raha hoon…")
            try:
                sources = web_search(clean_search_query(question),
                                     max_results=8, intent=intent)
            except Exception:
                sources = []
        if sources:
            emit("processing", "Sources ka summary de raha hoon")
            return done({"answer": _sources_summary(sources), "sources": sources})
        debug = {"qwen": self._last_qwen_error, "gemini": self._last_gemini_error}
        if self._last_freellm_error:
            debug["freellm"] = self._last_freellm_error
        return done({
            "answer": "Mujhe iska sahi jawab nahi pata. Dobara poochho ya kuch aur poochho!",
            "sources": [],
            "debug": debug,
        })
