"""Rama — capabilities + connectors status (imaandaar list).

Jo sach me chalta hai wahi "available" hai. Jo setup maangta hai wo
"setup_required", jo free/official tareeke se ho hi nahi sakta wo
"not_available" — wajah ke saath. Koi fake "connected" state nahi.
"""

from security import get_api_key, get_freellm_key, get_groq_token


def _feature(fid, name, status, detail, endpoint=None):
    item = {"id": fid, "name": name, "status": status, "detail": detail}
    if endpoint:
        item["endpoint"] = endpoint
    return item


def capabilities() -> dict:
    qwen = bool(get_groq_token())
    gemini = bool(get_api_key())
    freellm_env = bool(get_freellm_key())
    brain_status = "available" if (qwen or gemini) else "setup_required"
    brain_detail = (
        "Qwen (Groq) pehle, Gemini fallback — dono server keys se."
        if qwen and gemini else
        "Qwen (Groq) chal raha hai; Gemini key set nahi hai."
        if qwen else
        "Gemini chal raha hai; Qwen (Groq) key set nahi hai."
        if gemini else
        "Koi brain key set nahi hai (GROQ_API_KEY / GEMINI_API_KEY) — "
        "web search aur local jawab phir bhi chalenge."
    )
    features = [
        _feature("chat", "AI Chat (Qwen → Gemini)", brain_status,
                 brain_detail, "POST /chat, POST /chat/stream"),
        _feature("live_activity", "Live activity (thinking/searching/…)",
                 "available",
                 "Chat stream me har step live dikhta hai; Qwen jawab "
                 "token-by-token stream hota hai.",
                 "POST /chat/stream"),
        _feature("web_search", "Web Search", "available",
                 "Bing + Google News + Wikipedia + DuckDuckGo parallel; "
                 "coding sawal pe GitHub + Hacker News bhi. Bina API key, free.",
                 "POST /chat (auto), POST /research"),
        _feature("research", "Multi-source Research", "available",
                 "Kai reliable sources se analysis + synthesis, sources ke "
                 "saath. (200 sources ka daava nahi — jitne free sources "
                 "mile, utne.)", "POST /research"),
        _feature("url_reader", "URL Reader", "available",
                 "Kisi bhi public web page ka text/title/links padhta hai. "
                 "Login ke peeche wala content nahi khulta.",
                 "POST /read-url"),
        _feature("task_executor", "Task Executor", "available",
                 "Research, URL padhna, code error-check, design/app/website "
                 "code banana, summary, security scan, automation plan — "
                 "live steps ke saath. Remote PC/device control nahi hai "
                 "(PC hi nahi hai, aur suraksha ke liye arbitrary shell "
                 "nahi chalaya jata).",
                 "POST /tasks/execute, GET /tasks/{job_id}"),
        _feature("coding", "Coding / Debug madad", brain_status,
                 "Code likhna, error ki wajah + fixed code, GitHub sources "
                 "ke saath. Multi-agent code mode bhi hai (Planner → Coder "
                 "→ Reviewer → Tester).",
                 "POST /chat, POST /multi-agent/run (mode=code)"),
        _feature("multi_agent", "Multi-Agent (4 models)",
                 "available" if freellm_env else "setup_required",
                 "Server env FREELLMAPI_UNIFIED_KEY set hai — phone me key "
                 "daalna optional hai. Judge best jawab chunta hai; group "
                 "discussion mode bhi hai."
                 if freellm_env else
                 "FreeLLMAPI unified key chahiye — RAMA Settings me daalo, "
                 "ya server env FREELLMAPI_UNIFIED_KEY ek baar set karo "
                 "(phir phone entry optional). Judge best jawab chunta hai; "
                 "group discussion mode bhi hai.",
                 "POST /multi-agent/run"),
        _feature("models_picker", "Models Picker", "available",
                 "Live model list — jo model sach me chalta hai wahi dikhta "
                 "hai; chuna hua model apni pehchan se jawab deta hai.",
                 "GET /multi-agent/chat-models"),
        _feature("memory", "Permanent Memory", "available",
                 "Supabase me save hoti hai — server restart ke baad bhi "
                 "yaad rehti hai. Conversations kisi ke saath share nahi "
                 "hoti; koi sharing endpoint hai hi nahi.",
                 "GET /memories, POST /remember"),
        _feature("voice", "Live Voice Baat", "available",
                 "Phone ke browser ki speech recognition + voice se — "
                 "backend ko alag se kuch nahi chahiye. Visualizer me "
                 "chehra nahi aata (user rule)."),
        _feature("image_understand", "Photo Samajhna", 
                 "available" if gemini else "setup_required",
                 "Photo upload karo, Gemini vision describe karta hai."
                 if gemini else
                 "Photo describe karne ke liye Gemini key chahiye.",
                 "POST /upload"),
        _feature("image_generation", "Image Generation", "available",
                 "Video tab me prompt se AI photo banta hai (free "
                 "Pollinations route) aur usi se motion clip bhi. Backend "
                 "direct image route nahi hai; multi-agent hub se free "
                 "image model mile to wo bhi chal sakta hai."),
        _feature("video_generation", "Video Generation", "setup_required",
                 "Multi-agent video mode: CogVideoX Flash (FreeLLMAPI key "
                 "chahiye), chhoti clip (5-10 sec). 60 minute / 60 FPS / "
                 "3D-4D video free me possible nahi hai.",
                 "POST /multi-agent/run (mode=video)"),
        _feature("design", "Portfolio/Website/App Design code", brain_status,
                 "Task executor design ka poora HTML/CSS/JS code bana deta "
                 "hai — copy karke use karo. APK banana ho to website ko "
                 "PWA bana ke install karna sabse aasan free tareeka hai.",
                 "POST /tasks/execute (kind=design)"),
        _feature("security_scan", "Fraud/Spam/Link Check", "available",
                 "Message/link paste karo — fraud ke signs check hote hain. "
                 "Ye phone ka full scan nahi hai.",
                 "POST /security/analyze"),
        _feature("automation", "Task Automation Plan", "available",
                 "Instant reply / FAQ / automation ka plan + ready templates "
                 "banta hai. Asli auto-reply official tools se hi hoga "
                 "(neeche connectors dekho).",
                 "POST /tasks/execute (kind=automation)"),
        _feature("speed", "Response Speed", "limited",
                 "Free server (Render) so jata hai — pehla jawab jaghne me "
                 "15-50 second le sakta hai. Uske baad chat aam taur pe "
                 "kuch seconds me aata hai, streaming ke saath. "
                 "1 second / millisecond me poora jawab guarantee nahi hai "
                 "— koi bhi free LLM itna fast nahi hota."),
        _feature("remote_pc", "Remote PC Control", "not_available",
                 "Remote PC/screen control nahi hai — koi PC connected nahi "
                 "hai, aur bina PC ke ye possible nahi. Tasks RAMA server "
                 "par hi chalte hain (task executor)."),
        _feature("device_scan", "Device Security Scan", "not_available",
                 "Backend phone ko scan nahi kar sakta. Phone ke liye "
                 "Play Protect se scan karo; message/link check yahan hota hai."),
        _feature("voice_clone", "Satya ki Voice Clone", "not_available",
                 "Backend me voice clone nahi hai. Jawab phone ki normal "
                 "voice se suna ja sakta hai."),
        _feature("barcode", "Barcode/QR padhna", "limited",
                 "Tools tab me camera/photo se barcode/QR padhta hai jahan "
                 "browser BarcodeDetector support karta hai (Chrome). "
                 "Support na ho to wahi saaf likha aata hai; text paste "
                 "karke bhi RAMA se samjha sakte ho."),
    ]
    return {
        "app": "RAMA",
        "features": features,
        "connectors": connectors_status()["connectors"],
        "notes": [
            "Sab kuch free hai — koi paid API/plan use nahi hota.",
            "FreeLLMAPI key sirf tumhare phone me rehti hai, server pe save nahi hoti.",
            "Conversations share karne ka koi feature/endpoint nahi hai.",
        ],
    }


