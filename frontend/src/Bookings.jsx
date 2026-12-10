import { useCallback, useEffect, useState } from 'react'
import { api, fmt, istMidnight } from './api'

const DAYS = 7

export default function Bookings({ gpus, userId, refreshKey }) {
  const [picked, setGpuId] = useState(null)
  const gpuId = picked ?? gpus[0]?.id ?? null
  const [list, setList] = useState([])
  const [msg, setMsg] = useState(null)   // { ok, text }

  const load = useCallback(() => {
    if (!gpuId) return
    api.bookings(gpuId, new Date(istMidnight()), new Date(istMidnight(DAYS))).then(setList).catch((e) => setMsg({ ok: false, text: e.message }))
  }, [gpuId])
  useEffect(load, [load, refreshKey])   // refreshKey changes when an alert arrives (a slot may have moved)

  if (!gpus.length) return <p className="muted">No GPUs registered yet. They appear once the agent sends its first metrics.</p>

  const run = async (fn, okText) => {
    setMsg(null)
    try { await fn(); setMsg({ ok: true, text: okText }); load() } catch (e) { setMsg({ ok: false, text: e.message }) }
  }

  return (
    <section>
      <div className="row">
        <label>GPU{' '}
          <select value={gpuId ?? ''} onChange={(e) => setGpuId(Number(e.target.value))}>
            {gpus.map((g) => <option key={g.id} value={g.id}>{g.server}#{g.index}</option>)}
          </select>
        </label>
      </div>

      <Timeline list={list} userId={userId} />
      <BookForm userId={userId} gpuId={gpuId} run={run} />
      {msg && <p className={msg.ok ? 'notice ok' : 'notice err'} role="status">{msg.text}</p>}

      <h3>Upcoming bookings</h3>
      {list.length === 0 ? <p className="muted">Nothing booked in the next {DAYS} days.</p> : (
        <table>
          <thead><tr><th>Who</th><th>From</th><th>To</th><th /></tr></thead>
          <tbody>
            {list.map((b) => (
              <tr key={b.id} className={b.userId === userId ? 'mine' : ''}>
                <td>{b.username}</td><td>{fmt(b.startAt)}</td><td>{fmt(b.endAt)}</td>
                <td>{b.userId === userId && (
                  <button className="link" onClick={() => run(() => api.cancel(b.id), 'Booking cancelled. Anyone on the waitlist may have been given the slot.')}>Cancel</button>
                )}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}

function BookForm({ userId, gpuId, run }) {
  const [start, setStart] = useState('')
  const [hours, setHours] = useState(2)
  const disabled = !userId || !gpuId

  const submit = (e) => {
    e.preventDefault()
    const s = new Date(start)   // datetime-local is read in the browser's time zone
    const end = new Date(s.getTime() + hours * 3600e3)
    run(() => api.book(userId, gpuId, s.toISOString(), end.toISOString()), 'Booked.')
  }

  return (
    <form className="row form" onSubmit={submit}>
      <label>Start <input type="datetime-local" value={start} required onChange={(e) => setStart(e.target.value)} /></label>
      <label>Hours{' '}
        <select value={hours} onChange={(e) => setHours(Number(e.target.value))}>
          {Array.from({ length: 12 }, (_, i) => i + 1).map((h) => <option key={h}>{h}</option>)}
        </select>
      </label>
      <button disabled={disabled}>Book slot</button>
      <button type="button" className="secondary" disabled={disabled}
        onClick={() => run(() => api.joinWaitlist(userId, gpuId, hours), `On the waitlist for ${hours}h. You get a freed slot automatically if you have used the least GPU time.`)}>
        Join waitlist
      </button>
    </form>
  )
}

/** One row per day (IST); each booking is a block positioned by its share of the 24 hours. */
function Timeline({ list, userId }) {
  const rows = Array.from({ length: DAYS }, (_, i) => istMidnight(i))
  return (
    <div className="timeline" aria-label="Bookings for the next 7 days">
      <div className="tl-row tl-axis"><span />
        <div className="tl-track">{[0, 6, 12, 18].map((h) => <span key={h} style={{ left: `${(h / 24) * 100}%` }}>{String(h).padStart(2, '0')}:00</span>)}</div>
      </div>
      {rows.map((ds) => {
        const de = ds + 864e5
        return (
          <div className="tl-row" key={ds}>
            <span className="tl-day">{new Date(ds).toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata', weekday: 'short', day: 'numeric', month: 'short' })}</span>
            <div className="tl-track">
              {list.filter((b) => new Date(b.startAt) < de && new Date(b.endAt) > ds).map((b) => {
                const s = Math.max(new Date(b.startAt).getTime(), ds), e = Math.min(new Date(b.endAt).getTime(), de)
                return <div key={b.id} className={`tl-block ${b.userId === userId ? 'mine' : ''}`}
                  style={{ left: `${((s - ds) / 864e5) * 100}%`, width: `${((e - s) / 864e5) * 100}%` }}
                  title={`${b.username}: ${fmt(b.startAt)} to ${fmt(b.endAt)}`}>{b.username}</div>
              })}
            </div>
          </div>
        )
      })}
    </div>
  )
}
