"""Rama — web search (sirf Python stdlib, koi API key nahi, free sources).

Purana version sirf DuckDuckGo Instant Answer + Wikipedia summary pe tha —
news/coding sawalon pe aksar 0 results aate the. Ab kai providers PARALLEL
chalte hain, jo pehle/sahi jawab de wahi use hota hai:

1. Bing HTML results        — general web (news, docs, factual)
2. Google News RSS          — news/current sawalon ke liye
3. Wikipedia Search API     — factual/encyclopedia sawal
4. DuckDuckGo HTML + Instant — backup (kabhi-kabhi IP block ho jata hai)
5. GitHub repository search — coding/dev sawalon ke liye
6. Hacker News (Algolia)    — tech/coding discussion

Sab providers ek saath (ThreadPool), har ek ka chhota timeout, ek retry
sirf network error pe. Results dedupe + rank hote hain (query words ka
overlap + provider priority). Chhota in-memory cache (5 min) — same sawal
dobara poochhne pe turant jawab, server pe load kam.

web_search(query) -> list of {title, snippet, url, source}. Error pe [].
Koi provider fail ho to baaki chalte rehte hain — kuch crash nahi karta.
"""
import base64
import html as html_mod
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, wait

# Browser-jaisa UA — kuch search pages bot UA ko block kar dete hain.
BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
# Wikipedia/GitHub ko descriptive UA chahiye (robot policy) — browser UA pe
# Wikipedia 429 deta hai, isliye API calls pe ye wala.
API_UA = "RAMA/1.0 (personal AI assistant; free web search)"

PROVIDER_TIMEOUT = 6       # ek provider ke liye max wait (seconds)
OVERALL_DEADLINE = 9       # poori search ki deadline — iske baad jo mila wahi
CACHE_TTL = 300            # 5 minute cache
CACHE_MAX = 128

_cache = {}
_cache_lock = threading.Lock()

# Common Hindi/Hinglish words -> English (taaki Hindi sawal pe bhi web results milen)
HI_TO_EN = {
    "bharat": "India", "hindustan": "India", "rajdhani": "capital",
    "sabse bada": "largest", "sabse chhota": "smallest",
    "kitne": "how many", "kaun": "who", "kya hai": "what is",
    "mausam": "weather", "khabar": "news", "kimat": "price",
    "paani": "water", "aabadi": "population", "aaj": "today",
    "grah": "planet", "samundra": "ocean", "nadi": "river",
    "pahad": "mountain", "desh": "country", "duniya": "world",
    "sawal": "question", "jawab": "answer", "kitab": "book",
    "bada": "big", "chhota": "small", "purana": "old", "naya": "new",
    "ubalta": "boiling", "ubalti": "boiling", "jamta": "freezing",
    "mukhya mantri": "chief minister", "pradhan mantri": "prime minister",
    "rashtrapati": "president", "chunav": "election", "khel": "sports",
    "cricket match": "cricket match", "sona": "gold", "chandi": "silver",
    "petrol": "petrol", "diesel": "diesel",
}

_STOP = {
    "ki", "ka", "ke", "ko", "se", "me", "ne", "hai", "h", "kya", "kaun",
    "kab", "kahan", "kaise", "kyun", "yeh", "woh", "ye", "wo", "aur",
    "bhi", "toh", "to", "hi", "na", "nahi", "is", "the", "a", "an",
    "of", "in", "on", "what", "who", "when", "where", "how", "why",
    "which", "are", "was", "were", "do", "does",
    "kaunsa", "kaunsi", "kaunse", "konsa", "konsi", "kon",
    "kis", "kisko", "kiske", "kyaa", "kaisa", "kaisi", "par",
    "batao", "bata", "please", "plz", "mujhe", "tum", "aap",
}


def _translate_query(query: str) -> str:
    """Hindi/Hinglish sawal ko English search terms me badlo.
    "Bharat ki rajdhani kya hai?" -> "India capital".
    Word-boundary matching — substring nahi (warna "kaunsa" -> "whosa")."""
    out = query.lower()
    for hi, en in HI_TO_EN.items():
        if " " in hi:
            out = out.replace(hi, en)
    words = out.replace("?", " ").split()
    mapped = []
    for w in words:
        if w in HI_TO_EN:
            mapped.extend(HI_TO_EN[w].split())
        else:
            mapped.append(w)
    keep = [w for w in mapped if w not in _STOP]
    return " ".join(keep) or query


