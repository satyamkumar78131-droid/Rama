import { useEffect, useRef, useState } from 'react'

/* RAMA — Multi-Agent mode.
   4 AI models milkar ek hi task karte hain (code / chat / video).
   Models FreeLLMAPI hub se aate hain — user ki unified key se.
   Key SIRF is phone ke localStorage me rehti hai ('rama_freellm_key'),
   server pe kabhi save nahi hoti. Key na ho to seedha "key daalo" dikhta hai. */

const KEY_STORE = 'rama_freellm_key'
const DEFAULT_MODELS = [
  'gpt-oss-120b',
  'qwen/qwen3.8-27b',
  'deepseek-v4.1-flash',
  'glm-5.3-flash',
]

const MODES = [
  { id: 'code', icon: '💻', label: 'Code', hint: 'Planner → Coder → Reviewer → Tester' },
  { id: 'chat', icon: '💬', label: 'Chat', hint: '4 models jawab denge, phir ek final jawab' },
  { id: 'video', icon: '🎬', label: 'Video', hint: 'Prompt Writer → CogVideoX Flash → Caption' },
]

function loadKey() {
  try { return localStorage.getItem(KEY_STORE) || '' } catch (e) { return '' }
}

function fmtElapsed(s) {
  const m = Math.floor(s / 60)
  const ss = s % 60
  return m + ':' + (ss < 10 ? '0' : '') + ss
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
  const [modelsLoading, setModelsLoading] = useState(false)
  const [slots, setSlots] = useState([...DEFAULT_MODELS])
  const [mode, setMode] = useState('code')
  const [task, setTask] = useState('')
  const [aspect, setAspect] = useState('16:9')
  const [duration, setDuration] = useState('auto')
  const [jobId, setJobId] = useState(null)
  const [job, setJob] = useState(null)
  const [running, setRunning] = useState(false)
  const [elapsed, setElapsed] = useState(0)
  const [runError, setRunError] = useState('')
  const [copied, setCopied] = useState(false)
  const pollRef = useRef(null)
  const timerRef = useRef(null)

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
        return
      }
      if (!res.ok) {
        setKeyError(data.detail || 'Model list nahi mili.')
        setModels([])
        return
      }
      const list = Array.isArray(data.models) ? data.models : []
      setModels(list)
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

  async function pollJob(id) {
    try {
      const res = await fetch(`${api}/multi-agent/job/${id}`)
      if (!res.ok) return
      const data = await res.json()
      setJob(data)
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
    setRunError('')
    setJob(null)
    setJobId(null)
    setElapsed(0)
    setRunning(true)
    try {
      const res = await fetch(`${api}/multi-agent/run`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          mode,
          task: task.trim(),
          models: slots,
          key,
          aspect_ratio: aspect,
          duration,
        }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setRunning(false)
        setRunError(data.detail || 'Run shuru nahi ho paya.')
        return
      }
      const id = data.job_id
      setJobId(id)
      pollRef.current = setInterval(() => pollJob(id), 2500)
      timerRef.current = setInterval(() => setElapsed((s) => s + 1), 1000)
      pollJob(id)
    } catch (e) {
      setRunning(false)
      setRunError('Backend se connect nahi ho pa raha — dobara try karo.')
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

  const result = job && job.status === 'done' ? job.result : null
  const steps = job ? job.steps || [] : []

  return (
    <div className="tab-view">
      <h2 className="tab-title">🤖 Multi-Agent</h2>
      <p className="muted">4 AI models milkar ek hi task karte hain — code, chat ya video.</p>

      {/* ---------- FreeLLMAPI key ---------- */}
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

      {/* ---------- Mode ---------- */}
      <div className="ma-modes">
        {MODES.map((m) => (
          <button
            key={m.id}
            type="button"
            className={`ma-mode-btn ${mode === m.id ? 'active' : ''}`}
            onClick={() => setMode(m.id)}
          >
            <span className="ma-mode-icon">{m.icon}</span>
            <span>{m.label}</span>
            <small>{m.hint}</small>
          </button>
        ))}
      </div>

      {/* ---------- 4 model slots ---------- */}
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
      {models.length === 0 && keySaved && !modelsLoading && (
        <p className="muted">Model list nahi mili — default 4 models se kaam chalega.</p>
      )}

      {/* ---------- Task ---------- */}
      <textarea
        className="ma-input ma-task"
        placeholder={
          mode === 'code'
            ? 'Code task likho — jaise "Python me ek number guessing game banao"'
            : mode === 'video'
              ? 'Video idea likho — jaise "a 3d car driving on a beach at sunset"'
              : 'Sawal likho — jaise "Photosynthesis kya hai, simple bhasha me samjhao"'
        }
        value={task}
        onChange={(e) => setTask(e.target.value)}
        rows={3}
      />

      {mode === 'video' && (
        <div className="ma-video-opts">
          <div className="setting-row">
            <span className="setting-label">Aspect ratio</span>
            <span>
              <button type="button" className={`chip ${aspect === '16:9' ? 'ma-chip-on' : ''}`} onClick={() => setAspect('16:9')}>16:9</button>
              {' '}
              <button type="button" className={`chip ${aspect === '9:16' ? 'ma-chip-on' : ''}`} onClick={() => setAspect('9:16')}>9:16</button>
            </span>
          </div>
          <div className="setting-row">
            <span className="setting-label">Duration</span>
            <select className="ma-select" value={duration} onChange={(e) => setDuration(e.target.value)}>
              <option value="auto">Auto</option>
              <option value="5">5 seconds</option>
              <option value="10">10 seconds</option>
            </select>
          </div>
        </div>
      )}

      <button
        type="button"
        className="wide-btn"
        onClick={startRun}
        disabled={running || !keySaved}
      >
        {running ? `⏳ Chal raha hai... ${fmtElapsed(elapsed)}` : '🚀 Multi-Agent Run karo'}
      </button>
      {!keySaved && <p className="muted">Run karne ke liye pehle key save karo.</p>}
      {runError && <p className="ma-error">{runError}</p>}
      {running && (
        <p className="muted">
          {mode === 'video'
            ? 'Video banne me kuch minute lag sakte hain — app band mat karo, timer chal raha hai.'
            : 'Agents kaam kar rahe hain — har step neeche live dikhega.'}
        </p>
      )}

      {/* ---------- Live steps ---------- */}
      {steps.length > 0 && (
        <div className="ma-steps">
          {steps.map((st, i) => (
            <div key={i} className={`ma-step ${st.status}`}>
              <div className="ma-step-head">
                <span>{statusIcon(st.status)} {st.agent}</span>
                {st.model && <small className="muted">{st.model}</small>}
              </div>
              {st.note && <p className="ma-note">{st.note}</p>}
              {st.text && (
                <details className="ma-details">
                  <summary>Result dekho</summary>
                  <pre className="ma-step-text">{st.text}</pre>
                </details>
              )}
            </div>
          ))}
        </div>
      )}

      {job && job.status === 'error' && (
        <p className="ma-error">❌ {job.error || 'Kuch galat hua.'}</p>
      )}

      {/* ---------- Chat result ---------- */}
      {result && mode === 'chat' && (
        <div className="ma-final">
          <h3>✅ Final Jawab</h3>
          <p className="ma-final-text">{result.final}</p>
          <p className="muted">{result.contributions}</p>
          {(result.answers || []).map((a, i) => (
            <details key={i} className="ma-details">
              <summary>{a.model} ka jawab {a.error ? '(fail)' : ''}</summary>
              <pre className="ma-step-text">{a.text || a.error || ''}</pre>
            </details>
          ))}
        </div>
      )}

      {/* ---------- Code result ---------- */}
      {result && mode === 'code' && (
        <div className="ma-final">
          <h3>✅ Final Code</h3>
          <pre className="ma-code">{result.code}</pre>
          <button type="button" className="wide-btn" onClick={() => copyCode(result.code)}>
            {copied ? '✅ Copy ho gaya' : '📋 Code copy karo'}
          </button>
          <h3>🧪 Tester Verdict</h3>
          <pre className="ma-step-text">{result.verdict}</pre>
          <details className="ma-details">
            <summary>Plan dekho</summary>
            <pre className="ma-step-text">{result.plan}</pre>
          </details>
        </div>
      )}

      {/* ---------- Video result ---------- */}
      {result && mode === 'video' && (
        <div className="ma-final">
          <h3>✅ Video taiyar hai</h3>
          <video className="ma-video" controls playsInline src={`${api}${result.video_url}`} />
          <a className="wide-btn ma-download" href={`${api}${result.video_url}`} download>
            ⬇️ Video download karo
          </a>
          <p className="muted">Prompt: {result.prompt_used}</p>
          <pre className="ma-step-text">{result.caption}</pre>
        </div>
      )}
    </div>
  )
}
