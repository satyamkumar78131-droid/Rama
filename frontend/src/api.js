/* RAMA shared API helpers — timeout, FreeLLMAPI key header, NDJSON stream.
   Key SIRF is phone ke localStorage me rehti hai ('rama_freellm_key',
   wahi purani jagah jo Multi settings use karta hai) — kahin aur save nahi. */

export const FREELLM_KEY_STORE = 'rama_freellm_key'

export function getFreellmKey() {
  try { return localStorage.getItem(FREELLM_KEY_STORE) || '' } catch (e) { return '' }
}

export function setFreellmKey(key) {
  try {
    if (key) localStorage.setItem(FREELLM_KEY_STORE, key)
    else localStorage.removeItem(FREELLM_KEY_STORE)
  } catch (e) { /* ignore */ }
}

/* JSON headers + key header (agar key save hai to). */
export function apiHeaders(extra) {
  const headers = { 'Content-Type': 'application/json', ...(extra || {}) }
  const key = getFreellmKey()
  if (key) headers['X-Freellm-Key'] = key
  return headers
}

export class TimeoutError extends Error {
  constructor() {
    super('timeout')
    this.name = 'TimeoutError'
  }
}

/* fetch with timeout — Render free server sota hai, jaghne me ~50s lag
   sakta hai, isliye default timeout bada rakha hai. */
export async function fetchWithTimeout(url, options, timeoutMs) {
  const ms = timeoutMs || 90000
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), ms)
  try {
    return await fetch(url, { ...(options || {}), signal: controller.signal })
  } catch (e) {
    if (e && e.name === 'AbortError') throw new TimeoutError()
    throw e
  } finally {
    clearTimeout(timer)
  }
}

/* POST JSON, jawab JSON. Error pe {ok:false, status, detail} deta hai,
   network/timeout pe throw karta hai (caller Hinglish message dikhaye). */
export async function postJson(url, body, timeoutMs) {
  const res = await fetchWithTimeout(
    url,
    { method: 'POST', headers: apiHeaders(), body: JSON.stringify(body || {}) },
    timeoutMs
  )
  const data = await res.json().catch(() => ({}))
  return { ok: res.ok, status: res.status, data }
}

export async function getJson(url, timeoutMs) {
  const res = await fetchWithTimeout(url, { headers: apiHeaders() }, timeoutMs)
  const data = await res.json().catch(() => ({}))
  return { ok: res.ok, status: res.status, data }
}

/* NDJSON stream padho: har line ek JSON event.
   onEvent(event) har event pe bulata hai.
   Connect timeout: headers aane tak; idle timeout: do chunks ke beech.
   Return: {sawFinal, sawDelta, final} — final event agar aaya ho.
   Stream na mile / error ho to throw (caller /chat fallback kare). */
export async function readNdjsonStream(url, body, onEvent, opts) {
  const connectMs = (opts && opts.connectMs) || 90000
  const idleMs = (opts && opts.idleMs) || 90000
  const controller = new AbortController()
  let timer = setTimeout(() => controller.abort(), connectMs)
  const armIdle = () => {
    clearTimeout(timer)
    timer = setTimeout(() => controller.abort(), idleMs)
  }
  let res
  try {
    res = await fetch(url, {
      method: 'POST',
      headers: apiHeaders(),
      body: JSON.stringify(body || {}),
      signal: controller.signal,
    })
  } catch (e) {
    clearTimeout(timer)
    if (e && e.name === 'AbortError') throw new TimeoutError()
    throw e
  }
  if (!res.ok || !res.body || !res.body.getReader) {
    clearTimeout(timer)
    const data = await res.json().catch(() => ({}))
    const err = new Error(data.detail || `stream HTTP ${res.status}`)
    err.status = res.status
    err.detail = data.detail || ''
    throw err
  }
  const reader = res.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let sawFinal = false
  let sawDelta = false
  let final = null
  const handleLine = (line) => {
    const t = line.trim()
    if (!t) return
    let ev
    try { ev = JSON.parse(t) } catch (e) { return }
    if (!ev || typeof ev !== 'object') return
    if (ev.type === 'delta') sawDelta = true
    if (ev.type === 'final') { sawFinal = true; final = ev }
    if (onEvent) onEvent(ev)
  }
  try {
    for (;;) {
      armIdle()
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let idx
      while ((idx = buffer.indexOf('\n')) >= 0) {
        handleLine(buffer.slice(0, idx))
        buffer = buffer.slice(idx + 1)
      }
    }
    buffer += decoder.decode()
    if (buffer.trim()) handleLine(buffer)
  } catch (e) {
    if (e && e.name === 'AbortError') {
      const err = new TimeoutError()
      err.sawDelta = sawDelta
      err.sawFinal = sawFinal
      throw err
    }
    e.sawDelta = sawDelta
    e.sawFinal = sawFinal
    throw e
  } finally {
    clearTimeout(timer)
    try { reader.releaseLock() } catch (e) { /* ignore */ }
  }
  return { sawFinal, sawDelta, final }
}

/* Copy — clipboard API, purana fallback bhi. true/false return. */
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch (e) {
    try {
      const ta = document.createElement('textarea')
      ta.value = text
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      const ok = document.execCommand('copy')
      document.body.removeChild(ta)
      return !!ok
    } catch (e2) {
      return false
    }
  }
}

/* Jawab-ready notification — sirf jab tab chhupa ho, permission mili ho
   aur user ne More settings me ON kiya ho. Browser band ho to nahi
   aayegi (push server nahi hai) — ye sirf khule tab ke liye hai. */
export function notifyAnswerReady(answer) {
  try {
    if (!('Notification' in window)) return
    if (Notification.permission !== 'granted') return
    if (localStorage.getItem('rama_notify') !== '1') return
    if (!document.hidden) return
    const body = String(answer || '').replace(/\s+/g, ' ').slice(0, 120)
    new Notification('RAMA ka jawab aa gaya ✨', { body, tag: 'rama-answer' })
  } catch (e) { /* ignore */ }
}

/* Backend error ko Hinglish me samjhao. */
export function hinglishError(err, status, detail) {
  if (err && err.name === 'TimeoutError') {
    return 'Server ne bahut der laga di (free server so raha hoga). Thodi der ruk ke wahi message dobara bhejo — server ab jag gaya hoga.'
  }
  if (status === 401 || status === 403) {
    return 'Key kaam nahi kar rahi (401). More tab me jaake nayi FreeLLMAPI key daalo — purani key expire ho gayi hogi.'
  }
  if (status === 429) {
    return 'Limit khatm ho gayi hai abhi ke liye (429). Thodi der ruk ke dobara try karo.'
  }
  if (detail) return String(detail)
  if (status) return `Server error (${status}) — thodi der me dobara try karo.`
  return 'Backend se connect nahi ho pa raha. Net check karke wahi message dobara bhejo — free server jaghne me time lagta hai.'
}
