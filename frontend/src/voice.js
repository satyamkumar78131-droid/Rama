/* Shared bolna (TTS) — sab jagah ek hi tareeka: Chat, Multi, Live.
   Android Chrome pe lamba text ek saath bolne pe awaaz hi nahi aati —
   isliye jawab ko chhote tukdon me bolte hain, ek ke baad ek.
   Agar onend/onerror na aaye to watchdog aage badha deta hai. */

let stopped = false
let voicesCache = []

export function ttsSupported() {
  try { return 'speechSynthesis' in window } catch (e) { return false }
}

function loadVoices() {
  try {
    const vs = window.speechSynthesis.getVoices() || []
    if (vs.length) voicesCache = vs
    return vs
  } catch (e) { return [] }
}

try {
  if (typeof window !== 'undefined' && window.speechSynthesis) {
    loadVoices()
    window.speechSynthesis.addEventListener('voiceschanged', loadVoices)
  }
} catch (e) { /* ignore */ }

export function stopSpeaking() {
  stopped = true
  try { window.speechSynthesis?.cancel() } catch (e) { /* ignore */ }
}

function splitSentences(text) {
  const parts = String(text).replace(/\*\*/g, '').split(/(?<=[.!?।\n])\s+/)
  const chunks = []
  for (const p of parts) {
    const t = p.trim()
    if (!t) continue
    if (t.length <= 160) { chunks.push(t); continue }
    const words = t.split(/\s+/)
    let cur = ''
    for (const w of words) {
      if ((cur + ' ' + w).trim().length > 160 && cur) { chunks.push(cur.trim()); cur = w }
      else cur = (cur + ' ' + w).trim()
    }
    if (cur) chunks.push(cur.trim())
  }
  return chunks.length ? chunks : [String(text)]
}

/* Voice selection — More settings se user browser ki awaaz chun sakta hai.
   Ye browser/catalog voice hai, Satya ki cloned voice NAHI hai (web app
   me clone abhi integrated nahi hai). Choice sirf is phone me save hoti hai. */
const VOICE_STORE = 'rama_voice_uri'

export function getSelectedVoiceURI() {
  try { return localStorage.getItem(VOICE_STORE) || '' } catch (e) { return '' }
}

export function setSelectedVoiceURI(uri) {
  try {
    if (uri) localStorage.setItem(VOICE_STORE, uri)
    else localStorage.removeItem(VOICE_STORE)
  } catch (e) { /* ignore */ }
}

/* Saari browser voices — Hindi wali pehle. */
export function listVoices() {
  const voices = loadVoices().length ? loadVoices() : voicesCache
  return [...voices].sort((a, b) => {
    const ah = a.lang && a.lang.toLowerCase().startsWith('hi') ? 0 : 1
    const bh = b.lang && b.lang.toLowerCase().startsWith('hi') ? 0 : 1
    return ah - bh
  })
}

function pickVoice() {
  const voices = voicesCache.length ? voicesCache : loadVoices()
  const chosen = getSelectedVoiceURI()
  if (chosen) {
    const v = voices.find((x) => x.voiceURI === chosen)
    if (v) return v
  }
  const hi = voices.find((v) => v.lang && v.lang.toLowerCase().startsWith('hi'))
  if (hi) return hi
  return voices.length ? voices[0] : null
}

export function speakText(text, after) {
  if (!ttsSupported() || !text) { if (after) after(); return }
  stopped = false
  const chunks = splitSentences(text)
  let idx = 0
  let done = false
  const finish = () => { if (!done) { done = true; if (after) after() } }
  const speakChunk = () => {
    if (stopped) { finish(); return }
    if (idx >= chunks.length) { finish(); return }
    const part = chunks[idx++]
    try {
      const u = new SpeechSynthesisUtterance(part)
      u.lang = 'hi-IN'
      u.rate = 1.0
      const v = pickVoice()
      if (v) u.voice = v
      let advanced = false
      let watchdog = null
      const next = () => {
        if (advanced) return
        advanced = true
        if (watchdog) clearTimeout(watchdog)
        setTimeout(speakChunk, 60)
      }
      watchdog = setTimeout(next, Math.max(5000, part.length * 120))
      u.onend = next
      u.onerror = next
      window.speechSynthesis.speak(u)
    } catch (e) {
      finish()
    }
  }
  try { window.speechSynthesis.cancel() } catch (e) { /* ignore */ }
  if (!voicesCache.length && !loadVoices().length) {
    setTimeout(speakChunk, 600)
  } else {
    setTimeout(speakChunk, 80)
  }
}
