import { useEffect, useRef, useState } from 'react'
import { mdToHtml } from './MessageList.jsx'

/* RAMA — Multi-Agent mode, FreeLLMAPI chat jaisa interface.
   4 AI models milkar ek hi task karte hain (code / chat / video),
   lekin user ko hamesha EK hi combined jawab dikhta hai.
   4 alag jawab kabhi nahi — individual answers "> Show" ke peeche hain.
   Models FreeLLMAPI hub se aate hain — user ki unified key se.
   Key SIRF is phone ke localStorage me rehti hai ('rama_freellm_key'),
   server pe kabhi save nahi hoti. Key na ho to seedha "key daalo" dikhta hai.
   Latency (ms) real hai — har model call ki measured latency. */

const KEY_STORE = 'rama_freellm_key'
const DEFAULT_MODELS = [
  'gpt-oss-120b',
  'qwen/qwen3.8-27b',
  'deepseek-v4.1-flash',
  'glm-5.3-flash',
]

const MODES = [
  { id: 'code', icon: '💻', label: 'Code' },
  { id: 'chat', icon: '💬', label: 'Chat' },
  { id: 'video', icon: '🎬', label: 'Video' },
  { id: 'group', icon: '👥', label: 'Group' },
]

function loadKey() {
  try { return localStorage.getItem(KEY_STORE) || '' } catch (e) { return '' }
}

function fmtElapsed(s) {
  const m = Math.floor(s / 60)
  const ss = s % 60
  return m + ':' + (ss < 10 ? '0' : '') + ss
}

function fmtMs(ms) {
  if (ms === null || ms === undefined) return '—'
  return Number(ms).toLocaleString('en-IN') + ' ms'
}

/* Agent naam A se Z: slot 0 → Agent A, 1 → Agent B, 2 → Agent C, 3 → Agent D.
   Naam slot ka hai, model ka nahi — model fail hoke badle to bhi naam wahi. */
function agentName(i) {
  return 'Agent ' + String.fromCharCode(65 + (i % 26))
}

/* ---------- Live Voice visual: awaaz ke saath shape badalne wala particle orb ----------
   Reference video jaisa — neon particles, har agent ka apna rang + shape:
   Agent A = cyan orb, B = purple ring, C = green bloom, D = orange lehar.
   Bolte waqt particles awaaz ki lay pe phoolte hain; sunte waqt shaant rehte hain. */
const VOICE_AGENT_STYLE = [
  { hue: 190, shape: 0 }, // A — cyan orb
  { hue: 280, shape: 1 }, // B — purple ring
  { hue: 150, shape: 2 }, // C — green bloom
  { hue: 30, shape: 3 },  // D — orange lehar
]

function agentVoiceIndex(name) {
  if (!name) return -1
  const m = /Agent ([A-Z])/.exec(String(name))
  if (!m) return -1
  return m[1].charCodeAt(0) - 65
}

function VoiceVisualizer({ phase, speakingName }) {
  const canvasRef = useRef(null)
  const stateRef = useRef({ phase, speakingName })
  stateRef.current = { phase, speakingName }

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    const W = canvas.width
    const H = canvas.height
    const cx = W / 2
    const cy = H / 2
    const N = 300
    const parts = []
    for (let i = 0; i < N; i++) {
      parts.push({ a: (i / N) * Math.PI * 2, off: Math.random() * Math.PI * 2, sp: 0.4 + Math.random() * 0.8, sz: 1 + Math.random() * 2.2 })
    }
    let raf = null
    let shape = 0
    let targetShape = 0
    let shapeMix = 1
    let hue = 210

    function shapePoint(kind, a, t, amp) {
      const R = 62 * (1 + amp * 0.28)
      if (kind === 0) { // orb
        const r = R + Math.sin(a * 3 + t) * 5
        return [cx + Math.cos(a) * r, cy + Math.sin(a) * r * 0.92]
      }
      if (kind === 1) { // ring wave
        const r = R * 0.94 + Math.sin(a * 5 + t * 1.4) * 15 * (0.5 + amp)
        return [cx + Math.cos(a) * r, cy + Math.sin(a) * r]
      }
      if (kind === 2) { // bloom
        const r = 30 + (Math.sin(a * 8) > 0 ? 34 : 10) + Math.sin(t * 2 + a * 2) * 4
        return [cx + Math.cos(a) * r * (1 + amp * 0.2), cy + Math.sin(a) * r * (1 + amp * 0.2)]
      }
      // ribbon (music note jaisi lehar)
      const x = 34 + (a / (Math.PI * 2)) * (W - 68)
      const y = cy + Math.sin(a * 2 + t * 2) * 32 * Math.sin(a / 2) * (0.6 + amp * 0.6)
      return [x, y]
    }

    function frame(now) {
      const t = now / 1000
      const st = stateRef.current
      const idx = agentVoiceIndex(st.speakingName)
      const style = idx >= 0 ? VOICE_AGENT_STYLE[idx % VOICE_AGENT_STYLE.length] : null
      const speaking = st.phase === 'speaking'
      const listening = st.phase === 'listening'
      const wantShape = style ? style.shape : (st.phase === 'thinking' ? 1 : 0)
      const wantHue = style ? style.hue : (st.phase === 'thinking' ? 265 : 210)
      if (wantShape !== targetShape) { shape = targetShape; targetShape = wantShape; shapeMix = 0 }
      if (shapeMix < 1) shapeMix = Math.min(1, shapeMix + 0.02)
      hue += (wantHue - hue) * 0.05
      // awaaz ki lay — bolte waqt tez, sunte waqt halki
      const amp = speaking
        ? 0.55 + 0.45 * Math.abs(Math.sin(t * 3.1)) * Math.abs(Math.sin(t * 1.7 + 1))
        : listening ? 0.18 + 0.1 * Math.sin(t * 1.2) : 0.3 + 0.15 * Math.sin(t * 0.9)
      ctx.clearRect(0, 0, W, H)
      ctx.globalCompositeOperation = 'lighter'
      for (const p of parts) {
        const a = p.a + t * 0.12 * p.sp
        const [x1, y1] = shapePoint(shape, a, t, amp)
        const [x2, y2] = shapePoint(targetShape, a, t, amp)
        const x = x1 + (x2 - x1) * shapeMix
        const y = y1 + (y2 - y1) * shapeMix
        const tw = 0.55 + 0.45 * Math.sin(t * 2 + p.off)
        ctx.beginPath()
        ctx.fillStyle = `hsla(${Math.round(hue + Math.sin(p.off) * 24)}, 100%, ${Math.round(62 + tw * 12)}%, ${0.55 + tw * 0.4})`
        ctx.arc(x, y, p.sz * (0.8 + amp * 0.7), 0, Math.PI * 2)
        ctx.fill()
      }
      ctx.globalCompositeOperation = 'source-over'
      raf = requestAnimationFrame(frame)
    }
    raf = requestAnimationFrame(frame)
    return () => { if (raf) cancelAnimationFrame(raf) }
  }, [])

  return <canvas ref={canvasRef} className="ma-voice-canvas" width={280} height={280} />
}