def connectors_status() -> dict:
    """External connectors ki imaandaar status + safe next step."""
    connectors = [
        {
            "id": "whatsapp", "name": "WhatsApp",
            "status": "not_available",
            "detail": ("Unofficial WhatsApp automation (auto-reply bot) nahi "
                       "banaya jayega — number ban hone ka pakka risk hai. "
                       "Official WhatsApp Business API ke liye alag business "
                       "number + Meta verification chahiye, aur wahi number "
                       "phone app me band ho jata hai."),
            "next_step": ("Safe tareeka: WhatsApp Business app ke Away "
                          "Message / Greeting Message / Quick Replies use "
                          "karo. RAMA tumhe ready-to-paste message text bana "
                          "dega (task executor, kind=automation)."),
        },
        {
            "id": "instagram", "name": "Instagram",
            "status": "setup_required",
            "detail": ("Official tareeka Meta Business Suite / Instagram "
                       "Messaging tools hai (Welcome message, FAQ, Instant "
                       "Reply). RAMA backend seedha tumhare Instagram me "
                       "login karke message nahi bhejta — ye account ke "
                       "liye risk hai."),
            "next_step": ("Instagram app > Settings > Business tools > "
                          "Welcome message / FAQ set karo. RAMA se ready "
                          "text banwa ke paste kar do."),
        },
        {
            "id": "youtube", "name": "YouTube",
            "status": "setup_required",
            "detail": ("Video upload/title/description ke liye YouTube ka "
                       "official upload hi safe hai. Backend se auto-upload "
                       "ke liye Google OAuth + YouTube API quota chahiye — "
                       "abhi setup nahi hai."),
            "next_step": ("RAMA se title, description, hashtags banwao "
                          "(task executor), phir YouTube app se upload karo."),
        },
        {
            "id": "gmail", "name": "Gmail",
            "status": "setup_required",
            "detail": ("Gmail padhne/bhejne ke liye Google OAuth login "
                       "chahiye — abhi connected nahi hai. Password kabhi "
                       "mat do; sirf official Google sign-in hi safe hai."),
            "next_step": ("Abhi ke liye email ka text yahan paste karo — "
                          "RAMA summary/reply draft bana dega."),
        },
        {
            "id": "google_calendar", "name": "Google Calendar",
            "status": "setup_required",
            "detail": ("Calendar ke liye bhi Google OAuth chahiye — abhi "
                       "connected nahi hai."),
            "next_step": ("Reminder ka text RAMA se banwa ke phone ke "
                          "Calendar app me daal do."),
        },
        {
            "id": "inshot", "name": "InShot",
            "status": "not_available",
            "detail": ("InShot ka koi official free API nahi hai jisse RAMA "
                       "seedha timeline edit kar sake."),
            "next_step": ("Export/share workflow: RAMA se script, caption, "
                          "hashtags aur edit plan banwao, phir InShot app "
                          "me edit karke export karo."),
        },
        {
            "id": "capcut", "name": "CapCut",
            "status": "not_available",
            "detail": ("CapCut ka bhi official free timeline API nahi hai — "
                       "RAMA seedha CapCut project nahi bana sakta."),
            "next_step": ("Export/share workflow: RAMA se script/caption/"
                          "edit plan lo, CapCut me edit karo. Samidi video "
                          "editor app bhi tumhare paas hai."),
        },
    ]
    return {"connectors": connectors}
