import { useEffect, useRef, useState } from 'react'

/* ✨ RAMA galactic startup — hazaaron chhoti glowing "mind drops"
   galaxy me ghoomti hain, phir milke chamakta hua "RAMA" banati hain,
   sparkle sound ke saath. Tap = skip. Kul ~2.8s, chat block nahi hoti.
   Phone-friendly: particle count screen ke hisaab se, sprite glow
   (shadowBlur nahi), DPR max 2. prefers-reduced-motion ka respect.
   Koi face nahi — sirf naam, taare aur nebula. */

const PALETTE = ['#7dd3fc', '#a78bfa', '#f472b6', '#fbbf24', '#ffffff', '#34d399']
const SWIRL_END = 550
const CONVERGE_END = 1750
const LEAVE_AT = 2400
const DONE_AT = 2780

function makeSprite(color) {
  const c = document.createElement('canvas')
  c.width = 32
  c.height = 32
  const g = c.getContext('2d')
  const grad = g.createRadialGradient(16, 16, 0, 16, 16, 16)
  grad.addColorStop(0, '#ffffff')
  grad.addColorStop(0.25, color)
  grad.addColorStop(1, 'rgba(0,0,0,0)')
  g.fillStyle = grad
  g.fillRect(0, 0, 32, 32)
  return c
}

function easeInOut(p) {
  return p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2
}

