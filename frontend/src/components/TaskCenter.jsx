import { useEffect, useMemo, useState } from 'react'

const TERMINAL = new Set(['completed', 'failed'])

function pretty(value) {
  if (typeof value === 'string') return value
  return JSON.stringify(value, null, 2)
}

export default function TaskCenter({ api, prefill = '' }) {
  const [instruction, setInstruction] = useState(prefill)
  const [abilities, setAbilities] = useState([])
  const [selected, setSelected] = useState('list_files')
  const [task, setTask] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    let alive = true
    fetch(`${api}/abilities`)
      .then((r) => r.json())
      .then((data) => {
        if (!alive) return
        const list = Array.isArray(data.abilities) ? data.abilities : []
        setAbilities(list)
        if (list.length && !list.some((a) => a.name === selected)) setSelected(list[0].name)
      })
      .catch(() => { if (alive) setError('Abilities load nahi ho paayi.') })
    return () => { alive = false }
  }, [api])

  useEffect(() => {
    if (prefill) setInstruction(prefill)
  }, [prefill])

  useEffect(() => {
    if (!task || TERMINAL.has(task.status)) return undefined
    let cancelled = false
    const poll = async () => {
      try {
        const response = await fetch(`${api}/tasks/${task.id}`)
        const data = await response.json()
        if (!cancelled && response.ok) setTask(data)
      } catch (_) {
        // Temporary mobile/network failure; the next poll retries.
      }
    }
    const timer = setInterval(poll, 900)
    poll()
    return () => { cancelled = true; clearInterval(timer) }
  }, [api, task?.id, task?.status])

  const stepCount = task?.plan?.steps?.length || 0
  const progress = task?.status === 'completed' ? 100 : task?.status === 'failed' ? 100 : task?.status === 'running' ? (stepCount ? 65 : 35) : 12
  const statusText = useMemo(() => ({
    queued: 'Task queue mein hai…', running: 'Rama kaam kar raha hai…', completed: 'Task complete ho gaya', failed: 'Task fail hua',
  }[task?.status] || 'Ready'), [task?.status])

  async function submit(e) {
    e.preventDefault()
    const text = instruction.trim()
    if (!text || loading) return
    setLoading(true)
    setError('')
    setTask(null)
    try {
      const response = await fetch(`${api}/tasks`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ instruction: text, abilities: selected ? [selected] : undefined }),
      })
      const data = await response.json()
      if (!response.ok) throw new Error(data.detail || 'Task submit nahi hua.')
      setTask(data)
      setInstruction('')
    } catch (err) {
      setError(err.message || 'Task submit nahi hua.')
    } finally { setLoading(false) }
  }

  async function copyResult() {
    if (!task) return
    try { await navigator.clipboard.writeText(pretty(task.result || task.error || task)) } catch (_) {}
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  return (
    <div className="task-center">
      <div className="task-hero">
        <div className="task-orb">✦</div>
        <div><h2>Task Executor</h2><p>Rama ko kaam do, live progress dekho.</p></div>
      </div>
      <form className="task-form" onSubmit={submit}>
        <textarea value={instruction} onChange={(e) => setInstruction(e.target.value)} placeholder="Jaise: project ke saare files list karo…" rows={4} />
        <div className="task-form-row">
          <select value={selected} onChange={(e) => setSelected(e.target.value)} disabled={!abilities.length || loading}>
            {abilities.map((ability) => <option key={ability.name} value={ability.name}>{ability.name}</option>)}
          </select>
          <button type="submit" className="task-run-btn" disabled={!instruction.trim() || loading}>{loading ? 'Starting…' : 'Run task'}</button>
        </div>
      </form>
      {error && <div className="task-error">{error}</div>}
      {task && (
        <section className="task-card">
          <div className="task-card-head"><strong>{statusText}</strong><span className={`task-status ${task.status}`}>{task.status}</span></div>
          <div className="task-progress"><span style={{ width: `${progress}%` }} /></div>
          <div className="task-events">
            <div className={task.status !== 'queued' ? 'done' : ''}>① Request received</div>
            <div className={task.plan ? 'done' : ''}>② Plan bana raha hai</div>
            <div className={task.status === 'completed' ? 'done' : ''}>③ Ability execute ho rahi hai</div>
            <div className={task.status === 'completed' ? 'done' : ''}>④ Result ready</div>
          </div>
          {task.plan && <details open><summary>Plan ({task.plan.steps?.length || 0} step)</summary><pre>{pretty(task.plan)}</pre></details>}
          {task.result && <details open><summary>Result</summary><pre>{pretty(task.result)}</pre></details>}
          {task.error && <div className="task-error">{task.error}</div>}
          <button type="button" className="task-copy-btn" onClick={copyResult}>{copied ? 'Copied' : 'Copy result'}</button>
        </section>
      )}
      {!task && <p className="muted task-hint">Pehle list_files ya web_research try karo.</p>}
    </div>
  )
}