# --------------------------------------------------------------- intent

_EXPLICIT_SEARCH = re.compile(
    r"\b(search|google|web|internet|online|net)\b.{0,20}\b(karo|kar|karke|pe|par|se|me|check|dekho|dhundho|dhoondho|batao)\b"
    r"|\b(search karo|google karo|web pe|internet pe|online check|net pe dekho|search karke)\b"
    r"|\bsearch (for|the web|online)\b|\blook (it )?up\b|\bcheck online\b",
    re.I,
)

_NEWS_WORDS = {
    "news", "khabar", "headline", "headlines", "breaking", "taaza",
    "taza", "samachar", "update", "updates",
}
_FRESH_WORDS = {
    "aaj", "kal", "abhi", "latest", "news", "khabar", "mausam", "weather",
    "price", "rate", "kimat", "bhav", "score", "result", "parinam",
    "today", "current", "live", "abhi ka", "is samay", "2025", "2026",
    "recent", "recently", "new", "naya", "nayi",
}
_FACTUAL_RE = re.compile(
    r"\b(kya hai|what is|who is|kaun hai|capital|rajdhani|population|aabadi|"
    r"president|rashtrapati|prime minister|pradhan mantri|chief minister|"
    r"mukhya mantri|kitne|how many|how much|kab hua|when was|when did|"
    r"kahan hai|where is|kisne banaya|who made|who invented|founder|"
    r"ceo|height|weight|age of|umar)\b",
    re.I,
)
_CODE_WORDS = {
    "code", "coding", "python", "javascript", "typescript", "java", "c++",
    "html", "css", "react", "fastapi", "django", "flask", "node", "nodejs",
    "api", "bug", "error", "exception", "traceback", "debug", "function",
    "class", "variable", "loop", "array", "github", "repository", "repo",
    "library", "framework", "documentation", "docs", "install", "pip",
    "npm", "sql", "database", "algorithm", "program", "programming",
    "developer", "software", "app banana", "website banana", "script",
    "syntax", "compile", "runtime", "server", "backend", "frontend",
}
_COPY_RE = re.compile(
    r"\b(copy format|copy karne|copy kar|ready to copy|copy-paste|copy paste|"
    r"sirf text|sirf jawab|bina extra|plain text|copy ke liye|copy wala|"
    r"just the text|only the text|copy ready)\b",
    re.I,
)


def search_intent(question: str) -> dict:
    """Sawal ka intent: search chahiye? news? coding? copy-format?"""
    low = (question or "").lower()
    words = set(re.findall(r"[a-zA-Z0-9+#]+", low))
    explicit = bool(_EXPLICIT_SEARCH.search(low))
    news = bool(words & _NEWS_WORDS)
    fresh = bool(words & _FRESH_WORDS) or news
    factual = bool(_FACTUAL_RE.search(low))
    code = bool(words & _CODE_WORDS) or "```" in (question or "")
    return {
        "explicit": explicit,
        "news": news,
        "fresh": fresh,
        "factual": factual,
        "code": code,
        "copy_format": bool(_COPY_RE.search(low)),
        # Search tab karo jab: user ne bola ho, ya current/factual ho,
        # ya coding docs/error wala sawal ho. Har chhoti baat pe search
        # karne se jawab slow hota hai — isliye ye gate hai.
        "needs_search": explicit or fresh or factual or code,
    }


def clean_search_query(question: str) -> str:
    """Sawal se search query banao — 'search karo' jaise shabd hata ke,
    Hinglish ko English terms me badal ke."""
    q = (question or "").strip()
    q = _EXPLICIT_SEARCH.sub(" ", q)
    q = re.sub(r"\b(search|google|karo|karke|batao|please|plz)\b", " ", q, flags=re.I)
    q = re.sub(r"\s+", " ", q).strip(" ?.")
    if not q:
        q = (question or "").strip()
    translated = _translate_query(q)
    # Original me coding/technical shabd hon to original hi behtar hai
    # (translation technical terms ko bigaad sakta hai).
    if search_intent(question)["code"]:
        return q
    return translated or q


# --------------------------------------------------------------- fetching

