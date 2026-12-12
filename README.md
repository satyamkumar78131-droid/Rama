# Rama 🙏

Rama — apna AI chat app. FastAPI backend + React/Vite frontend. Zero se banaya gaya.

## Features

- **AI chat** — Gemini (gemini-2.0-flash) se jawab, step-by-step reasoning
- **Memory pehle** — saved yaadein (jaise "mera naam Satyam hai") web search se pehle aati hain; naam wale sawal kabhi web search nahi karte
- **Web search** — Gemini Google Search grounding with citations; DuckDuckGo + Wikipedia fallback
- **File upload** — .txt / .md / .csv padh ke memory me save karta hai (PDF support nahi hai)
- **Conversations + Memories** — SQLite me save hote hain, restart ke baad bhi rehte hain
- **Task Executor** — Qwen se structured plan banwa kar allowlisted abilities execute karta hai
- **Local Qwen support** — Ollama, llama.cpp server ya vLLM ke OpenAI-compatible endpoint se
- **GitHub search** — public repositories ko task ke through search karta hai

## Structure

```
Rama/
├── backend/        # FastAPI (Python)
│   ├── main.py
│   ├── requirements.txt
│   ├── .env.example
│   ├── database.py
│   ├── ai_router.py
│   ├── memory.py
│   ├── web_search.py
│   ├── file_reader.py
│   ├── security.py
│   └── task_executor.py
├── frontend/       # React + Vite
│   ├── package.json
│   ├── index.html
│   ├── vite.config.js
│   └── src/
│       ├── main.jsx
│       ├── App.jsx
│       ├── styles.css
│       └── components/
├── .gitignore
└── README.md
```

## Deploy

### Backend — Render (Free)
- Service: Rama (Python 3)
- Branch: main
- **Root Directory: backend**
- Build Command: `pip install -r requirements.txt`
- Start Command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
- Environment Variable: `GEMINI_API_KEY` (Render dashboard me daalo — kabhi GitHub pe mat daalo)
- Health check: `GET /health` → `{"status": "healthy"}`

### Frontend — Vercel
- Repository: Rama
- **Root Directory: frontend**
- Framework: Vite
- Environment Variable: `VITE_API_BASE_URL=https://rama-qw4a.onrender.com`

## Backend chalao (local)

```bash
cd backend
pip install -r requirements.txt
cp .env.example .env
# .env me keys daalo; local Qwen use karna ho to LOCAL_LLM_BASE_URL set karo
uvicorn main:app --reload --app-dir backend
```

Backend chalega: http://localhost:8000

## Frontend chalao

```bash
cd frontend
npm install
npm run dev
```

Frontend chalega: http://localhost:5173

## Notes

- Gemini key bina backend chalega, lekin AI jawab ke liye key chahiye (web search bina key ke bhi kaam karta hai).
- Prod me CORS origins ko restrict karo (backend/security.py me `CORS_ORIGINS`).

## Local Qwen ko task executor banana

Qwen ko Ollama me serve karne ke liye model download karke server chalao, phir
`backend/.env` me ye values set karo:

```env
LOCAL_LLM_BASE_URL=http://localhost:11434/v1
LOCAL_LLM_MODEL=qwen2.5:27b
RAMA_WORKSPACE=.
RAMA_ALLOW_FILE_WRITE=false
```

`LOCAL_LLM_BASE_URL` ko llama.cpp/vLLM ke OpenAI-compatible URL se bhi replace
kar sakte ho. Local model `/chat` ke answers aur `/tasks` ke plans dono ke liye
use hoga. Available abilities `GET /abilities` se dekho. Task submit karo:

```bash
curl -X POST http://localhost:8000/tasks \
  -H 'Content-Type: application/json' \
  -d '{"instruction":"Research the latest Python release","abilities":["web_research"]}'
```

Response me task id milegi; result ke liye `GET /tasks/<task_id>` poll karo.
Executor arbitrary shell commands nahi chalata. File writing default se disabled
hai; sirf trusted local setup me `RAMA_ALLOW_FILE_WRITE=true` karke enable karo.

App ke Chat tab se direct task bhejne ke liye `/task` command use karo:

```text
/task GitHub par FastAPI ke best repositories search karo
```

Rama Tasks tab khol kar instruction prefill karega. Wahan ability select karke
Run task dabao aur live progress/result dekho.

## Google Search grounding

Rama ka preferred Google search path Gemini API ke built-in Google Search
grounding tool ka use karta hai. Render Environment me sirf `GEMINI_API_KEY`
set karo. Search task ka result synthesized answer, source URLs, aur available
search metadata ke saath aata hai.

Google Custom Search JSON API ke `GOOGLE_SEARCH_API_KEY` aur
`GOOGLE_SEARCH_ENGINE_ID` settings ab deprecated hain. Naye projects ke liye
unhe configure karne ki zaroorat nahi hai. Gemini grounding available na ho to
Rama DuckDuckGo/Wikipedia fallback use karega, aur providers result na dein to
Google search link return karega.

## 12 Dec 2026 upgrade

- Live activity streaming (`POST /chat/stream`), glowing chat border and
  galactic RAMA startup animation.
- Web search with parallel free providers and sources; Gemini Google Search
  grounding is tried first for fresh questions when available.
- Tools tab: Task Executor (`/tasks/execute`), Research, Read URL,
  Security Check, Design Helper, Connectors, Capabilities, FAQ, APK
  guidance, GIF viewer, GLB info and barcode/QR where supported.
- The 11 Dec Tasks tab (`/abilities`, `POST /tasks`) is preserved.
- Details: `UPGRADE_2026-12-12.md`, requirements:
  `RAMA_REQUIREMENTS_2026-12-12.md`.

