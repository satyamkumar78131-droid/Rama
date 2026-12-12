import { useEffect, useRef, useState } from 'react'
import { speakText, stopSpeaking } from '../voice.js'
import ActivityPanel from './ActivityPanel.jsx'

/* RAMA ke jawab me **bold** / *italic* / list aate hain — plain text me
   ** dikhta tha. Pehle HTML escape karo (safe), phir markdown ko HTML banao. */
function escapeHtml(s) {
  return String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
}

function mdInline(s) {
  return s
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>')
    .replace(/`([^`\n]+)`/g, '<code>$1</code>')
}

export function mdToHtml(text) {
  const lines = escapeHtml(text || '').split('\n')
  let html = ''
  let inUl = false
  let inOl = false
  const closeLists = () => {
    if (inUl) { html += '</ul>'; inUl = false }
    if (inOl) { html += '</ol>'; inOl = false }
  }
  for (const line of lines) {
    const t = line.trim()
    if (/^#{1,3}\s/.test(t)) {
      closeLists()
      const level = t.match(/^#+/)[0].length
      html += `<h${level}>${mdInline(t.replace(/^#+\s*/, ''))}</h${level}>`
      continue
    }
    if (/^[-*]\s+/.test(t)) {
      if (!inUl) { closeLists(); html += '<ul>'; inUl = true }
      html += `<li>${mdInline(t.replace(/^[-*]\s+/, ''))}</li>`
      continue
    }
    if (/^\d+\.\s+/.test(t)) {
      if (!inOl) { closeLists(); html += '<ol>'; inOl = true }
      html += `<li>${mdInline(t.replace(/^\d+\.\s+/, ''))}</li>`
      continue
    }
    if (t === '') { closeLists(); continue }
    closeLists()
    html += `<p>${mdInline(t)}</p>`
  }
  closeLists()
  return html
}


/* "via <model>" tag — kis model ne jawab diya (model_used, warna brain). */
function prettyModel(m) {
  if (!m) return ''
  const s = String(m)
  return s.includes('/') ? s.split('/').pop() : s
}

function prettyBrain(b) {
  if (b === 'qwen') return 'Qwen'
  if (b === 'gemini') return 'Gemini'
  return b || ''
}


/* 🔊 sunao / 📋 copy / 👍 like — har AI jawab ke neeche.
   Sunana shared chunked speakText se — lamba jawab ek saath bolne pe
   Android Chrome me awaaz hi nahi aati, isliye tukdon me bolta hai. */
function Actions({ text }) {
  const [liked, setLiked] = useState(false)
  const [copied, setCopied] = useState(false)
  const [speaking, setSpeaking] = useState(false)

  function speak() {
    if (speaking) { stopSpeaking(); setSpeaking(false); return }
    setSpeaking(true)
    speakText(text, () => setSpeaking(false))
  }

  async function copy() {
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

  return (
    <div className="actions">
      <button type="button" onClick={speak} title="Sunao" aria-label="Jawab sunao">{speaking ? '🔇' : '🔊'}</button>
      <button type="button" onClick={copy} title="Copy karo" aria-label="Jawab copy karo">{copied ? '✅' : '📋'}</button>
      <button
        type="button"
        onClick={() => setLiked(!liked)}
        title="Achha laga"
        aria-label="Achha laga"
        className={liked ? 'liked' : ''}
      >
        👍
      </button>
    </div>
  )
}

export default function MessageList({ messages, typing, activity, serverState }) {
  const bottomRef = useRef(null)
  const streaming = activity && activity.streaming ? activity.streaming : ''

  /* Naya message, streaming text ya activity aate hi neeche scroll karo —
     warna bheja hua message neeche chhup jata hai */
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages, typing, streaming, activity && activity.events && activity.events.length])

  return (
    <div className="messages">
      {messages.length === 0 && (
        <div className="empty">
          <div className="home-avatar-wrap">
            <img src="/rama-avatar.jpg" alt="Rama" className="home-avatar" />
            <span className="avatar-sparkle s1">✦</span>
            <span className="avatar-sparkle s2">✦</span>
            <span className="avatar-sparkle s3">✦</span>
          </div>
          <div className="home-name">Rama</div>
          <h2>Namaste! Main Rama hoon.</h2>
          <p>Kuch bhi poochho — main madad karunga. 😊</p>
          <p className="muted">Tip: "yaad rakho mera favourite colour neela hai" likh ke dekho!</p>
        </div>
      )}
      {messages.map((m, i) => (
        <div key={i} className={`msg-row ${m.role === 'user' ? 'right' : 'left'}`}>
          <div className={`bubble ${m.role === 'user' ? 'user' : 'ai'}`}>
            {m.role === 'user' ? (
              <div className="bubble-label">You</div>
            ) : (
              <div className="responding">RAMA Responding</div>
            )}
            {m.image && <img src={m.image} alt="Photo" className="bubble-img" />}
            {m.content ? <div className="bubble-text" dangerouslySetInnerHTML={{ __html: mdToHtml(m.content) }} /> : null}
            {m.role === 'assistant' && <Actions text={m.content} />}
            {m.role === 'assistant' && (m.model_used || m.brain) && (
              <div className="via-tag">via {prettyModel(m.model_used) || prettyBrain(m.brain)}</div>
            )}
            {m.sources && m.sources.length > 0 && (
              <div className="sources">
                {m.sources.map((s, j) => (
                  <div key={j} className="source-line">
                    🔍 Source:{' '}
                    {s.url ? (
                      <a href={s.url} target="_blank" rel="noreferrer">{s.source || s.title || s.url}</a>
                    ) : (
                      <span>{s.source || s.title || ''}</span>
                    )}
                  </div>
                ))}
              </div>
            )}
            {m.role === 'assistant' && m.activity && m.activity.length > 0 && (
              <details className="activity-summary">
                <summary>🛰️ RAMA ne jawab kaise banaya</summary>
                {m.activity.map((ev, j) => (
                  <div key={j} className="activity-log-line">
                    ✓ {ev.label || ev.stage}{ev.detail ? ` — ${ev.detail}` : ''}
                  </div>
                ))}
              </details>
            )}
          </div>
        </div>
      ))}
      {streaming && (
        <div className="msg-row left">
          <div className="bubble ai streaming-bubble">
            <div className="responding">RAMA Responding</div>
            <div className="bubble-text" dangerouslySetInnerHTML={{ __html: mdToHtml(streaming) }} />
            <span className="stream-cursor" aria-hidden="true" />
          </div>
        </div>
      )}
      {typing && activity ? (
        <ActivityPanel activity={activity} serverState={serverState} />
      ) : typing ? (
        <div className="msg-row left">
          <div className="bubble ai typing">Rama likh raha hai...</div>
        </div>
      ) : null}
      <div ref={bottomRef} />
    </div>
  )
}