function fmtTotal(ms) {
  if (ms === null || ms === undefined) return ''
  if (ms >= 1000) return (ms / 1000).toFixed(1) + 's'
  return ms + ' ms'
}

function statusIcon(status) {
  if (status === 'done') return '✅'
  if (status === 'failed') return '❌'
  return '⏳'
}

export default function MultiAgent({ api }) {
  const [key, setKey] = useState(() => loadKey())
  const [keyInput, setKeyInput] = useState('')
  const [keySaved, setKeySaved] = useState(() => !!loadKey())
  const [keyError, setKeyError] = useState('')
  const [models, setModels] = useState([])
  const [modelInfo, setModelInfo] = useState(null) // {filtered, total, hidden, hidden_by_reason}
  const [modelsLoading, setModelsLoading] = useState(false)
  const [slots, setSlots] = useState([...DEFAULT_MODELS])
  const [mode, setMode] = useState('code')
  const [task, setTask] = useState('')
  const [aspect, setAspect] = useState('16:9')
  const [duration, setDuration] = useState('auto')
  const [messages, setMessages] = useState([]) // {id, role, mode, task, status, job, error}
  const [running, setRunning] = useState(false)
  const [elapsed, setElapsed] = useState(0)
  const [runError, setRunError] = useState('')
  const [copied, setCopied] = useState(false)
  const pollRef = useRef(null)
  const timerRef = useRef(null)
  const logRef = useRef(null)

  /* ---------- Live Voice: sab models bol kar jawab denge ---------- */
  const [voiceOn, setVoiceOn] = useState(false)
  const [voicePhase, setVoicePhase] = useState('idle') // idle | listening | thinking | speaking | error
  const [voiceText, setVoiceText] = useState('')
  const [speakingName, setSpeakingName] = useState('')
  const [voiceError, setVoiceError] = useState('')
  const [srSupported] = useState(() => {
    try { return !!(window.SpeechRecognition || window.webkitSpeechRecognition) } catch (e) { return false }
  })
  const [ttsSupported] = useState(() => {
    try { return 'speechSynthesis' in window } catch (e) { return false }
  })
  const voiceRecRef = useRef(null)
  const voiceStopRef = useRef(false)
  const voiceMsgRef = useRef(null) // voice wale run ki ai msg id
  const voiceSpokenRef = useRef(new Set())
  const autoSpokenRef = useRef(new Set()) // text mode me final sunaya ja chuka
  const voicePhaseRef = useRef('idle')
  const voiceFinalRef = useRef('')
  const voiceInterimRef = useRef('')
  const voiceSilenceRef = useRef(null)
  const voiceProcRef = useRef(false)
  const voicesRef = useRef([])

  const modelOptions = models.length > 0
    ? models.map((m) => m.id)
    : [...DEFAULT_MODELS]

  /* ---------- Model list lao (key se) ---------- */
  async function fetchModels(k) {
    if (!k) return
    setModelsLoading(true)
    setKeyError('')
    try {
      const res = await fetch(`${api}/multi-agent/models`, {
        headers: { 'X-Freellm-Key': k },
      })
      const data = await res.json().catch(() => ({}))
      if (res.status === 401 || res.status === 400) {
        setKeyError(data.detail || 'Key galat hai — nayi unified key daalo.')
        setModels([])
        setModelInfo(null)
        return
      }
      if (!res.ok) {
        setKeyError(data.detail || 'Model list nahi mili.')
        setModels([])
        setModelInfo(null)
        return
      }
      const list = Array.isArray(data.models) ? data.models : []
      setModels(list)
      setModelInfo({
        filtered: !!data.filtered,
        total: data.total || list.length,
        hidden: data.hidden || 0,
        hidden_by_reason: data.hidden_by_reason || {},
      })
      // Slots me jo model list me nahi hai, use list ka pehla matching rakh do
      if (list.length > 0) {
        setSlots((prev) => prev.map((s, i) => {
          if (list.some((m) => m.id === s)) return s
          return list[Math.min(i, list.length - 1)].id
        }))
      }
    } catch (e) {
      setKeyError('Backend se connect nahi ho pa raha — dobara try karo.')
    } finally {
      setModelsLoading(false)
    }
  }

  useEffect(() => {
    if (key) fetchModels(key)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  /* ---------- Polling + timer ---------- */
  function stopPolling() {
    if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null }
    if (timerRef.current) { clearInterval(timerRef.current); timerRef.current = null }
  }

  useEffect(() => () => stopPolling(), [])

  /* Chat hamesha neeche scroll kare */
  useEffect(() => {
    const el = logRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [messages, elapsed])

  async function pollJob(msgId, jobId) {
    try {
      const res = await fetch(`${api}/multi-agent/job/${jobId}`)
      if (!res.ok) return
      const data = await res.json()
      setMessages((prev) => prev.map((m) => (
        m.id === msgId
          ? { ...m, job: data, status: data.status === 'done' ? 'done' : data.status === 'error' ? 'error' : 'running' }
          : m
      )))
      if (data.status === 'done' || data.status === 'error') {
        setRunning(false)
        stopPolling()
      }
    } catch (e) {
      /* poll fail ho to agle poll pe phir try hoga */
    }
  }

  /* ---------- Key save / badlo ---------- */
  function saveKey() {
    const k = keyInput.trim()
    if (!k) return
    try { localStorage.setItem(KEY_STORE, k) } catch (e) { /* ignore */ }
    setKey(k)
    setKeySaved(true)
    setKeyInput('')
    setKeyError('')
    fetchModels(k)
  }

  function changeKey() {
    try { localStorage.removeItem(KEY_STORE) } catch (e) { /* ignore */ }
    setKey('')
    setKeySaved(false)
    setKeyInput('')
    setModels([])
    setSlots([...DEFAULT_MODELS])
  }

  /* ---------- Run ---------- */
  async function startRun(textOverride) {
    if (!key) {
      setRunError('Pehle FreeLLMAPI unified key daalo — upar Settings me.')
      return null
    }
    const text = (textOverride !== undefined && textOverride !== null ? textOverride : task).trim()
    if (!text) {
      setRunError('Pehle task likho — kya karwana hai?')
      return null
    }
    if (running) return null
    const useMode = mode
    setRunError('')
    setTask('')
    setElapsed(0)
    setRunning(true)
    const userId = 'u' + Date.now()
    const aiId = 'a' + Date.now()
    setMessages((prev) => ([
      ...prev,
      { id: userId, role: 'user', mode: useMode, task: text, status: 'done' },
      { id: aiId, role: 'assistant', mode: useMode, task: text, status: 'running', job: null, error: '' },
    ]))
    try {
      const res = await fetch(`${api}/multi-agent/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          mode: useMode,
          task: text,
          models: slots,
          key,
          aspect_ratio: aspect,
          duration,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setRunning(false)
        setMessages((prev) => prev.map((m) => (
          m.id === aiId ? { ...m, status: 'error', error: data.detail || 'Run shuru nahi ho paya.' } : m
        )))
        return null
      }
      const jobId = data.job_id
      pollRef.current = setInterval(() => pollJob(aiId, jobId), 1500)
      timerRef.current = setInterval(() => setElapsed((s) => s + 1), 1000)
      pollJob(aiId, jobId)
      return aiId
    } catch (e) {
      setRunning(false)
      setMessages((prev) => prev.map((m) => (
        m.id === aiId ? { ...m, status: 'error', error: 'Backend se connect nahi ho pa raha — dobara try karo.' } : m
      )))
      return null
    }
  }

  function onInputKeyDown(e) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      startRun()
    }
  }

  function setSlot(i, value) {
    setSlots((prev) => prev.map((s, j) => (j === i ? value : s)))
  }

  async function copyCode(text) {
    try {
      await navigator.clipboard.writeText(text)
    } catch (e) {
      const ta = document.createElement('textarea')
      ta.value = text
      document.body.appendChild(ta)
      ta.select()
      try { document.execCommand('copy') } catch (_) {}
      document.body.removeChild(ta)
    }
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  /* ---------- Live Voice: suno → sab agents bol kar jawab den → phir suno ---------- */
  function setVoicePhaseBoth(p) {
    voicePhaseRef.current = p
    setVoicePhase(p)
  }

  function loadVoices() {
    try {
      const vs = window.speechSynthesis.getVoices() || []
      if (vs.length) voicesRef.current = vs
      return vs
    } catch (e) { return [] }
  }

  useEffect(() => {
    loadVoices()
    const onVoices = () => loadVoices()
    try { window.speechSynthesis?.addEventListener('voiceschanged', onVoices) } catch (e) { /* ignore */ }
    return () => { try { window.speechSynthesis?.removeEventListener('voiceschanged', onVoices) } catch (e) { /* ignore */ } }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  /* Band hone pe mic + awaaz dono roko */
  useEffect(() => () => {
    try { voiceRecRef.current?.stop() } catch (e) { /* ignore */ }
    try { window.speechSynthesis?.cancel() } catch (e) { /* ignore */ }
    if (voiceSilenceRef.current) clearTimeout(voiceSilenceRef.current)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  /* Voice wale run ka jawab aate hi bolna shuru karo */
  useEffect(() => {
    if (!voiceOn || !voiceMsgRef.current) return
    const m = messages.find((x) => x.id === voiceMsgRef.current)
    if (!m || voiceSpokenRef.current.has(m.id)) return
    if (m.status === 'done' && m.job && m.job.result) {
      voiceSpokenRef.current.add(m.id)
      voiceProcRef.current = false
      speakAnswers(m.job.result)
    } else if (m.status === 'error') {
      voiceSpokenRef.current.add(m.id)
      voiceProcRef.current = false
      setVoicePhaseBoth('speaking')
      setSpeakingName('')
      speakText('Kuch galat ho gaya, dobara bolo.', () => {
        if (!voiceStopRef.current) startVoiceListening()
      })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messages, voiceOn])

  /* Text mode me bhi final jawab bol kar sunao — AI Voice ON ho to.
     (Wahi 'rama_voice' switch jo Chat tab ke More me hai; pehli baar ON mana jata hai.)
     Group mode me saare agents ek ke baad ek bolte hain (ek bolega, baaki shaant). */
  useEffect(() => {
    if (voiceOn) return // live voice khula ho to wahi bolta hai
    const last = [...messages].reverse().find((m) => m.role === 'assistant' && m.status === 'done' && m.job && m.job.result)
    if (!last || autoSpokenRef.current.has(last.id)) return
    if (last.mode !== 'chat' && last.mode !== 'group') return
    let autoOn = true
    try {
      const v = localStorage.getItem('rama_voice')
      autoOn = v === null || v === '1'
    } catch (e) { autoOn = true }
    if (!autoOn) return
    autoSpokenRef.current.add(last.id)
    voiceStopRef.current = false
    if (last.mode === 'group') {
      setSpeakingName('')
      speakAnswers(last.job.result)
    } else {
      const final = last.job.result.final
      if (final) speakText(final, null)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [messages, voiceOn])

  /* Jawab ko chhote tukdon me todo — Android pe lamba text ek saath nahi bolta */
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

  function pickVoice() {
    const voices = voicesRef.current.length ? voicesRef.current : loadVoices()
    const hi = voices.find((v) => v.lang && v.lang.toLowerCase().startsWith('hi'))
    if (hi) return hi
    return voices.length ? voices[0] : null
  }

  function speakText(text, after) {
    if (!ttsSupported || !text) { if (after) after(); return }
    const chunks = splitSentences(text)
    let idx = 0
    let done = false
    const finish = () => { if (!done) { done = true; if (after) after() } }
    const speakChunk = () => {
      if (voiceStopRef.current) { finish(); return }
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
    if (!voicesRef.current.length && !loadVoices().length) {
      setTimeout(speakChunk, 600)
    } else {
      setTimeout(speakChunk, 80)
    }
  }

  /* Har agent ka jawab, slot order me, naam ke saath — ek ke baad ek */
  function speakAnswers(result) {
    const items = []
    ;(result.answers || []).forEach((a, i) => {
      if (a && a.text) items.push({ name: agentName(i), text: a.text })
    })
    if (items.length === 0) {
      setVoicePhaseBoth('speaking')
      speakText('Koi model jawab nahi de paya, dobara bolo.', () => {
        if (!voiceStopRef.current) startVoiceListening()
      })
      return
    }
    let idx = 0
    const next = () => {
      if (voiceStopRef.current) { setVoicePhaseBoth('idle'); setSpeakingName(''); return }
      if (idx >= items.length) {
        setSpeakingName('')
        setVoicePhaseBoth('listening')
        if (!voiceStopRef.current) startVoiceListening()
        return
      }
      const item = items[idx++]
      setSpeakingName(item.name)
      setVoicePhaseBoth('speaking')
      speakText(item.name + ' kehta hai: ' + item.text, next)
    }
    next()
  }

  /* ---------- Bolna khatm hone ki pehchan: 2s tak koi nayi awaaz nahi ----------
     Kuch browsers final result dete hi nahi — sirf interim aata rehta hai,
     isliye khamoshi dekh kar hi turn khatm karna padta hai. */
  function armVoiceSilenceTimer(rec) {
    if (voiceSilenceRef.current) clearTimeout(voiceSilenceRef.current)
    voiceSilenceRef.current = setTimeout(() => {
      voiceSilenceRef.current = null
      if (voiceStopRef.current || voiceProcRef.current) return
      const text = (voiceFinalRef.current + ' ' + (voiceInterimRef.current || '')).trim()
      if (!text) return
      try { rec.stop() } catch (e) { /* ignore */ }
      processVoiceTurn(text)
    }, 2000)
  }

  async function processVoiceTurn(text) {
    if (voiceStopRef.current) return
    voiceProcRef.current = true
    setVoicePhaseBoth('thinking')
    setVoiceText(text)
    const aiId = await startRun(text)
    voiceProcRef.current = false
    if (!aiId) {
      if (!voiceStopRef.current) {
        setVoicePhaseBoth('speaking')
        speakText('Run shuru nahi ho paya, dobara bolo.', () => {
          if (!voiceStopRef.current) startVoiceListening()
        })
      }
      return
    }
    voiceMsgRef.current = aiId
  }

  function startVoiceListening() {
    if (voiceStopRef.current || voiceProcRef.current) return
    if (voiceRecRef.current) return
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition
    if (!SR) {
      setVoiceError('Is browser me live voice nahi chalti')
      setVoicePhaseBoth('error')
      return
    }
    try {
      const rec = new SR()
      rec.lang = 'hi-IN'
      rec.continuous = true
      rec.interimResults = true
      voiceFinalRef.current = ''
      voiceInterimRef.current = ''
      let intentionalStop = false
      rec.onresult = (ev) => {
        let interim = ''
        let gotFinal = false
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          const r = ev.results[i]
          if (r.isFinal) { voiceFinalRef.current += r[0].transcript; gotFinal = true }
          else interim += r[0].transcript
        }
        voiceInterimRef.current = interim
        setVoiceText((voiceFinalRef.current + ' ' + interim).trim())
        if (gotFinal) {
          if (voiceSilenceRef.current) { clearTimeout(voiceSilenceRef.current); voiceSilenceRef.current = null }
          const text = voiceFinalRef.current.trim()
          intentionalStop = true
          try { rec.stop() } catch (e) { /* ignore */ }
          if (text) processVoiceTurn(text)
          else if (!voiceStopRef.current) setTimeout(startVoiceListening, 300)
          return
        }
        // Final na aaye to 2s ki khamoshi se samjho user bol chuka
        if (!voiceStopRef.current && !voiceProcRef.current) armVoiceSilenceTimer(rec)
      }
      rec.onerror = (ev) => {
        const err = ev && ev.error
        if (err === 'aborted') return
        if (err === 'not-allowed' || err === 'service-not-allowed') {
          voiceRecRef.current = null
          setVoiceError('Mic ki permission nahi mili — browser settings me allow karo.')
          setVoicePhaseBoth('error')
          return
        }
        voiceRecRef.current = null
        if (!voiceStopRef.current && !voiceProcRef.current) setTimeout(startVoiceListening, err === 'network' ? 1000 : 500)
      }
      rec.onend = () => {
        voiceRecRef.current = null
        if (voiceSilenceRef.current) { clearTimeout(voiceSilenceRef.current); voiceSilenceRef.current = null }
        if (voiceStopRef.current || intentionalStop) return
        if (voiceProcRef.current) return
        // Browser ne khud session band kar diya (pause pe) — jo bola woh process karo
        const text = (voiceFinalRef.current + ' ' + (voiceInterimRef.current || '')).trim()
        if (text) {
          processVoiceTurn(text)
          return
        }
        if (voicePhaseRef.current === 'listening') setTimeout(startVoiceListening, 200)
      }
      voiceRecRef.current = rec
      rec.start()
      setVoicePhaseBoth('listening')
    } catch (e) {
      voiceRecRef.current = null
      if (!voiceStopRef.current) setTimeout(startVoiceListening, 800)
    }
  }

  function startVoice() {
    if (!srSupported) {
      setVoiceError('Is browser me live voice nahi chalti')
      setVoicePhaseBoth('error')
      setVoiceOn(true)
      return
    }
    if (!keySaved) {
      setRunError('Pehle Settings me key save karo.')
      return
    }
    if (mode !== 'chat' && mode !== 'group') setMode('chat')
    voiceStopRef.current = false
    setVoiceOn(true)
    setVoiceError('')
    setVoiceText('')
    setSpeakingName('')
    try { fetch(`${api}/health`).catch(() => {}) } catch (e) { /* ignore */ }
    startVoiceListening()
  }

  function stopVoice() {
    voiceStopRef.current = true
    if (voiceSilenceRef.current) { clearTimeout(voiceSilenceRef.current); voiceSilenceRef.current = null }
    try { voiceRecRef.current?.stop() } catch (e) { /* ignore */ }
    voiceRecRef.current = null
    try { window.speechSynthesis?.cancel() } catch (e) { /* ignore */ }
    setVoiceOn(false)
    setVoicePhaseBoth('idle')
    setSpeakingName('')
    setVoiceText('')
  }

  function voiceStatusText() {
    switch (voicePhase) {
      case 'listening': return '👂 Sun raha hoon...'
      case 'thinking': return '🤔 Agents soch rahe hain...'
      case 'speaking': return speakingName ? `🔊 ${speakingName} bol raha hai...` : '🔊 Bol raha hai...'
      case 'error': return 'Kuch ruk gaya'
      default: return 'Bolo, main sun raha hoon...'
    }
  }

  /* ---------- Meta line: models + real latency (screenshot style) ---------- */
  function renderMeta(msg) {
    const job = msg.job
    if (!job) return null
    const result = job.status === 'done' ? job.result : null
    const lines = []

    // Run se pehle unhealthy slot working model se badla gaya ho to dikhao
    const switches = job.model_switches || []
    if (switches.length > 0) {
      lines.push({
        text: '🔀 Auto-switch: ' + switches.map((s) => s.from + ' → ' + s.to).join(', '),
        ok: true,
      })
    }

    if (result && result.answers) {
      result.answers.forEach((a, i) => {
        if (a.text) {
          lines.push({
            text: (a.switched_from ? '🔀 ' : '') + agentName(i) + ' · ' + (a.used_model || a.model) + ' · ' + fmtMs(a.latency_ms) + (a.switched_from ? ' (' + a.switched_from + ' ki jagah)' : ''),
            ok: true,
          })
        } else {
          lines.push({ text: '❌ ' + agentName(i) + ' · ' + a.model + ' — ' + (a.error || 'fail'), ok: false })
        }
      })
    } else {
      // Code / video mode — steps se models + latency nikalo
      ;(job.steps || []).forEach((st) => {
        if (!st.model) return
        lines.push({
          text: (st.status === 'failed' ? '❌ ' : '') + st.model + ' · ' + fmtMs(st.latency_ms) + (st.note ? ' — ' + st.note : ''),
          ok: st.status !== 'failed',
        })
      })
    }
    if (lines.length === 0) return null
    const total = result && result.total_ms ? ' · kul ' + fmtTotal(result.total_ms) : ''
    return (
      <div className="ma-meta">
        {lines.map((l, i) => (
          <div key={i} className={l.ok ? '' : 'ma-meta-fail'}>{l.text}</div>
        ))}
        {total && <div className="ma-meta-total">{total.replace(' · ', '')}</div>}
      </div>
    )
  }

  /* ---------- Show expander: individual agents / steps (collapsed by default) ---------- */
  function renderShow(msg) {
    const job = msg.job
    if (!job) return null
    const result = job.status === 'done' ? job.result : null
    const steps = job.steps || []

    if (msg.mode === 'chat' && result && result.answers) {
      return (
        <details className="ma-show">
          <summary>› Show</summary>
          {result.answers.map((a, i) => (
            <div key={i} className="ma-show-item">
              <div className="ma-show-head">
                <span>{a.text ? '✅' : '❌'} {agentName(i)} · {a.used_model || a.model}</span>
                <small className="muted">{fmtMs(a.latency_ms)}</small>
              </div>
              {a.switched_from && (
                <p className="ma-note">🔀 {a.switched_from} fail hua → {a.used_model} se jawab mila</p>
              )}
              {a.text
                ? <div className="ma-step-text" dangerouslySetInnerHTML={{ __html: mdToHtml(a.text) }} />
                : <p className="ma-note">{a.error || 'fail'}</p>}
            </div>
          ))}
        </details>
      )
    }

    if (steps.length === 0) return null
    return (
      <details className="ma-show">
        <summary>› Show</summary>
        {steps.map((st, i) => (
          <div key={i} className="ma-show-item">
            <div className="ma-show-head">
              <span>{statusIcon(st.status)} {st.agent}</span>
              <small className="muted">{st.model ? st.model + ' · ' : ''}{fmtMs(st.latency_ms)}</small>
            </div>
            {st.note && <p className="ma-note">{st.note}</p>}
            {st.text && <pre className="ma-step-text">{st.text}</pre>}
          </div>
        ))}
      </details>
    )
  }

  /* ---------- EK combined answer bubble ---------- */
  function renderAnswer(msg) {
    const job = msg.job
    const result = job && job.status === 'done' ? job.result : null

    if (msg.status === 'error') {
      return <p className="ma-error">❌ {msg.error || (job && job.error) || 'Kuch galat hua.'}</p>
    }
    if (msg.status === 'running') {
      const live = (job && job.steps) || []
      return (
        <div>
          <p className="ma-working">⏳ Agents kaam kar rahe hain… {fmtElapsed(elapsed)}</p>
          {live.map((st, i) => (
            <div key={i} className="ma-live-line">
              {statusIcon(st.status)} {st.agent}
              {st.model && <small className="muted"> · {st.model}</small>}
              {st.latency_ms !== null && st.latency_ms !== undefined && st.status === 'done' && (
                <small className="muted"> · {fmtMs(st.latency_ms)}</small>
              )}
              {st.note && <small className="muted"> — {st.note}</small>}
            </div>
          ))}
          {msg.mode === 'video' && (
            <p className="muted">Video banne me kuch minute lag sakte hain — app band mat karo.</p>
          )}
        </div>
      )
    }
    if (!result) return null

    if (msg.mode === 'group') {
      return (
        <div>
          <div className="ma-group">
            {(result.answers || []).map((a, i) => (
              a.text ? (
                <div key={i} className="ma-group-msg">
                  <div className="ma-group-head">
                    <span className="ma-group-name" style={{ background: `hsl(${VOICE_AGENT_STYLE[i % VOICE_AGENT_STYLE.length].hue} 90% 52%)` }}>{agentName(i)}</span>
                    <small className="muted">{a.used_model || a.model} · {fmtMs(a.latency_ms)}</small>
                  </div>
                  <div className="ma-group-text" dangerouslySetInnerHTML={{ __html: mdToHtml(a.text) }} />
                </div>
              ) : (
                <div key={i} className="ma-group-msg">
                  <div className="ma-group-head">
                    <span className="ma-group-name" style={{ background: '#999' }}>{agentName(i)}</span>
                    <small className="muted">{a.model} — {a.error || 'fail'}</small>
                  </div>
                </div>
              )
            ))}
          </div>
          {renderMeta(msg)}
          {renderShow(msg)}
        </div>
      )
    }
    if (msg.mode === 'chat') {
      return (
        <div>
          <div className="ma-final-text" dangerouslySetInnerHTML={{ __html: mdToHtml(result.final) }} />
          <button type="button" className="chip" onClick={() => { voiceStopRef.current = false; speakText(result.final, null) }}>🔊 Sunao</button>
          {renderMeta(msg)}
          {renderShow(msg)}
        </div>
      )
    }
    if (msg.mode === 'code') {
      return (
        <div>
          <pre className="ma-code">{result.code}</pre>
          <button type="button" className="wide-btn" onClick={() => copyCode(result.code)}>
            {copied ? '✅ Copy ho gaya' : '📋 Code copy karo'}
          </button>
          <p className="ma-verdict"><b>🧪 Tester:</b> {result.verdict}</p>
          {renderMeta(msg)}
          {renderShow(msg)}
        </div>
      )
    }
    // video
    return (
      <div>
        <video className="ma-video" controls playsInline src={`${api}${result.video_url}`} />
        <a className="wide-btn ma-download" href={`${api}${result.video_url}`} download>
          ⬇️ Video download karo
        </a>
        <div className="ma-final-text" dangerouslySetInnerHTML={{ __html: mdToHtml(result.caption) }} />
        <p className="muted">Prompt: {result.prompt_used}</p>
        {renderMeta(msg)}
        {renderShow(msg)}
      </div>
    )
  }

  return (
    <div className="ma-chat">
      {/* ---------- Settings (key, models) — collapsed, behaviour same as before ---------- */}
      <details className="ma-settings" open={!keySaved}>
        <summary>⚙️ Settings — key, models</summary>
        <div className="ma-keybox">
          <div className="setting-label">
            FreeLLMAPI Key <small>— tumhari unified key, sirf is phone me save hoti hai</small>
          </div>
          {!keySaved ? (
            <div className="ma-keyrow">
              <input
                type="password"
                className="ma-input"
                placeholder="Unified key yahan daalo"
                value={keyInput}
                onChange={(e) => setKeyInput(e.target.value)}
                autoComplete="off"
              />
              <button type="button" className="wide-btn ma-savebtn" onClick={saveKey}>
                Save
              </button>
            </div>
          ) : (
            <div className="ma-keyrow">
              <span className="ma-keyok">✅ Key save hai</span>
              <button type="button" className="chip" onClick={changeKey}>Key badlo</button>
              <button type="button" className="chip" onClick={() => fetchModels(key)}>
                {modelsLoading ? '...' : '🔄 Models'}
              </button>
            </div>
          )}
          {keyError && <p className="ma-error">{keyError}</p>}
          <p className="muted">
            Key FreeLLMAPI dashboard → Keys page se milti hai. Key ke bina multi-agent nahi chalega.
          </p>
        </div>

        <div className="setting-row ma-models-row">
          <span className="setting-label">4 Models <small>— har slot badal sakte ho</small></span>
        </div>
        <div className="ma-slots">
          {slots.map((s, i) => (
            <label key={i} className="ma-slot">
              <span className="ma-slot-no">{agentName(i)}</span>
              <select
                className="ma-select"
                value={s}
                onChange={(e) => setSlot(i, e.target.value)}
              >
                {modelOptions.map((id) => (
                  <option key={id} value={id}>{id}</option>
                ))}
                {!modelOptions.includes(s) && <option value={s}>{s}</option>}
              </select>
            </label>
          ))}
        </div>
        {modelsLoading && <p className="muted">Models load ho rahe hain...</p>}
        {modelInfo && modelInfo.filtered && models.length > 0 && (
          <p className="muted">
            ✅ {models.length} working models dikh rahe hain
            {modelInfo.hidden > 0 && ` · ${modelInfo.hidden} chhupe (key nahi / paused / invalid)`}
          </p>
        )}
        {modelInfo && !modelInfo.filtered && models.length > 0 && (
          <p className="ma-error">⚠️ Health filter nahi chal paya — kuch models fail ho sakte hain.</p>
        )}
        {models.length === 0 && keySaved && !modelsLoading && (
          <p className="ma-error">
            {modelInfo && modelInfo.filtered
              ? 'Koi working model nahi mila — FreeLLMAPI me key check karo (sab paused / key nahi).'
              : 'Model list nahi mili — default 4 models se kaam chalega.'}
          </p>
        )}
      </details>

      {/* ---------- Chat log — FreeLLMAPI jaisa ---------- */}
      <div className="ma-chatlog" ref={logRef}>
        {messages.length === 0 && (
          <div className="ma-empty">
            <p className="ma-empty-title">🤖 Multi-Agent</p>
            <p className="muted">4 AI models milkar ek hi task karte hain — ek hi combined jawab milega.</p>
            <p className="muted">👥 Group mode me agents ek dusre ko sun kar, ek ke baad ek bolte hain — WhatsApp group jaisi baat-cheet.</p>
            <p className="muted">Neeche task likho, mode chuno, bhej do — ya 🎙️ dabao to bol kar poochho, Agent A, B, C, D bol kar jawab denge.</p>
          </div>
        )}
        {messages.map((m) => (
          m.role === 'user' ? (
            <div key={m.id} className="ma-row right">
              <div className="ma-bubble-user">{m.task}</div>
            </div>
          ) : (
            <div key={m.id} className="ma-row left">
              <div className="ma-ai">
                {renderAnswer(m)}
              </div>
            </div>
          )
        ))}
      </div>

      {/* ---------- Mode + video options (input ke upar, compact) ---------- */}
      <div className="ma-modechips">
        {MODES.map((md) => (
          <button
            key={md.id}
            type="button"
            className={`chip ma-modechip ${mode === md.id ? 'ma-chip-on' : ''}`}
            onClick={() => setMode(md.id)}
          >
            {md.icon} {md.label}
          </button>
        ))}
        {mode === 'video' && (
          <>
            <button type="button" className={`chip ma-modechip ${aspect === '16:9' ? 'ma-chip-on' : ''}`} onClick={() => setAspect('16:9')}>16:9</button>
            <button type="button" className={`chip ma-modechip ${aspect === '9:16' ? 'ma-chip-on' : ''}`} onClick={() => setAspect('9:16')}>9:16</button>
            <select className="ma-select ma-dur" value={duration} onChange={(e) => setDuration(e.target.value)}>
              <option value="auto">Auto</option>
              <option value="5">5s</option>
              <option value="10">10s</option>
            </select>
          </>
        )}
      </div>

      {/* ---------- Bottom input bar (screenshot jaisa) ---------- */}
      <div className="ma-inputbar">
        <textarea
          className="ma-inputbar-text"
          placeholder={
            mode === 'code'
              ? 'Code task likho...'
              : mode === 'video'
                ? 'Video idea likho...'
                : mode === 'group'
                  ? 'Group discussion — sawal likho...'
                  : 'Type a message...'
          }
          value={task}
          onChange={(e) => setTask(e.target.value)}
          onKeyDown={onInputKeyDown}
          rows={1}
        />
        <button
          type="button"
          className="ma-mic"
          onClick={startVoice}
          disabled={!keySaved}
          aria-label="Live Voice"
        >
          🎙️
        </button>
        <button
          type="button"
          className="ma-send"
          onClick={() => startRun()}
          disabled={running || !keySaved || !task.trim()}
          aria-label="Bhejo"
        >
          ➤
        </button>
      </div>
      {!keySaved && <p className="muted ma-keyhint">Bhejne ke liye pehle Settings me key save karo.</p>}
      {runError && <p className="ma-error">{runError}</p>}

      {/* ---------- Live Voice overlay ---------- */}
      {voiceOn && (
        <div className="live-overlay">
          <div className="live-top">
            <span className="live-title">🎙️ Multi Live Voice</span>
            <button type="button" className="live-close" onClick={stopVoice} aria-label="Band karo">✕</button>
          </div>
          <VoiceVisualizer phase={voicePhase} speakingName={speakingName} />
          <div className="ma-voice-avatars">
            {[0, 1, 2, 3].map((i) => (
              <span
                key={i}
                className={`ma-voice-avatar ${speakingName === agentName(i) ? 'ma-voice-avatar-on' : ''}`}
                style={{ background: `hsl(${VOICE_AGENT_STYLE[i].hue} 90% 52%)` }}
              >
                {agentName(i).replace('Agent ', '')}
              </span>
            ))}
          </div>
          <div className="live-status">{voiceStatusText()}</div>
          {voiceText && (
            <div className="live-box">
              <div className="live-box-label">Tumne kaha:</div>
              <div className="live-box-text">{voiceText}</div>
            </div>
          )}
          {speakingName && (
            <div className="live-box live-reply-box">
              <div className="live-box-label">Bol raha hai:</div>
              <div className="live-box-text">{speakingName}</div>
            </div>
          )}
          {voiceError && (
            <div className="live-error">
              <p>{voiceError}</p>
            </div>
          )}
          <div className="live-controls">
            <button type="button" className="live-hangup" onClick={stopVoice}>📞 Band karo</button>
          </div>
          <p className="live-note">Bol ke sawal poochho — Agent A, B, C, D bol kar jawab denge, ek ke baad ek. Chat / Group mode me chalta hai.</p>
          {!ttsSupported && <p className="live-note">Is browser me bol kar sunana nahi chalega — jawab text me dikhega.</p>}
        </div>
      )}
    </div>
  )
}
