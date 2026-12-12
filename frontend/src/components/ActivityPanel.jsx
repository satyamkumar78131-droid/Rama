import { useEffect, useState } from 'react'

/* 🛰️ Live AI activity — RAMA kya kar raha hai, cloud animation ke saath.
   Backend /chat/stream ke activity events se chalta hai. Jab tak koi
   event nahi aaya, sirf imaandaar local stage dikhta hai
   (connect / server jag raha hai / soch raha hai) — search ka jhootha
   dikhawa nahi. Koi face nahi, sirf cloud + stages. */

export const STAGES = [
  { id: 'thinking', icon: '🧠', label: 'Thinking' },
  { id: 'searching', icon: '🔍', label: 'Searching web' },
  { id: 'sources', icon: '📚', label: 'Finding sources' },
  { id: 'analysing', icon: '🔬', label: 'Analysing' },
  { id: 'generating', icon: '✍️', label: 'Generating' },
  { id: 'processing', icon: '⚙️', label: 'Processing' },
]

/* Backend ka stage/label jo bhi ho, use 6 jaane-pehchane stages me map karo. */
export function stageIndexFor(stage, label) {
  const s = `${stage || ''} ${label || ''}`.toLowerCase()
  if (/search|web|browse|google|lookup|khoj/.test(s)) return 1
  if (/source|reference|citation|link/.test(s)) return 2
  if (/analys|analyz|read|extract|samajh|check/.test(s)) return 3
  if (/generat|writ|answer|compos|likh|reply/.test(s)) return 4
  if (/process|final|format|save|memory|done|complete/.test(s)) return 5
  return 0 // thinking / connecting / waking / routing / model…
}

export default function ActivityPanel({ activity, serverState }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const iv = setInterval(() => setNow(Date.now()), 100)
    return () => clearInterval(iv)
  }, [])
  if (!activity) return null

  const events = activity.events || []
  const elapsedMs = Math.max(0, now - (activity.startedAt || now))
  const elapsed = Math.round(elapsedMs / 1000)
  const elapsedLabel = elapsedMs < 1000
    ? `${elapsedMs}ms`
    : `${(elapsedMs / 1000).toFixed(1)}s`
  const firstMs = activity.firstDeltaAt && activity.startedAt
    ? Math.max(0, activity.firstDeltaAt - activity.startedAt)
    : null
  const last = events.length ? events[events.length - 1] : null
  /* Sirf wahi stage "done" dikhega jo backend ne asal me bheja hai —
     search na hua ho to search chip done nahi dikhega. */
  const seen = new Set(events.map((ev) => stageIndexFor(ev.stage, ev.label)))
  const currentIdx = last ? stageIndexFor(last.stage, last.label) : 0

  /* Koi backend event nahi aaya — imaandaar local stage, samay ke hisaab se */
  let headline
  let subline = ''
  if (activity.localLabel) {
    headline = activity.localLabel
  } else if (last) {
    headline = last.label || STAGES[currentIdx].label + '…'
    subline = last.detail || ''
  } else if (serverState === 'waking' || elapsed >= 6) {
    headline = 'Server jag raha hai…'
    subline = 'Free server so jata hai, jaghne me thoda time lagta hai. Jawab aate hi dikhega.'
    if (elapsed >= 25) subline = 'Abhi bhi koshish jaari hai — net slow ho sakta hai. Ruko, jawab aa raha hai.'
  } else if (elapsed >= 2) {
    headline = 'RAMA soch raha hai…'
  } else {
    headline = 'Server se connect ho raha hai…'
  }

  return (
    <div className="msg-row left">
      <div className="activity-panel" role="status" aria-live="polite">
        <div className="activity-cloud" aria-hidden="true">
          <span className="cloud-blob b1" />
          <span className="cloud-blob b2" />
          <span className="cloud-blob b3" />
          <span className="cloud-orbit"><span className="cloud-dot" /></span>
          <span className="cloud-core">✦</span>
        </div>
        <div className="activity-main">
          <div className="activity-headline">
            {headline}
            <span className="activity-elapsed">
              {elapsedLabel}
              {firstMs !== null && ` · pehla jawab ${firstMs < 1000 ? `${firstMs}ms` : `${(firstMs / 1000).toFixed(1)}s`} me`}
            </span>
          </div>
          {subline && <div className="activity-detail">{subline}</div>}
          <div className="activity-stages" aria-hidden="true">
            {STAGES.map((st, i) => {
              const state = i === currentIdx && (last || i === 0)
                ? 'active'
                : seen.has(i)
                  ? 'done'
                  : 'pending'
              return (
                <span key={st.id} className={`stage-chip ${state}`} title={st.label}>
                  <span className="stage-icon">{state === 'done' ? '✓' : st.icon}</span>
                  <span className="stage-label">{st.label}</span>
                </span>
              )
            })}
          </div>
          {events.length > 1 && (
            <div className="activity-log">
              {events.slice(-4, -1).map((ev, i) => (
                <div key={i} className="activity-log-line">
                  ✓ {ev.label || ev.stage}{ev.detail ? ` — ${ev.detail}` : ''}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