def _fetch(url: str, timeout: int = PROVIDER_TIMEOUT, ua: str = BROWSER_UA,
           accept: str = None) -> bytes:
    """URL lao (bytes). Network error pe ek retry. HTTP error pe raise."""
    headers = {"User-Agent": ua, "Accept-Language": "en-IN,en;q=0.9,hi;q=0.8"}
    if accept:
        headers["Accept"] = accept
    last_exc = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read(600_000)
        except urllib.error.HTTPError:
            raise  # 4xx/5xx pe retry bekaar hai (block/rate-limit)
        except Exception as e:  # timeout / DNS / connection — ek retry
            last_exc = e
            if attempt == 0:
                time.sleep(0.3)
    raise last_exc


def _get_json(url: str, timeout: int = PROVIDER_TIMEOUT, ua: str = API_UA):
    try:
        return json.loads(_fetch(url, timeout=timeout, ua=ua,
                                 accept="application/json").decode("utf-8", "replace"))
    except Exception:
        return None


def _strip_tags(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html_mod.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _domain(url: str) -> str:
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _result(title, snippet, url, source):
    title = _strip_tags(title)[:160]
    snippet = _strip_tags(snippet)[:500]
    url = (url or "").strip()
    if not title or not (snippet or url):
        return None
    return {"title": title, "snippet": snippet, "url": url,
            "source": source or _domain(url)}


# --------------------------------------------------------------- providers

def _bing_search(query: str, max_results: int = 6) -> list:
    """Bing HTML results — general web ka sabse reliable free source."""
    url = "https://www.bing.com/search?" + urllib.parse.urlencode(
        {"q": query, "count": max_results + 2, "setlang": "en"})
    try:
        page = _fetch(url).decode("utf-8", "replace")
    except Exception:
        return []
    out = []
    for block in re.findall(r'<li class="b_algo".*?</li>', page, flags=re.S):
        m = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                      block, flags=re.S)
        if not m:
            continue
        href = html_mod.unescape(m.group(1))
        # Bing redirect (ck/a?u=a1<base64>) ko asli URL me badlo
        if "bing.com/ck/a" in href:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
            u = (qs.get("u") or [""])[0]
            if u.startswith("a1"):
                try:
                    s = u[2:]
                    s += "=" * (-len(s) % 4)
                    href = base64.urlsafe_b64decode(s).decode("utf-8", "replace")
                except Exception:
                    pass
        p = re.search(r'<p[^>]*>(.*?)</p>', block, flags=re.S)
        r = _result(m.group(2), p.group(1) if p else "", href, _domain(href))
        if r:
            out.append(r)
        if len(out) >= max_results:
            break
    return out


def _google_news_search(query: str, max_results: int = 6) -> list:
    """Google News RSS — news/current sawalon ke liye taaza headlines."""
    url = ("https://news.google.com/rss/search?"
           + urllib.parse.urlencode({"q": query, "hl": "en-IN",
                                     "gl": "IN", "ceid": "IN:en"}))
    try:
        raw = _fetch(url, ua=API_UA)
        root = ET.fromstring(raw)
    except Exception:
        return []
    out = []
    for item in root.iter("item"):
        title = item.findtext("title") or ""
        link = item.findtext("link") or ""
        desc = item.findtext("description") or ""
        pub = item.findtext("pubDate") or ""
        src_el = item.find("source")
        src = (src_el.text if src_el is not None and src_el.text else "") or "news.google.com"
        snippet = _strip_tags(desc)
        if pub:
            snippet = (snippet + " (" + pub.strip() + ")").strip()
        r = _result(title, snippet or title, link, src)
        if r:
            out.append(r)
        if len(out) >= max_results:
            break
    return out


def _wikipedia_search(query: str, max_results: int = 4) -> list:
    """Wikipedia Search API — summary-page guess se kahin behtar."""
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode({
        "action": "query", "list": "search", "srsearch": query,
        "format": "json", "srlimit": max_results,
    })
    data = _get_json(url)
    if not data:
        return []
    out = []
    for hit in ((data.get("query") or {}).get("search") or []):
        title = hit.get("title") or ""
        page = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(
            title.replace(" ", "_"))
        r = _result(title, hit.get("snippet") or "", page, "wikipedia.org")
        if r:
            out.append(r)
    return out


