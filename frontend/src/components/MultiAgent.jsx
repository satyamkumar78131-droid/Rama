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
  async function startRun() {
    if (!key) {
      setRunError('Pehle FreeLLMAPI unified key daalo — upar Settings me.')
      return
    }
    if (!task.trim()) {
      setRunError('Pehle task likho — kya karwana hai?')
      return
    }
    if (running) return
    const text = task.trim()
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
        return
      }
      const jobId = data.job_id
      pollRef.current = setInterval(() => pollJob(aiId, jobId), 1500)
      timerRef.current = setInterval(() => setElapsed((s) => s + 1), 1000)
      pollJob(aiId, jobId)
    } catch (e) {
      setRunning(false)
      setMessages((prev) => prev.map((m) => (
        m.id === aiId ? { ...m, status: 'error', error: 'Backend se connect nahi ho pa raha — dobara try karo.' } : m
      )))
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

    if (result && result.agents) {
      result.agents.forEach((a) => {
        lines.push({
          text: (a.switched_from ? '🔀 ' : '') + a.model + ' · ' + fmtMs(a.latency_ms) + (a.switched_from ? ' (' + a.switched_from + ' ki jagah)' : ''),
          ok: true,
        })
      })
      ;(result.failed || []).forEach((f) => {
        lines.push({ text: '❌ ' + f.model + ' — ' + (f.error || 'fail'), ok: false })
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
                <span>{a.text ? '✅' : '❌'} {a.used_model || a.model}</span>
                <small className="muted">{fmtMs(a.latency_ms)}</small>
              </div>
              {a.switched_from && (
                <p className="ma-note">🔀 {a.switched_from} fail hua → {a.used_model} se jawab mila</p>
              )}
              {a.text
                ? <pre className="ma-step-text">{a.text}</pre>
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

    if (msg.mode === 'chat') {
      return (
        <div>
          <div className="ma-final-text" dangerouslySetInnerHTML={{ __html: mdToHtml(result.final) }} />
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
              <span className="ma-slot-no">Agent {i + 1}</span>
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
            <p className="muted">Neeche task likho, mode chuno, bhej do.</p>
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
                : 'Type a message...'
          }
          value={task}
          onChange={(e) => setTask(e.target.value)}
          onKeyDown={onInputKeyDown}
          rows={1}
        />
        <button
          type="button"
          className="ma-send"
          onClick={startRun}
          disabled={running || !keySaved || !task.trim()}
          aria-label="Bhejo"
        >
          ➤
        </button>
      </div>
      {!keySaved && <p className="muted ma-keyhint">Bhejne ke liye pehle Settings me key save karo.</p>}
      {runError && <p className="ma-error">{runError}</p>}
    </div>
  )
}
