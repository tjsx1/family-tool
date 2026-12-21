import { useEffect, useRef, useState } from 'react'
import { api } from './lib'

type Pt = [number, number]
const STILL = .05, NEXT_MS = 1500, FAST = 60, AUTO_KEY = 'scan-auto'
const distance = (a: Pt[], b: Pt[]) => Math.max(...a.map(([x, y], i) => Math.hypot(x - b[i][0], y - b[i][1])))
const frame = (v: HTMLVideoElement, long: number, quality: number) => new Promise<Blob | null>((done) => {
  const f = Math.min(1, long / Math.max(v.videoWidth, v.videoHeight)), c = document.createElement('canvas')
  c.width = Math.round(v.videoWidth * f); c.height = Math.round(v.videoHeight * f)
  c.getContext('2d')!.drawImage(v, 0, 0, c.width, c.height); c.toBlob(done, 'image/jpeg', quality)
})
/** Manche Kameras geben im Video nur Full HD her. Dann lieber ein richtiges Foto, aber ohne ewig darauf zu warten. */
async function shoot(v: HTMLVideoElement, track: MediaStreamTrack): Promise<{ blob: Blob | null; still: boolean }> {
  const Capture = (window as unknown as { ImageCapture?: new (t: MediaStreamTrack) => { takePhoto: () => Promise<Blob> } }).ImageCapture
  if (Capture && Math.min(v.videoWidth, v.videoHeight) < 1800) {
    const photo = await Promise.race([new Capture(track).takePhoto().catch(() => null), new Promise<null>((r) => setTimeout(() => r(null), 3000))])
    if (photo && photo.size > 100_000) return { blob: photo, still: true }
  }
  return { blob: await frame(v, 3500, .9), still: false }
}