export default function Splash({ onDone }) {
  const canvasRef = useRef(null)
  const doneRef = useRef(false)
  const audioRef = useRef(null)
  const [leaving, setLeaving] = useState(false)
  const [reduced] = useState(() => {
    try { return window.matchMedia('(prefers-reduced-motion: reduce)').matches } catch (e) { return false }
  })

  function finish() {
    if (doneRef.current) return
    doneRef.current = true
    setLeaving(true)
    setTimeout(() => { if (onDone) onDone() }, 280)
  }

  /* Sparkle sound — WebAudio se, koi file nahi. Browser autoplay rok
     sakta hai; rok de to chup-chaap aage badho, kabhi block mat karo. */
  function playSparkle() {
    try {
      const AC = window.AudioContext || window.webkitAudioContext
      if (!AC) return
      if (!audioRef.current) audioRef.current = new AC()
      const ctx = audioRef.current
      const play = () => {
        if (ctx.state !== 'running') return
        const now = ctx.currentTime
        // Naram pad chord
        ;[523.25, 783.99, 1046.5].forEach((f) => {
          const o = ctx.createOscillator()
          const g = ctx.createGain()
          o.type = 'sine'
          o.frequency.value = f
          g.gain.setValueAtTime(0.0001, now)
          g.gain.exponentialRampToValueAtTime(0.028, now + 0.08)
          g.gain.exponentialRampToValueAtTime(0.0001, now + 1.1)
          o.connect(g); g.connect(ctx.destination)
          o.start(now); o.stop(now + 1.15)
        })
        // Upar jaati sparkle arpeggio
        ;[1567.98, 2093.0, 2637.02, 3135.96, 4186.01].forEach((f, i) => {
          const t = now + i * 0.07
          const o = ctx.createOscillator()
          const g = ctx.createGain()
          o.type = 'sine'
          o.frequency.value = f
          g.gain.setValueAtTime(0.0001, t)
          g.gain.exponentialRampToValueAtTime(0.055, t + 0.015)
          g.gain.exponentialRampToValueAtTime(0.0001, t + 0.5)
          o.connect(g); g.connect(ctx.destination)
          o.start(t); o.stop(t + 0.55)
        })
      }
      if (ctx.state === 'suspended') ctx.resume().then(play).catch(() => {})
      else play()
    } catch (e) { /* sound na baje to koi baat nahi */ }
  }

  function handleTap() {
    playSparkle()
    finish()
  }

  useEffect(() => {
    if (reduced) {
      const t = setTimeout(finish, 1000)
      return () => clearTimeout(t)
    }
    const canvas = canvasRef.current
    if (!canvas) { finish(); return }
    const ctx = canvas.getContext('2d')
    let raf = 0
    let W = 0
    let H = 0
    let particles = []
    let stars = []
    let sparkles = []
    let fontSpec = ''
    let textX = 0
    let textY = 0
    let bgGrad = null
    const sprites = PALETTE.map(makeSprite)
    const start = performance.now()

    function setup() {
      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      W = window.innerWidth
      H = window.innerHeight
      canvas.width = Math.floor(W * dpr)
      canvas.height = Math.floor(H * dpr)
      canvas.style.width = W + 'px'
      canvas.style.height = H + 'px'
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)

      bgGrad = ctx.createRadialGradient(W / 2, H * 0.42, 40, W / 2, H / 2, Math.max(W, H) * 0.85)
      bgGrad.addColorStop(0, '#1b1145')
      bgGrad.addColorStop(0.45, '#0b0620')
      bgGrad.addColorStop(1, '#030208')

      // "RAMA" ke aksharon ke points sample karo (offscreen canvas)
      const off = document.createElement('canvas')
      const octx = off.getContext('2d')
      let fontSize = Math.min(W * 0.26, 170)
      const fontFor = (s) => `900 ${s}px system-ui, -apple-system, 'Segoe UI', sans-serif`
      octx.font = fontFor(fontSize)
      const tw = octx.measureText('RAMA').width
      if (tw > W * 0.86) fontSize = Math.floor(fontSize * ((W * 0.86) / tw))
      fontSpec = fontFor(fontSize)
      off.width = Math.ceil(W)
      off.height = Math.ceil(fontSize * 1.5)
      octx.font = fontSpec
      octx.textAlign = 'center'
      octx.textBaseline = 'middle'
      octx.fillStyle = '#fff'
      octx.fillText('RAMA', W / 2, off.height / 2)
      textX = W / 2
      textY = H * 0.44
      const img = octx.getImageData(0, 0, off.width, off.height).data
      let points = []
      const step = W < 480 ? 3 : 4
      for (let y = 0; y < off.height; y += step) {
        for (let x = 0; x < off.width; x += step) {
          if (img[(y * off.width + x) * 4 + 3] > 140) {
            points.push({ x, y: y - off.height / 2 + textY })
          }
        }
      }
      // Phone pe smooth rahe — zyada points ho to patla karo
      const maxP = W < 480 ? 620 : 900
      if (points.length > maxP) {
        const keep = []
        const stride = points.length / maxP
        for (let i = 0; i < maxP; i++) keep.push(points[Math.floor(i * stride)])
        points = keep
      }
      // Shuffle taaki drops har jagah se aayein
      for (let i = points.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1))
        const tmp = points[i]; points[i] = points[j]; points[j] = tmp
      }
      particles = points.map((p, i) => {
        const angle = Math.random() * Math.PI * 2
        const radius = 40 + Math.pow(Math.random(), 0.7) * Math.min(W, H) * 0.62
        return {
          tx: p.x,
          ty: p.y,
          angle,
          radius,
          spin: (0.5 + Math.random() * 0.9) * (Math.random() < 0.85 ? 1 : -1),
          delay: (i % 60) / 60 * 260,
          size: 1.1 + Math.random() * 1.9,
          sprite: sprites[Math.floor(Math.random() * sprites.length)],
          tw: Math.random() * Math.PI * 2,
        }
      })
      stars = Array.from({ length: 130 }, () => ({
        x: Math.random() * W,
        y: Math.random() * H,
        r: 0.5 + Math.random() * 1.3,
        tw: Math.random() * Math.PI * 2,
        sp: 0.6 + Math.random() * 1.6,
      }))
    }

    function swirlPos(p, t) {
      const a = p.angle + (t / 1000) * p.spin
      const wave = Math.sin(t / 420 + p.radius / 46) * 12
      return {
        x: W / 2 + Math.cos(a) * (p.radius + wave),
        y: H * 0.44 + Math.sin(a) * (p.radius + wave) * 0.52,
      }
    }

    function spawnBurst() {
      sparkles = Array.from({ length: 80 }, () => {
        const p = particles[Math.floor(Math.random() * particles.length)] || { tx: W / 2, ty: textY }
        const a = Math.random() * Math.PI * 2
        const v = 18 + Math.random() * 90
        return {
          x: p.tx, y: p.ty,
          vx: Math.cos(a) * v, vy: Math.sin(a) * v - 26,
          life: 0, max: 620 + Math.random() * 620,
          size: 1 + Math.random() * 2.2,
          sprite: sprites[Math.floor(Math.random() * sprites.length)],
        }
      })
    }

    let burstDone = false
    let lastT = 0
    function frame(now) {
      const t = now - start
      const dt = Math.min(now - (lastT || now), 50)
      lastT = now

      ctx.fillStyle = bgGrad
      ctx.fillRect(0, 0, W, H)

      // Nebula blobs — dheere behti galactic wave
      ctx.globalCompositeOperation = 'lighter'
      const blobs = [
        { x: W * (0.24 + 0.05 * Math.sin(t / 1500)), y: H * 0.3, r: W * 0.55, c: 'rgba(124,58,237,0.16)' },
        { x: W * (0.8 + 0.05 * Math.cos(t / 1700)), y: H * 0.58, r: W * 0.5, c: 'rgba(14,116,233,0.14)' },
        { x: W * 0.52, y: H * (0.44 + 0.03 * Math.sin(t / 1100)), r: W * 0.42, c: 'rgba(219,39,119,0.10)' },
      ]
      for (const b of blobs) {
        const g = ctx.createRadialGradient(b.x, b.y, 0, b.x, b.y, b.r)
        g.addColorStop(0, b.c)
        g.addColorStop(1, 'rgba(0,0,0,0)')
        ctx.fillStyle = g
        ctx.fillRect(b.x - b.r, b.y - b.r, b.r * 2, b.r * 2)
      }

      // Taare
      for (const s of stars) {
        const a = 0.35 + 0.65 * Math.abs(Math.sin(s.tw + t / 900 * s.sp))
        ctx.globalAlpha = a * 0.85
        ctx.fillStyle = '#e0e7ff'
        ctx.beginPath()
        ctx.arc(s.x, s.y, s.r, 0, Math.PI * 2)
        ctx.fill()
      }
      ctx.globalAlpha = 1

      // Reveal pe soft glow wala RAMA (particles ke neeche)
      if (t > CONVERGE_END - 260) {
        const p = Math.min(1, (t - (CONVERGE_END - 260)) / 420)
        ctx.save()
        ctx.globalAlpha = 0.34 * p
        ctx.font = fontSpec
        ctx.textAlign = 'center'
        ctx.textBaseline = 'middle'
        ctx.shadowColor = 'rgba(167,139,250,0.95)'
        ctx.shadowBlur = 34
        ctx.fillStyle = '#c4b5fd'
        ctx.fillText('RAMA', textX, textY)
        ctx.restore()
      }

      // Mind drops
      for (const p of particles) {
        let x
        let y
        let alpha = 1
        if (t < SWIRL_END + p.delay) {
          const s = swirlPos(p, t)
          x = s.x; y = s.y
          alpha = Math.min(1, t / 320)
        } else if (t < CONVERGE_END) {
          const from = swirlPos(p, SWIRL_END + p.delay)
          const raw = Math.min(1, (t - SWIRL_END - p.delay) / (CONVERGE_END - SWIRL_END - 260))
          const e = easeInOut(Math.max(0, raw))
          const bulge = Math.sin(Math.PI * e) * 26
          x = from.x + (p.tx - from.x) * e
          y = from.y + (p.ty - from.y) * e - bulge * 0.4
        } else {
          x = p.tx + Math.sin(t / 640 + p.tw) * 0.7
          y = p.ty + Math.cos(t / 720 + p.tw) * 0.7
        }
        const pulse = t >= CONVERGE_END ? 1 + 0.35 * Math.sin(t / 300 + p.tw) : 1
        const d = p.size * 6.4 * pulse
        ctx.globalAlpha = alpha
        ctx.drawImage(p.sprite, x - d / 2, y - d / 2, d, d)
      }
      ctx.globalAlpha = 1

      // Reveal: burst + shine sweep
      if (t >= CONVERGE_END && !burstDone) {
        burstDone = true
        spawnBurst()
        playSparkle()
      }
      if (sparkles.length) {
        sparkles = sparkles.filter((s) => s.life < s.max)
        for (const s of sparkles) {
          s.life += dt
          s.x += (s.vx * dt) / 1000
          s.y += (s.vy * dt) / 1000
          s.vy += (36 * dt) / 1000
          const a = Math.max(0, 1 - s.life / s.max)
          const d = s.size * 7
          ctx.globalAlpha = a
          ctx.drawImage(s.sprite, s.x - d / 2, s.y - d / 2, d, d)
        }
        ctx.globalAlpha = 1
      }
      if (t > CONVERGE_END && t < LEAVE_AT + 200) {
        const sweep = ((t - CONVERGE_END) / 780) % 1.6
        const gx = W * (-0.25 + sweep)
        const grad = ctx.createLinearGradient(gx - W * 0.16, 0, gx + W * 0.16, 0)
        grad.addColorStop(0, 'rgba(255,255,255,0)')
        grad.addColorStop(0.5, 'rgba(255,255,255,0.75)')
        grad.addColorStop(1, 'rgba(255,255,255,0)')
        ctx.save()
        ctx.font = fontSpec
        ctx.textAlign = 'center'
        ctx.textBaseline = 'middle'
        ctx.fillStyle = grad
        ctx.fillText('RAMA', textX, textY)
        ctx.restore()
      }

      ctx.globalCompositeOperation = 'source-over'
      if (t < DONE_AT && !doneRef.current) raf = requestAnimationFrame(frame)
    }

    setup()
    raf = requestAnimationFrame(frame)
    const onResize = () => setup()
    window.addEventListener('resize', onResize)
    const leaveTimer = setTimeout(() => setLeaving(true), LEAVE_AT)
    const doneTimer = setTimeout(() => {
      if (!doneRef.current) {
        doneRef.current = true
        if (onDone) onDone()
      }
    }, DONE_AT)
    return () => {
      cancelAnimationFrame(raf)
      window.removeEventListener('resize', onResize)
      clearTimeout(leaveTimer)
      clearTimeout(doneTimer)
      if (audioRef.current) {
        const ac = audioRef.current
        setTimeout(() => { try { ac.close() } catch (e) {} }, 1400)
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reduced])

  return (
    <div
      className={`splash-galaxy ${leaving ? 'leaving' : ''}`}
      onClick={handleTap}
      role="button"
      tabIndex={0}
      aria-label="RAMA shuru ho raha hai — tap karke skip karo"
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') handleTap() }}
    >
      {!reduced && <canvas ref={canvasRef} className="splash-canvas" aria-hidden="true" />}
      {reduced && <div className="splash-static-word">RAMA</div>}
      <div className="splash-galaxy-sub">Satya ka AI assistant</div>
      <div className="splash-skip">Tap karke skip karo</div>
    </div>
  )
}
