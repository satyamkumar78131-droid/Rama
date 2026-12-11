"""Gemini Google Search grounding adapter.

Uses the Gemini API's built-in ``google_search`` tool. The adapter accepts the
current Interactions API response and the older Generate Content response shape
so Rama can deploy safely across google-genai SDK versions.
"""
import os
from urllib.parse import urlparse

try:
    from google import genai
    from google.genai import types
except Exception:  # optional dependency at import time
    genai = None
    types = None

DEFAULT_MODELS = (
    "gemini-3.8-flash",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
)


def _text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _get(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _citation(url, title="", snippet=""):
    url = _text(url)
    if not url or not urlparse(url).scheme:
        return None
    return {
        "title": _text(title) or urlparse(url).netloc,
        "url": url,
        "snippet": _text(snippet),
        "source": urlparse(url).netloc,
    }


def extract_grounding_response(response):
    """Normalize SDK response objects into Rama's answer + sources shape."""
    answer_parts = []
    sources = []
    search_queries = []

    output_text = _get(response, "output_text")
    if output_text:
        answer_parts.append(_text(output_text))

    steps = _get(response, "steps", []) or []
    for step in steps:
        step_type = _text(_get(step, "type", ""))
        if step_type == "google_search_call":
            args = _get(step, "arguments", {}) or {}
            queries = _get(args, "queries", []) or []
            search_queries.extend(_text(q) for q in queries if _text(q))
        if step_type != "model_output":
            continue
        blocks = _get(step, "content", []) or []
        for block in blocks:
            text = _get(block, "text", "")
            if text and not output_text:
                answer_parts.append(_text(text))
            for annotation in (_get(block, "annotations", []) or []):
                if _text(_get(annotation, "type", "")) != "url_citation":
                    continue
                item = _citation(
                    _get(annotation, "url", ""),
                    _get(annotation, "title", ""),
                    text,
                )
                if item:
                    sources.append(item)

    # Generate Content API shape: response.text + grounding_metadata.
    if not answer_parts:
        text = _get(response, "text", "")
        if text:
            answer_parts.append(_text(text))
    metadata = _get(response, "grounding_metadata") or _get(response, "groundingMetadata")
    if metadata:
        search_queries.extend(_get(metadata, "web_search_queries", []) or _get(metadata, "webSearchQueries", []) or [])
        chunks = _get(metadata, "grounding_chunks", []) or _get(metadata, "groundingChunks", []) or []
        for chunk in chunks:
            web = _get(chunk, "web", {}) or {}
            item = _citation(
                _get(web, "uri", "") or _get(web, "url", ""),
                _get(web, "title", ""),
            )
            if item:
                sources.append(item)

    unique = []
    seen = set()
    for item in sources:
        if item["url"] not in seen:
            seen.add(item["url"])
            unique.append(item)
    return {
        "answer": "\n\n".join(part for part in answer_parts if part).strip(),
        "sources": unique[:10],
        "search_queries": list(dict.fromkeys(_text(q) for q in search_queries if _text(q))),
    }


class GeminiGroundedSearch:
    def __init__(self, client=None, models=None):
        self.client = client
        self.models = tuple(models or DEFAULT_MODELS)

    def _client(self):
        if self.client is not None:
            return self.client
        key = os.getenv("GEMINI_API_KEY", "").strip()
        if not key or genai is None:
            return None
        self.client = genai.Client(api_key=key)
        return self.client

    def search(self, query):
        query = _text(query)
        client = self._client()
        if not query or client is None:
            return None
        for model in self.models:
            try:
                if hasattr(client, "interactions") and hasattr(client.interactions, "create"):
                    response = client.interactions.create(
                        model=model,
                        input=query,
                        tools=[{"type": "google_search"}],
                    )
                elif types is not None:
                    response = client.models.generate_content(
                        model=model,
                        contents=query,
                        config=types.GenerateContentConfig(
                            tools=[types.Tool(google_search=types.GoogleSearch())]
                        ),
                    )
                else:
                    continue
                result = extract_grounding_response(response)
                if result["answer"]:
                    result["model"] = model
                    return result
            except Exception:
                continue
        return None


_grounded_search = GeminiGroundedSearch()


def gemini_grounded_search(query):
    """Return a normalized grounded answer or None when unavailable."""
    return _grounded_search.search(query)