/** Sucher mit Blattkante. Wird der Rahmen grün, löst er sofort aus, friert das Bild ein und gibt die Seite weiter. */
export function LiveCamera({ count, max, onPage, onDone, onFail }: { count: number; max: number; onPage: (photo: Blob, still: boolean, corners?: Pt[]) => void; onDone: () => void; onFail: (why: string) => void }) {
  const video = useRef<HTMLVideoElement>(null), track = useRef<MediaStreamTrack | null>(null)
  const [ratio, setRatio] = useState(3 / 4), [corners, setCorners] = useState<Pt[] | null>(null), [green, setGreen] = useState(false), [shot, setShot] = useState(false), [offline, setOffline] = useState(false)
  const [auto, setAuto] = useState(localStorage.getItem(AUTO_KEY) !== 'aus'), [torch, setTorch] = useState<boolean | null>(null), [turning, setTurning] = useState(count > 0)
  const live = useRef({ auto, count, max, onPage, onFail, busy: false, corners: null as Pt[] | null })
  Object.assign(live.current, { auto, count, max, onPage, onFail })

  const take = async (found: Pt[] | null) => {
    const l = live.current, v = video.current, t = track.current
    if (!v?.videoWidth || !t || l.busy || l.count >= l.max) return
    l.busy = true
    v.pause(); setShot(true); navigator.vibrate?.(40)   // das Bild steht sofort, auch wenn das Foto noch kommt
    const { blob, still } = await shoot(v, t).catch(() => ({ blob: null, still: false }))
    if (!video.current) return
    if (blob) return l.onPage(blob, still, found ?? undefined)
    l.busy = false; setShot(false); void v.play().catch(() => {})
  }

  useEffect(() => {
    let stop = false, stream: MediaStream | null = null, run = 0
    const end = () => { run++; stream?.getTracks().forEach((t) => t.stop()); stream = null; track.current = null; live.current.corners = null; setCorners(null); setTorch(null) }
    const watch = async (mine: number) => {
      let last: Pt[] | null = null, gone = 0, misses = 0
      const opened = performance.now()
      while (!stop && mine === run) {
        const began = performance.now(), v = video.current, l = live.current
        if (v?.videoWidth && !l.busy) {
          setRatio(v.videoWidth / v.videoHeight)
          try {
            const small = await frame(v, 640, .6), f = new FormData()
            if (small) {
              f.append('photo', small, 'live.jpg')
              const r = await api<{ corners: Pt[]; found: boolean }>('scan/detect', 'POST', f)
              if (stop || mine !== run) return
              misses = 0; setOffline(false)
              // Bei der nächsten Seite kurz Zeit lassen, sonst ist gleich nochmals die alte drauf.
              const early = l.count > 0 && performance.now() - opened < NEXT_MS
              setTurning(early)
              if (!l.busy) {
                const now = r.found ? r.corners : null
                // Zweimal nacheinander dasselbe Blatt genügt. Ein einzelnes verwackeltes Bild dazwischen schadet nicht.
                const sure = !!now && !!last && distance(now, last) < STILL && !early
                if (now) { last = now; gone = 0 } else if (++gone > 1) last = null
                l.corners = now
                if (now || gone > 1) setCorners(now)
                setGreen(sure)
                if (l.auto && sure) await take(now)
              }
            }
          } catch { if (++misses > 3) setOffline(true); await new Promise((r) => setTimeout(r, 600)) }
        }
        await new Promise((r) => setTimeout(r, Math.max(15, FAST - (performance.now() - began))))
      }
    }
    const start = async () => {
      const mine = ++run
      try {
        if (!navigator.mediaDevices?.getUserMedia) throw new Error()
        const s = await navigator.mediaDevices.getUserMedia({ audio: false, video: { facingMode: { ideal: 'environment' }, width: { ideal: 3840 }, height: { ideal: 2160 } } })
        if (stop || mine !== run || !video.current) return s.getTracks().forEach((t) => t.stop())
        stream = s; track.current = s.getVideoTracks()[0]
        video.current.srcObject = s
        await video.current.play().catch(() => {})
        if ((track.current?.getCapabilities?.() as { torch?: boolean } | undefined)?.torch) setTorch(false)
        void watch(mine)
      } catch (e) {
        if (!stop && mine === run) live.current.onFail((e as Error).name === 'NotAllowedError' ? 'Die Kamera ist für das Family Tool nicht erlaubt. Du kannst stattdessen ein normales Foto aufnehmen.' : 'Die Live-Kamera lässt sich nicht öffnen. Du kannst stattdessen ein normales Foto aufnehmen.')
      }
    }
    // Im Hintergrund die Kamera freigeben.
    const seen = () => { if (document.hidden) end(); else if (!stream) void start() }
    void start()
    document.addEventListener('visibilitychange', seen)
    return () => { stop = true; end(); document.removeEventListener('visibilitychange', seen) }
  }, [])

  const light = () => { const on = !torch; void track.current?.applyConstraints({ advanced: [{ torch: on } as MediaTrackConstraintSet] }).then(() => setTorch(on), () => setTorch(null)) }
  const full = count >= max
  const says = full ? `Mehr als ${max} Seiten gehen nicht in ein Dokument` : shot ? '✓ Aufgenommen' : offline ? 'Keine Verbindung, bitte selbst auslösen' : turning ? 'Nächste Seite hinlegen' : !corners ? 'Blatt ganz ins Bild nehmen' : auto ? 'Blatt gefunden …' : 'Blatt erkannt, jetzt auslösen'
  return (
    <div className="live">
      <div className="finderbox"><div className="lens" style={{ aspectRatio: ratio, '--r': ratio } as React.CSSProperties}>
        <video ref={video} muted playsInline autoPlay />
        {corners && !full && <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><polygon className={green || shot ? 'calm' : ''} points={corners.map(([x, y]) => `${x * 100},${y * 100}`).join(' ')} /></svg>}
        {shot && <i className="flash" />}
      </div><p role="status">{says}</p></div>
      <div className="shutter">
        <div><button aria-pressed={auto} onClick={() => { setAuto(!auto); localStorage.setItem(AUTO_KEY, auto ? 'aus' : 'an') }}>{auto ? '⚡ Auto an' : 'Auto aus'}</button>
          {torch !== null && <button aria-pressed={torch} onClick={light}>{torch ? '🔦 an' : '🔦 aus'}</button>}</div>
        <button className="snap" aria-label="Auslösen" disabled={full || shot} onClick={() => void take(live.current.corners)} />
        <div><button className="primary" disabled={!count} onClick={onDone}>Fertig{count ? ` (${count})` : ''}</button></div>
      </div>
    </div>)
}
