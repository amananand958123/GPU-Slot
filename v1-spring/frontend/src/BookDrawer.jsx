import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from './api'
import Availability from './Availability'
import { DAY, HOUR, dayStart, fmtDay, fmtHours, fmtRange, fmtTime, istMidnight, nextFree, overlap, weekStart } from './time'

const DURATIONS = [1, 2, 3, 4, 6, 8, 12]
const NOW = -1   // start-time option "right now"

const defaultStart = (day) => (day === 0 ? Math.ceil((Date.now() - istMidnight()) / 18e5) * 30 : 9 * 60)

export default function BookDrawer({ gpus, bookingsByGpu, userId, usage, init, now, onClose, onDone }) {
  const [gpuId, setGpuId] = useState(init.gpuId)
  // Opened from a card / "New booking" (no day chosen): start at the earliest slot that fits 2h. Opened from a schedule day: that day.
  const [first] = useState(() => {
    if (init.day != null) return { day: init.day, start: defaultStart(init.day) }
    const list = bookingsByGpu[init.gpuId] ?? [], t0 = Date.now()
    if (!overlap(list, t0, t0 + 2 * HOUR)) return { day: 0, start: NOW }
    const t = nextFree(list, 2 * HOUR, t0)
    return { day: Math.round((dayStart(t) - istMidnight()) / DAY), start: Math.round((t - dayStart(t)) / 60e3) }
  })
  const [day, setDay] = useState(first.day)
  const [startMin, setStartMin] = useState(first.start)
  const [hours, setHours] = useState(2)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const panel = useRef(null)

  useEffect(() => {
    panel.current?.focus()
    const esc = (e) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [onClose])

  const gpu = gpus.find((g) => g.id === gpuId)
  const list = useMemo(() => bookingsByGpu[gpuId] ?? [], [bookingsByGpu, gpuId])
  const ds = istMidnight(day)
  const start = startMin === NOW ? Math.floor(now / 60e3) * 60e3 : ds + startMin * 60e3
  const end = start + hours * HOUR
  const clash = overlap(list, start, end)
  const past = startMin !== NOW && start < now - 60e3
  const inWeek = start >= weekStart(now) && start < weekStart(now) + 7 * DAY
  const overQuota = usage && inWeek && usage.hoursThisWeek + hours > usage.weeklyQuotaHours
  const canBook = !clash && !past && !overQuota && !busy && userId

  const setDayAndReset = (d) => { setDay(d); setStartMin(defaultStart(d)); setError(null) }
  const findFree = () => {
    const t = nextFree(list, hours * HOUR, Date.now())
    const d = Math.round((dayStart(t) - istMidnight()) / DAY)
    setDay(d); setStartMin(Math.round((t - dayStart(t)) / 60e3)); setError(null)
  }
  const label = gpu ? `${gpu.server} GPU ${gpu.index}` : ''

  const submit = async () => {
    setBusy(true); setError(null)
    try { await api.book(userId, gpuId, start, end); onDone(`Booked ${label}: ${fmtRange(start, end)}`) }
    catch (e) { setError(e.message); setBusy(false) }
  }
  const waitlist = async () => {
    setBusy(true); setError(null)
    try { await api.joinWaitlist(userId, gpuId, hours); onDone(`On the waitlist for ${fmtHours(hours)} on ${label}. If someone cancels, the person who has used the least GPU time gets the slot.`) }
    catch (e) { setError(e.message); setBusy(false) }
  }

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside className="drawer" role="dialog" aria-modal="true" aria-labelledby="drawer-title" tabIndex={-1} ref={panel}>
        <header className="drawer-head">
          <h2 id="drawer-title">Book a GPU</h2>
          <button className="icon" onClick={onClose} aria-label="Close">×</button>
        </header>

        <div className="field">
          <span className="label">GPU</span>
          <div className="chips" role="radiogroup" aria-label="GPU">
            {gpus.map((g) => (
              <button key={g.id} role="radio" aria-checked={g.id === gpuId} className={`chip ${g.id === gpuId ? 'on' : ''}`} onClick={() => setGpuId(g.id)}>
                GPU {g.index}<small>{g.server}</small>
              </button>
            ))}
          </div>
        </div>

        <div className="field">
          <span className="label">Day</span>
          <div className="chips" role="radiogroup" aria-label="Day">
            {Array.from({ length: 7 }, (_, d) => (
              <button key={d} role="radio" aria-checked={d === day} className={`chip ${d === day ? 'on' : ''}`} onClick={() => setDayAndReset(d)}>
                {fmtDay(istMidnight(d) + 12 * HOUR)}
              </button>
            ))}
          </div>
        </div>

        <div className="field row2">
          <label>
            <span className="label">Start (IST)</span>
            <select value={startMin} onChange={(e) => { setStartMin(Number(e.target.value)); setError(null) }}>
              {day === 0 && <option value={NOW}>Right now</option>}
              {Array.from({ length: 48 }, (_, i) => i * 30).map((m) => (
                <option key={m} value={m} disabled={day === 0 && ds + m * 60e3 < now}>{fmtTime(ds + m * 60e3)}</option>
              ))}
            </select>
          </label>
          <div>
            <span className="label">Duration</span>
            <div className="chips" role="radiogroup" aria-label="Duration">
              {DURATIONS.map((h) => (
                <button key={h} role="radio" aria-checked={h === hours} className={`chip small ${h === hours ? 'on' : ''}`} onClick={() => { setHours(h); setError(null) }}>{h}h</button>
              ))}
            </div>
          </div>
        </div>

        <div className="field">
          <span className="label">{fmtDay(ds + 12 * HOUR)} on {label}</span>
          <Availability from={ds} to={ds + DAY} bookings={list} userId={userId} now={now} tickEvery={3} label={`${label} ${fmtDay(ds + 12 * HOUR)}`}
                        proposed={past ? null : { s: start, e: end, conflict: Boolean(clash) }} />
          <p className="legend"><i className="sw mine" />Yours <i className="sw other" />Others <i className="sw ok" />Your pick <i className="sw now" />Now</p>
        </div>

        <div className={`verdict ${clash || past || overQuota ? 'bad' : 'ok'}`} role="status">
          {past ? 'That start time has already passed.'
            : clash ? `Clashes with ${clash.username}'s booking (${fmtTime(clash.s)} to ${fmtTime(clash.e)}).`
            : overQuota ? `Over your weekly quota: ${fmtHours(usage.weeklyQuotaHours - usage.hoursThisWeek)} left, you asked for ${fmtHours(hours)}.`
            : `Free: ${fmtRange(start, end)} (${fmtHours(hours)}).`}
        </div>
        {usage && <p className="muted quota">Weekly quota: {fmtHours(usage.hoursThisWeek)} of {usage.weeklyQuotaHours}h used (Mon to Sun).</p>}
        {!userId && <p className="verdict bad">Pick or add a user first (top right).</p>}
        {error && <p className="verdict bad" role="alert">{error}</p>}

        <footer className="drawer-foot">
          <button className="primary" disabled={!canBook} onClick={submit}>{busy ? 'Booking…' : `Book ${fmtHours(hours)}`}</button>
          <button className="secondary" onClick={findFree}>Find next free slot</button>
          {clash && <button className="secondary" disabled={busy || !userId} onClick={waitlist}>Join waitlist</button>}
        </footer>
      </aside>
    </div>
  )
}
