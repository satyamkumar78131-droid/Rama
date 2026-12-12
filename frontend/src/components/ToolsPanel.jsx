import { useEffect, useRef, useState } from 'react'
import { postJson, getJson, copyText, hinglishError } from '../api.js'
import { mdToHtml } from './MessageList.jsx'

/* 🧰 Tools / Assistant panel — Task Executor, Research, Read URL,
   Security check, Connectors, Capabilities, design prompt helpers,
   FAQ + instant replies, APK guide, GIF/GLB viewer, barcode reader.
   Backend endpoint live na ho to imaandaar message + Chat fallback —
   koi fake result nahi. */

function CopyBtn({ text, label }) {
  const [done, setDone] = useState(false)
  return (
    <button
      type="button"
      className="chip"
      onClick={async () => {
        if (await copyText(text)) {
          setDone(true)
          setTimeout(() => setDone(false), 1500)
        }
      }}
    >
      {done ? '✅ Copy ho gaya' : label || '📋 Copy karo'}
    </button>
  )
}

function ResultBox({ text }) {
  if (!text) return null
  return (
    <div className="tools-result">
      <div className="bubble-text" dangerouslySetInnerHTML={{ __html: mdToHtml(String(text)) }} />
      <div className="tools-btn-row">
        <CopyBtn text={String(text)} />
      </div>
    </div>
  )
}

function SourcesList({ sources }) {
  if (!sources || !sources.length) return null
  return (
    <div className="sources tools-sources">
      <div className="tools-sources-title">📚 Sources ({sources.length})</div>
      {sources.map((s, i) => {
        const item = typeof s === 'string' ? { url: s } : s || {}
        const label = item.title || item.source || item.name || item.url || `Source ${i + 1}`
        return (
          <div key={i} className="source-line">
            🔍{' '}
            {item.url ? (
              <a href={item.url} target="_blank" rel="noreferrer">{label}</a>
            ) : (
              <span>{label}</span>
            )}
            {item.snippet ? <div className="muted">{String(item.snippet).slice(0, 180)}</div> : null}
          </div>
        )
      })}
    </div>
  )
}

function pickText(data) {
  if (!data || typeof data !== 'object') return ''
  const v = data.result ?? data.answer ?? data.output ?? data.summary ??
    data.analysis ?? data.text ?? data.content ?? data.message ?? ''
  return typeof v === 'string' ? v : v ? JSON.stringify(v, null, 2) : ''
}

function pickSources(data) {
  if (!data || typeof data !== 'object') return []
  const s = data.sources || data.references || data.citations || []
  return Array.isArray(s) ? s : []
}

function notLive(status) {
  return status === 404 || status === 405 || status === 501
}

const CONNECTOR_GUIDE = [
  { name: 'WhatsApp', guide: 'Official raasta: WhatsApp Business app ka Away Message, ya Meta Cloud API (business number chahiye — wo number phone app se hat jayega). Unofficial automation se number ban ho sakta hai, RAMA wo nahi karega.' },
  { name: 'Instagram', guide: 'Professional account + Meta Business Suite se official connect hota hai. RAMA abhi tumhare Instagram me login nahi hai.' },
  { name: 'YouTube', guide: 'Channel Google account se juda hota hai. Upload ke liye YouTube Studio ya official API (quota limit ke saath) chahiye.' },
  { name: 'Gmail', guide: 'Google account ka official OAuth connect chahiye hoga — password kabhi chat me mat do.' },
  { name: 'Google Calendar', guide: 'Google account ka official OAuth connect chahiye hoga.' },
  { name: 'InShot', guide: 'InShot ka koi public API nahi hai — RAMA se connect nahi ho sakta. RAMA ke Video tab me edit karke file wahan le jao.' },
  { name: 'CapCut', guide: 'CapCut ka bhi public API nahi hai — timeline RAMA ke Video tab me hai, export karke CapCut me aage edit kar sakte ho.' },
]

const HONEST_LIMITS = [
  '60 minute ki 60 FPS generated video — free me abhi nahi ho sakti.',
  'Poora jawab milliseconds me — nahi; RAMA live stages + streaming dikhata hai taaki wait kam lage.',
  'Remote PC control — tumhare paas PC nahi hai, aur bina PC ke ye nahi hota.',
  'Poori device security scan / cache saaf — web app phone ke andar nahi ghus sakti; Security check sirf diye gaye text/link ko parkhta hai.',
  'Satya ki cloned voice — web app me abhi nahi hai; browser ki awaaz chalti hai.',
  'WhatsApp/Instagram unofficial automation — ban risk hai, RAMA nahi karega.',
]

const FAQS = [
  { q: 'FreeLLMAPI key kahan daalu?', a: 'More tab → FreeLLMAPI Key me daalo. Key sirf is phone me rehti hai. 401 error aaye to nayi key bana ke badal do.' },
  { q: 'Jawab aane me der kyun lagti hai?', a: 'RAMA free server par hai — server so jata hai aur jaghne me ~1 minute lag sakta hai. App khulte hi RAMA server ko jaga deta hai, aur chat me live stages dikhte hain ki kya ho raha hai.' },
  { q: 'Model kaise badlu?', a: 'Chat ke upar "Best" wale button par tap karo — wahan saare available models dikhenge. Best = sabse achha available model khud chunta hai.' },
  { q: 'Meri baatein share hoti hain kya?', a: 'Nahi. Chat aur memory RAMA ke apne database me rehti hai taaki RAMA yaad rakh sake. Key sirf tumhare phone me hai.' },
  { q: 'RAMA ko APK kaise banau?', a: 'Tools → "APK kaise banau" section me website se banane ke steps diye hain.' },
  { q: 'Awaaz band / badalni hai?', a: 'More tab me AI Voice band kar sakte ho, aur wahi se browser ki dusri awaaz bhi chun sakte ho.' },
]

