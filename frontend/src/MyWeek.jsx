import CancelButton from './CancelButton'
import { fmtHours, fmtRange, fmtTime, weekStart, DAY } from './time'

export default function MyWeek({ usage, mine, gpus, userId, now, onBook, onCancel }) {
  if (!userId) return <p className="muted">Pick or add a user (top right) to see your bookings.</p>
  const pct = usage ? Math.min(100, (usage.hoursThisWeek / usage.weeklyQuotaHours) * 100) : 0
  const left = usage ? Math.max(0, usage.weeklyQuotaHours - usage.hoursThisWeek) : 0
  const resets = weekStart(now) + 7 * DAY
  const label = (b) => { const g = gpus.find((x) => x.id === b.gpuId); return g ? `${g.server} GPU ${g.index}` : b.gpu }

  return (
    <section>
      <div className="page-head">
        <div><h1>My bookings</h1><p className="muted">Your quota and everything you have coming up.</p></div>
        <button className="primary" onClick={() => onBook()}>New booking</button>
      </div>

      {usage && (
        <div className="card quota-card">
          <div className="quota-nums">
            <div><span className="big">{fmtHours(usage.hoursThisWeek)}</span><span className="muted">booked this week</span></div>
            <div><span className="big">{fmtHours(left)}</span><span className="muted">left of {usage.weeklyQuotaHours}h</span></div>
          </div>
          <div className={`meter lg ${pct > 85 ? 'warn' : ''}`} role="progressbar" aria-label="Weekly quota used" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
            <div style={{ width: `${pct}%` }} />
          </div>
          <p className="muted">Resets Monday, {fmtTime(resets)} IST.</p>
        </div>
      )}

      <h2 className="h2">Upcoming</h2>
      {mine.length === 0 ? (
        <div className="empty card"><p><b>No bookings yet.</b></p><p className="muted">Pick a free slot and it will show up here.</p><button className="primary" onClick={() => onBook()}>Book a GPU</button></div>
      ) : (
        <ul className="rows card">
          {mine.map((b) => (
            <li key={b.id}>
              <span className="avatar" aria-hidden="true">G{gpus.find((x) => x.id === b.gpuId)?.index}</span>
              <div><b>{label(b)}</b><span className="muted">{fmtRange(b.s, b.e)}</span></div>
              <CancelButton onConfirm={() => onCancel(b.id)} />
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
