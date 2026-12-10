import { useEffect, useState } from 'react'
import { api, fmt, istMidnight } from './api'

export default function Usage({ gpus, userId }) {
  const [usage, setUsage] = useState(null)
  const [mine, setMine] = useState([])

  useEffect(() => {
    if (!userId) return
    api.usage(userId).then(setUsage)
    Promise.all(gpus.map((g) => api.bookings(g.id, new Date(), new Date(istMidnight(30))).then((l) => l.map((b) => ({ ...b, gpu: g })))))
      .then((all) => setMine(all.flat().filter((b) => b.userId === userId).sort((a, b) => a.startAt.localeCompare(b.startAt))))
  }, [userId, gpus])

  if (!userId) return <p className="muted">Pick or create a user in the header first.</p>
  if (!usage) return <p className="muted">Loading…</p>

  const pct = Math.min(100, (usage.hoursThisWeek / usage.weeklyQuotaHours) * 100)
  return (
    <section>
      <h3>This week (Mon to Sun, IST)</h3>
      <p><b>{usage.hoursThisWeek.toFixed(1)}h</b> booked of your {usage.weeklyQuotaHours}h quota</p>
      <div className="bar" role="progressbar" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}>
        <div className={pct > 85 ? 'fill warn' : 'fill'} style={{ width: `${pct}%` }} />
      </div>

      <h3>Your upcoming bookings (next 30 days)</h3>
      {mine.length === 0 ? <p className="muted">None.</p> : (
        <ul className="plain">{mine.map((b) => <li key={b.id}>{b.gpu.server}#{b.gpu.index}: {fmt(b.startAt)} to {fmt(b.endAt)}</li>)}</ul>
      )}
    </section>
  )
}