def _ddg_html_search(query: str, max_results: int = 6) -> list:
    """DuckDuckGo HTML results — kabhi IP-block (anomaly page) ho jata hai,
    tab khaali list; baaki providers kaam karte rehte hain."""
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
    try:
        page = _fetch(url).decode("utf-8", "replace")
    except Exception:
        return []
    if "anomaly" in page.lower() and "result__a" not in page:
        return []
    out = []
    # result blocks: title link + snippet dono class se milte hain
    titles = re.findall(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
        page, flags=re.S)
    snippets = re.findall(
        r'class="result__snippet"[^>]*>(.*?)</a>', page, flags=re.S)
    for i, (href, title) in enumerate(titles):
        href = html_mod.unescape(href)
        # DDG redirect: //duckduckgo.com/l/?uddg=<encoded asli url>
        if "uddg=" in href:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(
                "https:" + href if href.startswith("//") else href).query)
            href = (qs.get("uddg") or [href])[0]
        snippet = snippets[i] if i < len(snippets) else ""
        r = _result(title, snippet, href, _domain(href) or "duckduckgo.com")
        if r:
            out.append(r)
        if len(out) >= max_results:
            break
    return out


def _ddg_instant_search(query: str, max_results: int = 4) -> list:
    """DuckDuckGo Instant Answer (purana provider, backup ke roop me)."""
    url = "https://api.duckduckgo.com/?" + urllib.parse.urlencode(
        {"q": query, "format": "json", "no_html": 1, "skip_disambig": 1})
    data = _get_json(url, ua=BROWSER_UA)
    if not data:
        return []
    out = []
    abstract = (data.get("AbstractText") or "").strip()
    if abstract:
        r = _result(data.get("Heading") or query, abstract,
                    data.get("AbstractURL") or "", "duckduckgo.com")
        if r:
            out.append(r)
    for topic in data.get("RelatedTopics") or []:
        if not isinstance(topic, dict):
            continue
        r = _result((topic.get("Text") or "")[:80], topic.get("Text") or "",
                    topic.get("FirstURL") or "", "duckduckgo.com")
        if r:
            out.append(r)
        if len(out) >= max_results:
            break
    return out


def _github_search(query: str, max_results: int = 5) -> list:
    """GitHub repository search (bina key, free rate-limit ke andar)."""
    # "documentation/docs/tutorial" jaise shabd repo search ko bigaad dete
    # hain (galat repos aa jate hain) — sirf technical terms rakho.
    gh_query = re.sub(r"\b(documentation|docs|tutorial|guide|example|"
                      r"kaise|batao|error fix)\b", " ", query, flags=re.I)
    gh_query = re.sub(r"\s+", " ", gh_query).strip() or query
    url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
        {"q": gh_query, "per_page": max_results, "sort": "stars", "order": "desc"})
    data = _get_json(url)
    if not data:
        return []
    out = []
    for item in data.get("items") or []:
        desc = item.get("description") or ""
        stars = item.get("stargazers_count")
        snippet = desc
        if stars is not None:
            snippet = (snippet + f" (★ {stars})").strip()
        r = _result(item.get("full_name") or "", snippet,
                    item.get("html_url") or "", "github.com")
        if r:
            out.append(r)
    return out


def _hn_search(query: str, max_results: int = 4) -> list:
    """Hacker News (Algolia) — tech/coding discussion, bina key."""
    url = "https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
        {"query": query, "hitsPerPage": max_results, "tags": "story"})
    data = _get_json(url)
    if not data:
        return []
    out = []
    for hit in data.get("hits") or []:
        link = hit.get("url") or (
            "https://news.ycombinator.com/item?id=" + str(hit.get("objectID", "")))
        snippet = hit.get("story_text") or ""
        if not snippet and hit.get("points") is not None:
            snippet = f"Hacker News discussion ({hit.get('points')} points)"
        r = _result(hit.get("title") or "", snippet, link, "news.ycombinator.com")
        if r:
            out.append(r)
    return out


# Provider priority (rank me tie-breaker) — news query pe news pehle,
# code query pe github/docs pehle.
_PROVIDER_WEIGHT = {
    "bing": 3, "news": 3, "wikipedia": 2, "ddg_html": 3,
    "ddg_instant": 1, "github": 2, "hn": 1,
}


def _providers_for(intent: dict):
    """Intent ke hisaab se providers chuno — sab parallel chalenge."""
    providers = [("bing", _bing_search), ("ddg_html", _ddg_html_search),
                 ("wikipedia", _wikipedia_search),
                 ("ddg_instant", _ddg_instant_search)]
    if intent.get("news") or intent.get("fresh"):
        providers.insert(0, ("news", _google_news_search))
    if intent.get("code"):
        providers.append(("github", _github_search))
        providers.append(("hn", _hn_search))
    return providers