const TEMPLATES = [
  { title: 'Order confirm', text: 'Namaste {naam} ji 🙏 Aapka order confirm ho gaya hai. {product} jald hi bhej diya jayega. Dhanyavaad!' },
  { title: 'Price batana', text: 'Namaste {naam} ji, {product} ki price ₹{price} hai. Delivery alag se lagegi. Order karna hai to bataiye 😊' },
  { title: 'Payment reminder', text: 'Namaste {naam} ji, {product} ka ₹{price} payment baki hai. Kripya jald bhej dijiye, taaki order ruk na jaye. Dhanyavaad 🙏' },
  { title: 'Abhi busy hoon', text: 'Namaste {naam} ji, main abhi thoda busy hoon. Thodi der me reply karta hoon 🙏' },
  { title: 'Delivery update', text: 'Namaste {naam} ji, aapka {product} nikal gaya hai aur jald pahunch jayega. Koi dikkat ho to yahin message kar dijiye.' },
  { title: 'Dhanyavaad', text: 'Bahut dhanyavaad {naam} ji 🙏 Aapka saath hi hamari taakat hai. Phir zaroor aaiyega!' },
]

/* Phone par turant security ishare — backend ke bina bhi kaam kare.
   Ye sirf ishare hain, pakka faisla nahi. */
