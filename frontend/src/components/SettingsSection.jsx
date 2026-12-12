import { useEffect, useState } from 'react'
import { getFreellmKey, setFreellmKey } from '../api.js'
import {
  listVoices,
  getSelectedVoiceURI,
  setSelectedVoiceURI,
  speakText,
  ttsSupported,
} from '../voice.js'

/* ⚙️ Settings — FreeLLMAPI key, jawab-ready notification, awaaz chunna,
   privacy. Key wahi purani jagah ('rama_freellm_key') me rehti hai —
   sirf is phone ke browser me, server par save nahi hoti. */
export default function SettingsSection({ serverState, onWakeServer, onKeyChanged }) {
  const [keySaved, setKeySaved] = useState(() => !!getFreellmKey())
  const [keyInput, setKeyInput] = useState('')
  const [keyMsg, setKeyMsg] = useState('')
  const [notifyOn, setNotifyOn] = useState(() => {
    try { return localStorage.getItem('rama_notify') === '1' } catch (e) { return false }
  })
  const [notifyPerm, setNotifyPerm] = useState(() => {
    try { return 'Notification' in window ? Notification.permission : 'unsupported' } catch (e) { return 'unsupported' }
  })
  const [voices, setVoices] = useState(() => listVoices())
  const [voiceURI, setVoiceURI] = useState(() => getSelectedVoiceURI())

  useEffect(() => {
    const refresh = () => setVoices(listVoices())
    refresh()
    try { window.speechSynthesis?.addEventListener('voiceschanged', refresh) } catch (e) {}
    const t = setTimeout(refresh, 800)
    return () => {
      clearTimeout(t)
      try { window.speechSynthesis?.removeEventListener('voiceschanged', refresh) } catch (e) {}
    }
  }, [])

  function saveKey() {
    const k = keyInput.trim()
    if (!k) { setKeyMsg('Pehle key likho, phir Save karo.'); return }
    setFreellmKey(k)
    setKeySaved(true)
    setKeyInput('')
    setKeyMsg('✅ Key save ho gayi — sirf is phone me. Models list dobara load hogi.')
    if (onKeyChanged) onKeyChanged()
  }

  function removeKey() {
    setFreellmKey('')
    setKeySaved(false)
    setKeyMsg('Key hata di. Multi-agent aur FreeLLMAPI models ke liye key phir daalni hogi.')
    if (onKeyChanged) onKeyChanged()
  }

  async function toggleNotify() {
    if (notifyOn) {
      setNotifyOn(false)
      try { localStorage.setItem('rama_notify', '0') } catch (e) {}
      return
    }
    if (!('Notification' in window)) { setNotifyPerm('unsupported'); return }
    let perm = Notification.permission
    if (perm === 'default') {
      try { perm = await Notification.requestPermission() } catch (e) { /* ignore */ }
    }
    setNotifyPerm(perm)
    if (perm === 'granted') {
      setNotifyOn(true)
      try { localStorage.setItem('rama_notify', '1') } catch (e) {}
    }
  }

  function pickVoice(uri) {
    setVoiceURI(uri)
    setSelectedVoiceURI(uri)
  }

  const serverLabel = serverState === 'online'
    ? '🟢 Server online hai'
    : serverState === 'waking'
      ? '🟠 Server jag raha hai…'
      : serverState === 'offline'
        ? '🔴 Server se connect nahi ho raha'
        : '⚪ Server check ho raha hai…'

  return (
    <div className="settings-section">
      {/* ---------- FreeLLMAPI key ---------- */}
      <div className="setting-card">
        <div className="setting-label">
          🔑 FreeLLMAPI Key{' '}
          <small>— {keySaved ? 'save hai ✅' : 'abhi save nahi hai'}</small>
        </div>
        <p className="muted setting-note">
          Key sirf is phone ke browser me rehti hai — server par save nahi hoti,
          kisi ke saath share nahi hoti. Agar model error / 401 aaye to purani
          key expire ho gayi hogi — FreeLLMAPI dashboard se nayi key bana ke
          yahan daal do. Agar server par FREELLMAPI_UNIFIED_KEY set hai to
          yahan key daalna optional hai (yahan wali key pehle chalegi).
        </p>
        <div className="ma-keyrow">
          <input
            type="password"
            className="ma-input"
            placeholder={keySaved ? 'Nayi key daal ke badlo' : 'Unified key yahan daalo'}
            value={keyInput}
            onChange={(e) => setKeyInput(e.target.value)}
            autoComplete="off"
            aria-label="FreeLLMAPI key"
          />
          <button type="button" className="wide-btn ma-savebtn" onClick={saveKey}>
            {keySaved ? 'Badlo' : 'Save'}
          </button>
        </div>
        {keySaved && (
          <button type="button" className="chip setting-remove" onClick={removeKey}>
            Key hatao
          </button>
        )}
        {keyMsg && <p className="muted setting-note">{keyMsg}</p>}
      </div>

      {/* ---------- Jawab-ready notification ---------- */}
      <div className="setting-row">
        <span className="setting-label">
          🔔 Jawab-ready notification{' '}
          <small>— tab chhupa ho to jawab aane par bata de</small>
        </span>
        <button
          type="button"
          className={`switch ${notifyOn && notifyPerm === 'granted' ? 'on' : ''}`}
          onClick={toggleNotify}
          disabled={notifyPerm === 'unsupported' || notifyPerm === 'denied'}
          role="switch"
          aria-checked={notifyOn && notifyPerm === 'granted'}
          aria-label="Jawab-ready notification"
        >
          <span className="knob" />
        </button>
      </div>
      {notifyPerm === 'unsupported' && (
        <p className="muted setting-note">Is browser me notification nahi hai.</p>
      )}
      {notifyPerm === 'denied' && (
        <p className="muted setting-note">
          Notification band hai — browser ki site settings me jaake allow karo, phir yahan ON karo.
        </p>
      )}
      <p className="muted setting-note">
        Note: notification tab khula (par chhupa) hone par aati hai. Browser
        poora band ho to nahi aayegi — uske liye push server chahiye, jo free
        me abhi nahi hai.
      </p>

      {/* ---------- Awaaz chunna ---------- */}
      <div className="setting-card">
        <div className="setting-label">🗣️ Jawab ki awaaz <small>— browser ki awaaz chunno</small></div>
        <p className="muted setting-note">
          Ye phone/browser ki awaaz hai. Satya ki cloned voice web app me abhi
          nahi hai — jab aayegi to yahin dikhegi.
        </p>
        {ttsSupported() && voices.length > 0 ? (
          <div className="ma-keyrow">
            <select
              className="ma-select voice-select"
              value={voiceURI}
              onChange={(e) => pickVoice(e.target.value)}
              aria-label="Awaaz chunno"
            >
              <option value="">Auto (Hindi pehle)</option>
              {voices.map((v) => (
                <option key={v.voiceURI} value={v.voiceURI}>
                  {v.name} ({v.lang})
                </option>
              ))}
            </select>
            <button
              type="button"
              className="chip"
              onClick={() => speakText('Namaste Satya, main RAMA hoon. Ye meri awaaz hai.')}
            >
              🔊 Suno
            </button>
          </div>
        ) : (
          <p className="muted setting-note">Is browser me bolne wali awaaz nahi mili.</p>
        )}
      </div>

      {/* ---------- Server + privacy ---------- */}
      <div className="setting-row">
        <span className="setting-label">{serverLabel}</span>
        <button type="button" className="chip" onClick={onWakeServer}>
          Server jagao
        </button>
      </div>
      <div className="setting-card">
        <div className="setting-label">🔒 Privacy</div>
        <p className="muted setting-note">
          Tumhari baatein kisi aur ke saath share nahi hoti. Chat aur yaad
          (memory) RAMA ke apne database me save hoti hai taaki RAMA tumhe
          yaad rakh sake. FreeLLMAPI key sirf is phone me rehti hai.
        </p>
      </div>
    </div>
  )
}