def _rank(results, query: str, intent: dict):
    """Dedupe + rank: query-word overlap sabse zyada, phir provider weight."""
    q_words = {w for w in re.findall(r"[a-z0-9]+", query.lower())
               if w not in _STOP and len(w) > 2}
    seen_urls = set()
    seen_titles = set()
    scored = []
    for r in results:
        url_key = (r.get("url") or "").rstrip("/").lower()
        title_key = re.sub(r"[^a-z0-9]+", "", (r.get("title") or "").lower())[:60]
        if url_key and url_key in seen_urls:
            continue
        if title_key and title_key in seen_titles:
            continue
        if url_key:
            seen_urls.add(url_key)
        if title_key:
            seen_titles.add(title_key)
        title_low = (r.get("title") or "").lower()
        hay = title_low + " " + (r.get("snippet") or "").lower()
        # Title me query words = sabse strong signal
        score = (sum(1 for w in q_words if w in title_low) * 3
                 + sum(1 for w in q_words if w in hay)
                 + _PROVIDER_WEIGHT.get(r.get("_provider", ""), 1))
        if intent.get("news") and r.get("_provider") == "news":
            score += 3
        if intent.get("code"):
            if r.get("_provider") == "github":
                score += 2
            # Official docs wale domains coding sawal pe upar rakho
            url_low = (r.get("url") or "").lower()
            if any(d in url_low for d in ("docs.", "readthedocs", ".dev/",
                                           "developer.", "learn.microsoft",
                                           "stackoverflow.com")):
                score += 3
        if r.get("snippet"):
            score += 1
        overlap = sum(1 for w in q_words if w in hay)
        scored.append((score, overlap, r))
    # Relevant results kaafi hon to bilkul irrelevant (zero query-word
    # overlap) hata do — news feed ke random results upar aa jate the.
    relevant = [x for x in scored if x[1] > 0]
    if len(relevant) >= 3:
        scored = relevant
    scored.sort(key=lambda x: -x[0])
    scored = [(score, r) for score, _overlap, r in scored]
    out = []
    for _score, r in scored:
        r = dict(r)
        r.pop("_provider", None)
        out.append(r)
    return out


def web_search(query: str, max_results: int = 6, intent: dict = None) -> list:
    """Web search — saare providers parallel, dedupe/rank, 5-min cache.
    Returns [{title, snippet, url, source}]. Error pe []."""
    if not query or not query.strip():
        return []
    query = query.strip()
    max_results = max(1, min(int(max_results or 6), 20))
    if intent is None:
        intent = search_intent(query)

    cache_key = (query.lower(), max_results, bool(intent.get("news")),
                 bool(intent.get("code")))
    now = time.time()
    with _cache_lock:
        hit = _cache.get(cache_key)
        if hit and now - hit[0] < CACHE_TTL:
            return [dict(r) for r in hit[1]]

    providers = _providers_for(intent)
    results = []
    ex = ThreadPoolExecutor(max_workers=len(providers))
    try:
        futs = {ex.submit(fn, query): name for name, fn in providers}
        done, _pending = wait(set(futs.keys()), timeout=OVERALL_DEADLINE)
        for fut in done:
            try:
                for r in fut.result() or []:
                    r = dict(r)
                    r["_provider"] = futs[fut]
                    results.append(r)
            except Exception:
                continue
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    ranked = _rank(results, query, intent)[:max_results]
    if ranked:
        with _cache_lock:
            if len(_cache) >= CACHE_MAX:
                _cache.clear()
            _cache[cache_key] = (now, [dict(r) for r in ranked])
    return ranked


def research_search(query: str, max_sources: int = 12) -> list:
    """Research mode — zyada sources, web + GitHub + Wikipedia + news sab.
    (200 sources ka daava nahi — jitne reliable free sources mile, utne.)"""
    intent = search_intent(query)
    # News sirf tab jab sawal news/fresh ho — warna factual research me
    # random news results bhar jate the. GitHub/HN research me hamesha.
    intent = dict(intent, code=True,
                  news=bool(intent.get("news") or intent.get("fresh")))
    return web_search(query, max_results=max_sources, intent=intent)


def cache_stats() -> dict:
    with _cache_lock:
        return {"entries": len(_cache), "ttl_seconds": CACHE_TTL}