function localSecurityCheck(text) {
  const findings = []
  const t = String(text || '')
  const urls = t.match(/https?:\/\/[^\s]+|www\.[^\s]+/gi) || []
  if (/http:\/\//i.test(t)) findings.push({ warn: true, text: 'Link http:// hai (https nahi) — surakshit nahi maana jata.' })
  if (/https?:\/\/\d{1,3}(\.\d{1,3}){3}/i.test(t)) findings.push({ warn: true, text: 'Link me website ke naam ki jagah number (IP address) hai — fraud me aisa hota hai.' })
  if (/(bit\.ly|tinyurl|t\.co|cutt\.ly|rb\.gy|shorturl|is\.gd|v\.gd)/i.test(t)) findings.push({ warn: true, text: 'Chhota (shortened) link hai — asal website chhupi hai, kholne se pehle socho.' })
  if (/\b(otp|pin|cvv|password|passcode)\b/i.test(t)) findings.push({ warn: true, text: 'OTP/PIN/password ki baat ho rahi hai — ye kisi ko kabhi mat do, bank bhi nahi maangta.' })
  if (/(kyc|account.*(band|block|freeze)|verify.*(turant|abhi|now)|turant|urgent|aaj hi|last chance)/i.test(t)) findings.push({ warn: true, text: 'Jaldi machane / account band hone ka dar dikhaya gaya hai — fraud ki pehchan hai.' })
  if (/(lottery|prize|jeet|free.*(paise|money|cash)|lakh|crore.*jeet)/i.test(t)) findings.push({ warn: true, text: 'Prize/lottery/free paise ka lalach hai — lagbhag hamesha fraud hota hai.' })
  if (/\.apk(\b|\?)/i.test(t)) findings.push({ warn: true, text: 'APK file download karne ko kaha gaya hai — anjaan APK se phone hack ho sakta hai.' })
  if (urls.length >= 3) findings.push({ warn: true, text: `${urls.length} links ek saath hain — spam jaisa lagta hai.` })
  if (!findings.length) findings.push({ warn: false, text: 'Phone wale check me koi bada khatra nahi dikha. Phir bhi anjaan link/number par bharosa soch ke karo.' })
  return findings
}

export default function ToolsPanel({ api, onSendToChat }) {
  /* ----- Task Executor ----- */
  const [taskText, setTaskText] = useState('')
  const [taskKind, setTaskKind] = useState('general')
  const [taskState, setTaskState] = useState(null) // {status, progress, steps, result, error}
  const [taskBusy, setTaskBusy] = useState(false)
  const pollRef = useRef(null)
  const taskSectionRef = useRef(null)

  /* ----- Research / Read URL / Security ----- */
  const [researchQ, setResearchQ] = useState('')
  const [researchN, setResearchN] = useState(10)
  const [research, setResearch] = useState(null)
  const [readUrl, setReadUrl] = useState('')
  const [readResult, setReadResult] = useState(null)
  const [secText, setSecText] = useState('')
  const [secResult, setSecResult] = useState(null)
  const [busy, setBusy] = useState('')

  /* ----- Connectors / Capabilities ----- */
  const [connectors, setConnectors] = useState(null)
  const [capabilities, setCapabilities] = useState(null)

  /* ----- Prompt helper ----- */
  const [design, setDesign] = useState({ type: 'Website', name: '', goal: '', style: 'Modern, saaf, phone-first', colors: '', features: '' })
  const [designPrompt, setDesignPrompt] = useState('')

  /* ----- Templates ----- */
  const [tpl, setTpl] = useState({ naam: '', product: '', price: '' })

  /* ----- GIF / GLB ----- */
  const [mediaInfo, setMediaInfo] = useState(null)
  const mediaUrlRef = useRef(null)

  /* ----- Barcode ----- */
  const [barcodeSupported] = useState(() => {
    try { return 'BarcodeDetector' in window } catch (e) { return false }
  })
  const [barcodeResult, setBarcodeResult] = useState(null)
  const [scanning, setScanning] = useState(false)
  const videoRef = useRef(null)
  const streamRef = useRef(null)
  const scanTimerRef = useRef(null)

  useEffect(() => () => {
    if (pollRef.current) clearInterval(pollRef.current)
    stopScan()
    if (mediaUrlRef.current) URL.revokeObjectURL(mediaUrlRef.current)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  /* ================= Task Executor ================= */
  function stopPolling() {
    if (pollRef.current) { clearInterval(pollRef.current); pollRef.current = null }
  }

  async function runTask(textOverride, kindOverride) {
    const task = String(textOverride != null ? textOverride : taskText).trim()
    if (!task || taskBusy) return
    stopPolling()
    setTaskBusy(true)
    setTaskState({ status: 'bhej raha hai…', steps: [], result: '', error: '' })
    try {
      const { ok, status, data } = await postJson(
        `${api}/tasks/execute`,
        { task, kind: kindOverride || taskKind },
        90000
      )
      if (!ok) {
        setTaskBusy(false)
        setTaskState({
          status: '', steps: [], result: '',
          error: notLive(status)
            ? 'Task Executor backend me abhi live nahi hai. Tab tak ye kaam Chat me bhej do — RAMA wahi kar dega.'
            : hinglishError(null, status, data.detail),
          fallbackTask: task,
        })
        return
      }
      const jobId = data.job_id || data.id || data.task_id
      if (!jobId) {
        // Kuch backend seedha result de dete hain
        setTaskBusy(false)
        setTaskState({ status: 'ho gaya', steps: [], result: pickText(data), error: '' })
        return
      }
      setTaskState({ status: 'chal raha hai…', steps: [], result: '', error: '' })
      let polls = 0
      let failures = 0
      let inFlight = false
      pollRef.current = setInterval(async () => {
        if (inFlight) return
        inFlight = true
        polls += 1
        if (polls > 150) {
          stopPolling()
          setTaskBusy(false)
          setTaskState((s) => ({ ...(s || {}), error: 'Task bahut der se chal raha hai — thodi der baad phir try karo.' }))
          return
        }
        try {
          const r = await getJson(`${api}/tasks/${encodeURIComponent(jobId)}`, 30000)
          if (!r.ok) throw new Error('poll failed')
          failures = 0
          const d = r.data || {}
          const st = String(d.status || d.state || 'chal raha hai').toLowerCase()
          const stepsRaw = d.steps || d.activity || d.logs || []
          const steps = (Array.isArray(stepsRaw) ? stepsRaw : []).map((s) =>
            typeof s === 'string' ? s : s.label || s.text || s.step || JSON.stringify(s)
          )
          let progress = d.progress != null ? d.progress : d.percent
          if (typeof progress === 'number' && progress <= 1) progress = Math.round(progress * 100)
          const result = pickText(d)
          const terminal = ['done', 'completed', 'complete', 'success', 'finished', 'error', 'failed', 'cancelled'].includes(st)
          const stillRunning = ['running', 'pending', 'queued', 'processing', 'started'].includes(st)
          setTaskState({
            status: st,
            progress: typeof progress === 'number' ? progress : null,
            steps,
            result,
            error: d.error ? String(d.error) : '',
          })
          if (terminal || (result && !stillRunning)) {
            stopPolling()
            setTaskBusy(false)
          }
        } catch (e) {
          failures += 1
          if (failures >= 5) {
            stopPolling()
            setTaskBusy(false)
            setTaskState((s) => ({ ...(s || {}), error: 'Task ki khabar nahi mil rahi — net/server check karke dobara try karo.' }))
          }
        } finally {
          inFlight = false
        }
      }, 2000)
    } catch (e) {
      setTaskBusy(false)
      setTaskState({ status: '', steps: [], result: '', error: hinglishError(e), fallbackTask: task })
    }
  }

  /* ================= Research / Read URL / Security ================= */
  async function runResearch() {
    const query = researchQ.trim()
    if (!query || busy) return
    setBusy('research')
    setResearch(null)
    try {
      const { ok, status, data } = await postJson(`${api}/research`, { query, max_sources: Number(researchN) }, 150000)
      if (!ok) {
        setResearch({
          error: notLive(status)
            ? 'Research backend me abhi live nahi hai. Ye sawaal Chat me poochho — RAMA web search karke jawab dega.'
            : hinglishError(null, status, data.detail),
          fallback: query,
        })
      } else {
        setResearch({ text: pickText(data), sources: pickSources(data) })
      }
    } catch (e) {
      setResearch({ error: hinglishError(e), fallback: query })
    } finally {
      setBusy('')
    }
  }

  async function runReadUrl() {
    const url = readUrl.trim()
    if (!url || busy) return
    setBusy('read')
    setReadResult(null)
    try {
      const { ok, status, data } = await postJson(`${api}/read-url`, { url }, 120000)
      if (!ok) {
        setReadResult({
          error: notLive(status)
            ? 'Read URL backend me abhi live nahi hai. Link Chat me bhej do — RAMA padh ke bata dega.'
            : hinglishError(null, status, data.detail),
          fallback: `Is link ko padh ke asaan Hinglish me samjhao: ${url}`,
        })
      } else {
        const text = pickText(data)
        setReadResult({
          title: data.title || '',
          text,
          chars: text ? text.length : 0,
          sources: pickSources(data),
          url,
        })
      }
    } catch (e) {
      setReadResult({ error: hinglishError(e), fallback: `Is link ko padh ke asaan Hinglish me samjhao: ${url}` })
    } finally {
      setBusy('')
    }
  }

  async function runSecurity() {
    const text = secText.trim()
    if (!text || busy) return
    setBusy('security')
    const local = localSecurityCheck(text)
    setSecResult({ local, backend: null, error: '' })
    try {
      const { ok, status, data } = await postJson(`${api}/security/analyze`, { text }, 90000)
      if (!ok) {
        setSecResult({
          local,
          backend: null,
          error: notLive(status)
            ? 'Gehra security check backend me abhi live nahi hai — upar phone wala turant check hi hai.'
            : hinglishError(null, status, data.detail),
        })
      } else {
        const reasons = data.reasons || data.findings || data.warnings || []
        setSecResult({
          local,
          error: '',
          backend: {
            verdict: data.verdict || data.risk || data.level || '',
            score: data.score != null ? data.score : data.risk_score,
            text: pickText(data),
            reasons: (Array.isArray(reasons) ? reasons : []).map((r) =>
              typeof r === 'string' ? r : r.text || r.reason || JSON.stringify(r)
            ),
          },
        })
      }
    } catch (e) {
      setSecResult({ local, backend: null, error: hinglishError(e) })
    } finally {
      setBusy('')
    }
  }

  /* ================= Connectors / Capabilities ================= */
  async function loadConnectors() {
    setBusy('connectors')
    try {
      const { ok, data } = await getJson(`${api}/connectors/status`, 60000)
      if (!ok) throw new Error('no')
      let list = []
      if (Array.isArray(data)) list = data
      else if (Array.isArray(data.connectors)) list = data.connectors
      else if (data && typeof data === 'object') {
        list = Object.entries(data).map(([name, v]) =>
          typeof v === 'object' && v !== null ? { name, ...v } : { name, status: v }
        )
      }
      setConnectors({ live: true, list })
    } catch (e) {
      setConnectors({ live: false, list: [] })
    } finally {
      setBusy('')
    }
  }

  async function loadCapabilities() {
    setBusy('capabilities')
    try {
      const { ok, data } = await getJson(`${api}/capabilities`, 60000)
      if (!ok) throw new Error('no')
      setCapabilities({ live: true, data })
    } catch (e) {
      setCapabilities({ live: false, data: null })
    } finally {
      setBusy('')
    }
  }

  function connectorStatusLabel(c) {
    if (c.connected === true) return '🟢 Connected'
    const s = String(c.status || c.state || '').toLowerCase()
    if (s.includes('connect') && !s.includes('not') && !s.includes('dis')) return '🟢 Connected'
    if (s.includes('setup')) return '🟠 Setup chahiye'
    if (s) return `⚪ ${c.status || c.state}`
    return '⚪ Connected nahi'
  }

  /* ================= Design prompt helper ================= */
  function buildDesignPrompt() {
    const d = design
    const lines = [
      `Mujhe ek ${d.type} design karna hai${d.name ? ` — naam: "${d.name}"` : ''}.`,
      d.goal ? `Kaam/goal: ${d.goal}` : '',
      `Style: ${d.style}.`,
      d.colors ? `Colours: ${d.colors}.` : 'Colours: premium aur saaf, zyada bhadkila nahi.',
      d.features ? `Pages/features: ${d.features}.` : '',
      'Phone-first (Vivo T4 5G, mobile data) rakho, free tools hi use karo.',
      'Pehle pura plan do (sections, layout, colours, fonts), phir ready-to-use code/prompt do jo main seedha use kar sakun.',
      'Jawab asaan Hinglish me do, copy karne layak format me.',
    ].filter(Boolean)
    const prompt = lines.join('\n')
    setDesignPrompt(prompt)
    return prompt
  }

  /* ================= GIF / GLB ================= */
  async function handleMediaFile(file) {
    if (!file) return
    if (mediaUrlRef.current) { URL.revokeObjectURL(mediaUrlRef.current); mediaUrlRef.current = null }
    const name = file.name || 'file'
    const ext = name.split('.').pop().toLowerCase()
    const sizeKb = Math.round(file.size / 1024)
    try {
      if (ext === 'gif' || (file.type || '').startsWith('image/')) {
        const url = URL.createObjectURL(file)
        mediaUrlRef.current = url
        const dims = await new Promise((resolve) => {
          const img = new Image()
          img.onload = () => resolve(`${img.naturalWidth}×${img.naturalHeight}px`)
          img.onerror = () => resolve('')
          img.src = url
        })
        setMediaInfo({ kind: 'image', name, sizeKb, dims, url })
      } else if (ext === 'glb' || ext === 'gltf') {
        let info = { kind: 'model', name, sizeKb }
        if (ext === 'glb') {
          const buf = await file.slice(0, 1024 * 1024).arrayBuffer()
          const view = new DataView(buf)
          const magic = view.getUint32(0, true)
          if (magic !== 0x46546c67) throw new Error('bad glb')
          info.version = view.getUint32(4, true)
          const jsonLen = view.getUint32(12, true)
          const jsonBytes = new Uint8Array(buf, 20, Math.min(jsonLen, buf.byteLength - 20))
          const json = JSON.parse(new TextDecoder().decode(jsonBytes))
          info.generator = json.asset && json.asset.generator
          info.meshes = (json.meshes || []).length
          info.nodes = (json.nodes || []).length
          info.materials = (json.materials || []).length
          info.animations = (json.animations || []).length
        } else {
          const json = JSON.parse(await file.text())
          info.generator = json.asset && json.asset.generator
          info.meshes = (json.meshes || []).length
          info.nodes = (json.nodes || []).length
          info.materials = (json.materials || []).length
          info.animations = (json.animations || []).length
        }
        setMediaInfo(info)
      } else {
        setMediaInfo({ kind: 'other', name, sizeKb })
      }
    } catch (e) {
      setMediaInfo({ kind: 'error', name, sizeKb })
    }
  }

  /* ================= Barcode ================= */
  async function detectIn(source) {
    const detector = new window.BarcodeDetector()
    const codes = await detector.detect(source)
    return codes && codes.length ? codes[0] : null
  }

  async function handleBarcodeImage(file) {
    if (!file) return
    setBarcodeResult(null)
    try {
      const bitmap = await createImageBitmap(file)
      const code = await detectIn(bitmap)
      if (code) setBarcodeResult({ value: code.rawValue, format: code.format })
      else setBarcodeResult({ error: 'Photo me koi barcode/QR nahi mila — saaf, paas se li photo try karo.' })
    } catch (e) {
      setBarcodeResult({ error: 'Barcode padh nahi paya — dusri photo try karo.' })
    }
  }

  function stopScan() {
    if (scanTimerRef.current) { clearInterval(scanTimerRef.current); scanTimerRef.current = null }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop())
      streamRef.current = null
    }
    setScanning(false)
  }

  async function startScan() {
    setBarcodeResult(null)
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: 'environment' },
        audio: false,
      })
      streamRef.current = stream
      setScanning(true)
      setTimeout(() => {
        if (videoRef.current) {
          videoRef.current.srcObject = stream
          videoRef.current.play().catch(() => {})
        }
      }, 60)
      scanTimerRef.current = setInterval(async () => {
        if (!videoRef.current || videoRef.current.readyState < 2) return
        try {
          const code = await detectIn(videoRef.current)
          if (code) {
            setBarcodeResult({ value: code.rawValue, format: code.format })
            stopScan()
          }
        } catch (e) { /* frame skip */ }
      }, 400)
    } catch (e) {
      setBarcodeResult({ error: 'Camera ki permission nahi mili — browser settings me camera allow karo, ya photo se barcode padho.' })
    }
  }

  const fillTemplate = (text) => text
    .replaceAll('{naam}', tpl.naam || 'dost')
    .replaceAll('{product}', tpl.product || 'product')
    .replaceAll('{price}', tpl.price || '—')

  return (
    <div className="tab-view tools-view">
      <h2 className="tab-title">🧰 Tools</h2>
      <p className="muted tools-intro">
        Task chalao, research karo, link padho, fraud check karo — sab yahin.
        Jo cheez backend me abhi live nahi, wo saaf likha milega.
      </p>

      {/* ============ Task Executor ============ */}
      <details className="tools-section" open ref={taskSectionRef}>
        <summary>⚡ Task Executor — kaam do, live progress dekho</summary>
        <div className="tools-body">
          <textarea
            className="tools-textarea"
            rows={3}
            placeholder="Task likho… jaise: mere tools website ke liye 5 naye feature ideas do, har ek ka fayda bhi batao"
            value={taskText}
            onChange={(e) => setTaskText(e.target.value)}
            aria-label="Task"
          />
          <div className="tools-btn-row">
            <select
              className="ma-select tools-kind"
              value={taskKind}
              onChange={(e) => setTaskKind(e.target.value)}
              aria-label="Task ki kism"
            >
              <option value="general">General</option>
              <option value="code">Code</option>
              <option value="research">Research</option>
              <option value="design">Design</option>
              <option value="writing">Likhna</option>
            </select>
            <button type="button" className="wide-btn tools-run" disabled={taskBusy || !taskText.trim()} onClick={() => runTask()}>
              {taskBusy ? '⏳ Chal raha hai…' : '▶️ Task chalao'}
            </button>
          </div>
          {taskState && (
            <div className="tools-status" role="status" aria-live="polite">
              {taskState.status && <div className="tools-status-line">Status: <b>{taskState.status}</b></div>}
              {taskState.progress != null && (
                <div className="tools-progress" aria-label={`Progress ${taskState.progress}%`}>
                  <div className="tools-progress-fill" style={{ width: `${Math.min(100, Math.max(0, taskState.progress))}%` }} />
                  <span>{taskState.progress}%</span>
                </div>
              )}
              {taskState.steps && taskState.steps.length > 0 && (
                <div className="activity-log">
                  {taskState.steps.map((s, i) => (
                    <div key={i} className="activity-log-line">
                      {i === taskState.steps.length - 1 && taskBusy ? '⏳' : '✓'} {s}
                    </div>
                  ))}
                </div>
              )}
              {taskState.error && <p className="ma-error">{taskState.error}</p>}
              {taskState.error && taskState.fallbackTask && (
                <button type="button" className="chip" onClick={() => onSendToChat(taskState.fallbackTask)}>
                  💬 Ye kaam Chat me bhejo
                </button>
              )}
              <ResultBox text={taskState.result} />
            </div>
          )}
        </div>
      </details>

      {/* ============ Research ============ */}
      <details className="tools-section">
        <summary>🔎 Research — sources ke saath jawab</summary>
        <div className="tools-body">
          <input
            className="tools-input"
            type="text"
            placeholder="Research sawaal… jaise: 2026 me free AI video tools kaun se hain"
            value={researchQ}
            onChange={(e) => setResearchQ(e.target.value)}
            aria-label="Research sawaal"
          />
          <div className="tools-btn-row">
            <select className="ma-select tools-kind" value={researchN} onChange={(e) => setResearchN(e.target.value)} aria-label="Kitne sources">
              <option value={5}>5 sources</option>
              <option value={10}>10 sources</option>
              <option value={20}>20 sources</option>
            </select>
            <button type="button" className="wide-btn tools-run" disabled={busy === 'research' || !researchQ.trim()} onClick={runResearch}>
              {busy === 'research' ? '⏳ Research ho rahi hai…' : '🔎 Research karo'}
            </button>
          </div>
          {research && research.error && (
            <>
              <p className="ma-error">{research.error}</p>
              <button type="button" className="chip" onClick={() => onSendToChat(research.fallback)}>
                💬 Chat me poochho
              </button>
            </>
          )}
          {research && !research.error && (
            <>
              <ResultBox text={research.text} />
              <SourcesList sources={research.sources} />
            </>
          )}
        </div>
      </details>

      {/* ============ Read URL ============ */}
      <details className="tools-section">
        <summary>🔗 Read URL — link padh ke samjhao</summary>
        <div className="tools-body">
          <input
            className="tools-input"
            type="url"
            inputMode="url"
            placeholder="https://… link yahan chipkao"
            value={readUrl}
            onChange={(e) => setReadUrl(e.target.value)}
            aria-label="Link"
          />
          <button type="button" className="wide-btn tools-run" disabled={busy === 'read' || !readUrl.trim()} onClick={runReadUrl}>
            {busy === 'read' ? '⏳ Link padh raha hai…' : '🔗 Link padho'}
          </button>
          {readResult && readResult.error && (
            <>
              <p className="ma-error">{readResult.error}</p>
              <button type="button" className="chip" onClick={() => onSendToChat(readResult.fallback)}>
                💬 Chat me bhejo
              </button>
            </>
          )}
          {readResult && !readResult.error && (
            <>
              {readResult.title && <div className="tools-status-line"><b>{readResult.title}</b></div>}
              <p className="muted">{readResult.chars} characters padhe gaye.</p>
              <ResultBox text={readResult.text ? readResult.text.slice(0, 6000) : ''} />
              <div className="tools-btn-row">
                <button
                  type="button"
                  className="chip"
                  onClick={() => onSendToChat(`Is link ka asaan Hinglish me summary do, main points ke saath: ${readResult.url}`)}
                >
                  💬 Summary Chat me poochho
                </button>
              </div>
              <SourcesList sources={readResult.sources} />
            </>
          )}
        </div>
      </details>

      {/* ============ Security check ============ */}
      <details className="tools-section">
        <summary>🛡️ Security Check — fraud / spam parkho</summary>
        <div className="tools-body">
          <p className="muted">
            Koi ajeeb message, link ya offer aaya hai? Yahan chipkao — RAMA
            parkhega ki fraud/spam to nahi. OTP/password yahan bhi mat likho.
          </p>
          <textarea
            className="tools-textarea"
            rows={4}
            placeholder="Shak wala message ya link yahan chipkao…"
            value={secText}
            onChange={(e) => setSecText(e.target.value)}
            aria-label="Shak wala text"
          />
          <button type="button" className="wide-btn tools-run" disabled={busy === 'security' || !secText.trim()} onClick={runSecurity}>
            {busy === 'security' ? '⏳ Parkh raha hai…' : '🛡️ Check karo'}
          </button>
          {secResult && (
            <div className="tools-status" role="status">
              <div className="tools-status-line"><b>📱 Phone par turant check:</b></div>
              {secResult.local.map((f, i) => (
                <div key={i} className={f.warn ? 'sec-warn' : 'sec-ok'}>
                  {f.warn ? '⚠️' : '✅'} {f.text}
                </div>
              ))}
              {secResult.backend && (
                <>
                  <div className="tools-status-line">
                    <b>🛰️ RAMA ka gehra check:</b>{' '}
                    {secResult.backend.verdict && <span>{secResult.backend.verdict}</span>}
                    {secResult.backend.score != null && <span> (score: {secResult.backend.score})</span>}
                  </div>
                  {secResult.backend.reasons.map((r, i) => (
                    <div key={i} className="sec-warn">• {r}</div>
                  ))}
                  <ResultBox text={secResult.backend.text} />
                </>
              )}
              {secResult.error && <p className="muted">{secResult.error}</p>}
            </div>
          )}
        </div>
      </details>

      {/* ============ Design prompt helper ============ */}
      <details className="tools-section">
        <summary>🎨 Design Helper — Website / App / Portfolio</summary>
        <div className="tools-body">
          <div className="tools-form">
            <label>
              Kya banana hai?
              <select className="ma-select" value={design.type} onChange={(e) => setDesign({ ...design, type: e.target.value })}>
                <option>Website</option>
                <option>Mobile App</option>
                <option>Portfolio</option>
                <option>Poster / Logo</option>
                <option>Landing Page</option>
              </select>
            </label>
            <label>
              Naam
              <input className="tools-input" value={design.name} onChange={(e) => setDesign({ ...design, name: e.target.value })} placeholder="jaise: Satya Tools" />
            </label>
            <label>
              Kaam / goal
              <input className="tools-input" value={design.goal} onChange={(e) => setDesign({ ...design, goal: e.target.value })} placeholder="jaise: free tools se ad earning" />
            </label>
            <label>
              Style
              <input className="tools-input" value={design.style} onChange={(e) => setDesign({ ...design, style: e.target.value })} />
            </label>
            <label>
              Colours
              <input className="tools-input" value={design.colors} onChange={(e) => setDesign({ ...design, colors: e.target.value })} placeholder="jaise: gehra neela + sona" />
            </label>
            <label>
              Pages / features
              <input className="tools-input" value={design.features} onChange={(e) => setDesign({ ...design, features: e.target.value })} placeholder="jaise: Home, Tools, About, Contact" />
            </label>
          </div>
          <button type="button" className="wide-btn tools-run" onClick={buildDesignPrompt}>
            ✨ Prompt banao
          </button>
          {designPrompt && (
            <>
              <ResultBox text={designPrompt} />
              <div className="tools-btn-row">
                <button type="button" className="chip" onClick={() => onSendToChat(designPrompt)}>
                  💬 Chat me bhejo
                </button>
                <button
                  type="button"
                  className="chip"
                  disabled={taskBusy}
                  onClick={() => {
                    setTaskText(designPrompt)
                    if (taskSectionRef.current) taskSectionRef.current.open = true
                    runTask(designPrompt, 'design')
                  }}
                >
                  ⚡ Task Executor me chalao
                </button>
              </div>
            </>
          )}
        </div>
      </details>

      {/* ============ Connectors ============ */}
      <details className="tools-section" onToggle={(e) => { if (e.target.open && !connectors) loadConnectors() }}>
        <summary>🔌 Connectors — WhatsApp, Instagram, Gmail…</summary>
        <div className="tools-body">
          <button type="button" className="chip" disabled={busy === 'connectors'} onClick={loadConnectors}>
            {busy === 'connectors' ? '⏳ Check ho raha hai…' : '🔄 Status check karo'}
          </button>
          {connectors && !connectors.live && (
            <p className="muted tools-note">
              Backend se connector status nahi mila — isliye koi bhi connector
              connected nahi maana jayega. Neeche har ek ka official setup
              raasta diya hai. RAMA kabhi tumhara password nahi maangega.
            </p>
          )}
          {connectors && connectors.live && connectors.list.length > 0 && (
            <div className="tools-list">
              {connectors.list.map((c, i) => (
                <div key={i} className="tools-list-item">
                  <div className="tools-list-head">
                    <b>{c.name || c.id || `Connector ${i + 1}`}</b>
                    <span>{connectorStatusLabel(c)}</span>
                  </div>
                  {(c.detail || c.description || c.setup || c.how_to) && (
                    <p className="muted">{c.detail || c.description || c.setup || c.how_to}</p>
                  )}
                  {(c.setup_url || c.url || c.link) && (
                    <a href={c.setup_url || c.url || c.link} target="_blank" rel="noreferrer">Setup kholo ↗</a>
                  )}
                </div>
              ))}
            </div>
          )}
          {(!connectors || !connectors.live || connectors.list.length === 0) && (
            <div className="tools-list">
              {CONNECTOR_GUIDE.map((c) => (
                <div key={c.name} className="tools-list-item">
                  <div className="tools-list-head">
                    <b>{c.name}</b>
                    <span>⚪ Connected nahi</span>
                  </div>
                  <p className="muted">{c.guide}</p>
                </div>
              ))}
            </div>
          )}
        </div>
      </details>

      {/* ============ Capabilities ============ */}
      <details className="tools-section" onToggle={(e) => { if (e.target.open && !capabilities) loadCapabilities() }}>
        <summary>🧩 RAMA kya kar sakta hai — imaandaar list</summary>
        <div className="tools-body">
          <button type="button" className="chip" disabled={busy === 'capabilities'} onClick={loadCapabilities}>
            {busy === 'capabilities' ? '⏳ Load ho raha hai…' : '🔄 Backend se list lao'}
          </button>
          {capabilities && capabilities.live ? (
            <CapabilityList data={capabilities.data} />
          ) : (
            <div className="tools-list">
              {[
                'Chat + web search + sources ke saath jawab (live stages dikhte hain)',
                'Multi-Agent: 4 models milke jawab, judge best chunta hai',
                'Live Voice baat-cheet (browser awaaz)',
                'Video editor: trim, filter, text, export',
                'Memory: "yaad rakho…" bolne par yaad rakhta hai',
                'Task Executor, Research, Read URL, Security check (Tools me)',
                'Code likhna, galti dhundhna, samjhana',
                'Design/app/website ke plan aur prompt banana',
              ].map((s) => (
                <div key={s} className="sec-ok">✅ {s}</div>
              ))}
            </div>
          )}
          <div className="tools-status-line"><b>🚫 Abhi nahi ho sakta (saaf baat):</b></div>
          {HONEST_LIMITS.map((s) => (
            <div key={s} className="sec-warn">• {s}</div>
          ))}
        </div>
      </details>

      {/* ============ FAQ + Instant replies ============ */}
      <details className="tools-section">
        <summary>❓ FAQ + ⚡ Instant Reply templates</summary>
        <div className="tools-body">
          {FAQS.map((f) => (
            <details key={f.q} className="faq-item">
              <summary>{f.q}</summary>
              <p className="muted">{f.a}</p>
            </details>
          ))}
          <div className="tools-status-line"><b>⚡ Ready replies — naam/product bharo, copy karo:</b></div>
          <div className="tools-form">
            <label>Naam<input className="tools-input" value={tpl.naam} onChange={(e) => setTpl({ ...tpl, naam: e.target.value })} placeholder="grahak ka naam" /></label>
            <label>Product<input className="tools-input" value={tpl.product} onChange={(e) => setTpl({ ...tpl, product: e.target.value })} placeholder="product ka naam" /></label>
            <label>Price ₹<input className="tools-input" inputMode="numeric" value={tpl.price} onChange={(e) => setTpl({ ...tpl, price: e.target.value })} placeholder="499" /></label>
          </div>
          {TEMPLATES.map((t) => (
            <div key={t.title} className="tools-list-item">
              <div className="tools-list-head"><b>{t.title}</b></div>
              <p className="template-text">{fillTemplate(t.text)}</p>
              <CopyBtn text={fillTemplate(t.text)} />
            </div>
          ))}
        </div>
      </details>

      {/* ============ APK guide ============ */}
      <details className="tools-section">
        <summary>📱 APK kaise banau — website se steps</summary>
        <div className="tools-body">
          <p className="muted">
            RAMA ke andar se seedha APK export abhi nahi hota. Website ko APK
            banane ke free raaste ye hain:
          </p>
          <ol className="tools-steps">
            <li><b>PWABuilder</b> (pwabuilder.com) — website ka URL daalo, "Package for Android" chuno, APK/AAB download karo. Iske liye website me manifest + service worker hona chahiye; RAMA me wo add hote hi ye raasta chalega.</li>
            <li><b>Website wrapper sites</b> (jaise Median.co, AppsGeyser) — URL daalo, APK banao. Free plan me aksar unka naam/ads aata hai aur limit hoti hai, dhyaan se padh ke use karo.</li>
            <li>APK phone me install karne ke liye "unknown apps install" allow karna pad sakta hai — sirf apni banayi APK ke liye hi allow karo.</li>
            <li>Play Store par daalna hai to AAB file + Google Play developer account chahiye, jo paid hai — free me nahi hota.</li>
          </ol>
          <button
            type="button"
            className="chip"
            onClick={() => onSendToChat('Meri website ko APK banane ka sabse asaan free tareeka step-by-step batao, phone se hi karna hai.')}
          >
            💬 RAMA se steps poochho
          </button>
        </div>
      </details>

      {/* ============ GIF / GLB ============ */}
      <details className="tools-section">
        <summary>🖼️ GIF / GLB viewer</summary>
        <div className="tools-body">
          <p className="muted">
            GIF yahin chalega. GLB (3D model) ki jaankari dikhegi — poora 3D
            preview heavy library maangta hai, wo abhi nahi lagayi taaki app
            phone par halka rahe.
          </p>
          <label className="wide-btn tools-file-btn">
            📂 GIF / GLB file chunno
            <input
              type="file"
              hidden
              accept=".gif,.glb,.gltf,image/gif"
              onChange={(e) => { handleMediaFile(e.target.files && e.target.files[0]); e.target.value = '' }}
            />
          </label>
          {mediaInfo && mediaInfo.kind === 'image' && (
            <div className="tools-status">
              <img src={mediaInfo.url} alt={mediaInfo.name} className="tools-gif" />
              <p className="muted">{mediaInfo.name} · {mediaInfo.sizeKb} KB{mediaInfo.dims ? ` · ${mediaInfo.dims}` : ''}</p>
            </div>
          )}
          {mediaInfo && mediaInfo.kind === 'model' && (
            <div className="tools-status">
              <div className="tools-glb-box" aria-hidden="true">🧊</div>
              <p className="muted">
                {mediaInfo.name} · {mediaInfo.sizeKb} KB
                {mediaInfo.version ? ` · glTF v${mediaInfo.version}` : ''}
                {mediaInfo.generator ? ` · banaya: ${mediaInfo.generator}` : ''}
              </p>
              <p className="muted">
                Meshes: {mediaInfo.meshes} · Nodes: {mediaInfo.nodes} ·
                Materials: {mediaInfo.materials} · Animations: {mediaInfo.animations}
              </p>
              <button
                type="button"
                className="chip"
                onClick={() => onSendToChat(`Maine ek 3D model file dekhi: ${mediaInfo.name} (${mediaInfo.meshes} meshes, ${mediaInfo.animations} animations). GLB file ko game/app me use karne ka tareeka batao.`)}
              >
                💬 RAMA se GLB ke baare me poochho
              </button>
            </div>
          )}
          {mediaInfo && mediaInfo.kind === 'other' && (
            <p className="ma-error">Ye file GIF/GLB nahi hai — .gif ya .glb file chunno.</p>
          )}
          {mediaInfo && mediaInfo.kind === 'error' && (
            <p className="ma-error">File padh nahi paya — sahi GLB/GIF hai ya nahi, check karo.</p>
          )}
        </div>
      </details>

      {/* ============ Barcode ============ */}
      <details className="tools-section">
        <summary>📷 Barcode / QR reader</summary>
        <div className="tools-body">
          {!barcodeSupported ? (
            <p className="muted">
              Is browser me barcode padhne ki suvidha (BarcodeDetector) nahi
              hai. Chrome Android me aam taur par hoti hai — wahan RAMA khol
              ke try karo.
            </p>
          ) : (
            <>
              <div className="tools-btn-row">
                {scanning ? (
                  <button type="button" className="wide-btn tools-run tools-stop" onClick={stopScan}>
                    ⏹️ Camera band karo
                  </button>
                ) : (
                  <button type="button" className="wide-btn tools-run" onClick={startScan}>
                    📷 Camera se scan karo
                  </button>
                )}
                <label className="chip tools-file-chip">
                  🖼️ Photo se padho
                  <input
                    type="file"
                    hidden
                    accept="image/*"
                    onChange={(e) => { handleBarcodeImage(e.target.files && e.target.files[0]); e.target.value = '' }}
                  />
                </label>
              </div>
              {scanning && (
                <video ref={videoRef} className="tools-scan-video" playsInline muted aria-label="Barcode scan camera" />
              )}
              {barcodeResult && barcodeResult.error && <p className="ma-error">{barcodeResult.error}</p>}
              {barcodeResult && barcodeResult.value && (
                <div className="tools-status" role="status">
                  <div className="tools-status-line">
                    <b>{barcodeResult.format || 'Barcode'}:</b> {barcodeResult.value}
                  </div>
                  <div className="tools-btn-row">
                    <CopyBtn text={barcodeResult.value} />
                    {/^https?:\/\//i.test(barcodeResult.value) && (
                      <a className="chip tools-link-chip" href={barcodeResult.value} target="_blank" rel="noreferrer">
                        🔗 Link kholo
                      </a>
                    )}
                    <button
                      type="button"
                      className="chip"
                      onClick={() => onSendToChat(`Maine ye barcode/QR scan kiya: ${barcodeResult.value}. Ye kya hai, samjhao.`)}
                    >
                      💬 RAMA se poochho
                    </button>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      </details>
    </div>
  )
}

function CapabilityList({ data }) {
  let items = []
  if (Array.isArray(data)) items = data
  else if (Array.isArray(data.capabilities)) items = data.capabilities
  else if (data && typeof data === 'object') {
    const avail = (data.available || []).map((x) => ({ name: typeof x === 'string' ? x : x.name, ok: true, detail: x && x.detail }))
    const unavail = (data.unavailable || []).map((x) => ({ name: typeof x === 'string' ? x : x.name, ok: false, detail: x && x.detail }))
    items = [...avail, ...unavail]
  }
  if (!items.length) return <p className="muted">Backend ne khali list bheji.</p>
  return (
    <div className="tools-list">
      {items.map((c, i) => {
        const item = typeof c === 'string' ? { name: c } : c || {}
        const ok = item.available !== false && item.ok !== false &&
          !/unavailable|not|no\b/i.test(String(item.status || ''))
        return (
          <div key={i} className={ok ? 'sec-ok' : 'sec-warn'}>
            {ok ? '✅' : '🚫'} {item.name || item.title || `Capability ${i + 1}`}
            {item.detail ? <span className="muted"> — {item.detail}</span> : null}
          </div>
        )
      })}
    </div>
  )
}
