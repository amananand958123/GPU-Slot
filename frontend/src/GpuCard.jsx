import { useEffect, useState } from 'react'
import { Area, AreaChart, ResponsiveContainer, Tooltip, YAxis } from 'recharts'
import Availability from './Availability'
import { DAY, HOUR, fmtTime, fmtWhen, nextFree } from './time'

const STALE_MS = 30_000

export default function GpuCard({ gpu, points, bookings, userId, onBook }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 5000); return () => clearInterval(t) }, [])

  const last = points.at(-1)
  const live = last && now - new Date(last.ts).getTime() < STALE_MS
  const memPct = last ? (last.memUsed / last.memTotal) * 100 : 0
  const inUse = Boolean(gpu.current)
  const free = nextFree(bookings, 2 * HOUR, now)
  const upNext = bookings.filter((b) => b.s > now).sort((a, b) => a.s - b.s)[0]

  return (
    <article className="card gpu">
      <header className="gpu-head">
        <div>
          <h2>{gpu.server} <span className="idx">GPU {gpu.index}</span></h2>
          <p className="muted">{gpu.model ?? 'Unknown model'}</p>
        </div>
        <span className={`pill ${inUse ? 'warn' : 'ok'}`}>
          <i aria-hidden="true" />{inUse ? `In use by ${gpu.current.username} until ${fmtTime(Date.parse(gpu.current.endAt))}` : 'Free now'}
        </span>
      </header>

      <div className="gpu-metrics">
        <div className="util">
          <span className="big">{last ? Math.round(last.util) : '–'}<small>%</small></span>
          <span className="muted">GPU utilization</span>
        </div>
        <div className="spark" role="img" aria-label={last ? `Utilization over the last ${points.length} samples, now ${last.util}%` : 'No data'}>
          {points.length > 1 ? (
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={points} margin={{ top: 6, right: 0, bottom: 0, left: 0 }}>
                <defs>
                  <linearGradient id={`g${gpu.id}`} x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="var(--accent)" stopOpacity={0.35} />
                    <stop offset="100%" stopColor="var(--accent)" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <YAxis domain={[0, 100]} hide />
                <Tooltip formatter={(v) => [`${v}%`, 'Utilization']} labelFormatter={() => ''} contentStyle={{ borderRadius: 8, fontSize: 12 }} />
                <Area type="monotone" dataKey="util" stroke="var(--accent)" strokeWidth={2} fill={`url(#g${gpu.id})`} isAnimationActive={false} dot={false} />
              </AreaChart>
            </ResponsiveContainer>
          ) : <p className="muted center">Collecting data…</p>}
        </div>
      </div>

      <div className="meters">
        <div>
          <div className="meter-row"><span>Memory</span><b>{last ? `${(last.memUsed / 1024).toFixed(1)} of ${(last.memTotal / 1024).toFixed(0)} GB` : '–'}</b></div>
          <div className="meter" role="progressbar" aria-label="GPU memory used" aria-valuenow={Math.round(memPct)} aria-valuemin={0} aria-valuemax={100}>
            <div style={{ width: `${memPct}%` }} />
          </div>
        </div>
        <div className="temp"><span>Temp</span><b>{last ? `${last.temp}°C` : '–'}</b></div>
      </div>
      {!live && <p className="agent-off"><i aria-hidden="true" />{last ? 'Agent offline: numbers may be out of date' : 'No agent connected yet'}</p>}

      <section className="next24">
        <div className="section-label"><span>Next 24 hours</span>
          <span className="muted">{inUse ? `Next free for 2h: ${fmtWhen(free)}` : upNext ? `Free until ${fmtWhen(upNext.s)}` : 'Nothing booked for the next month'}</span>
        </div>
        <Availability from={now} to={now + DAY} bookings={bookings} userId={userId} now={now} label={`${gpu.server} GPU ${gpu.index} next 24 hours`} />
      </section>

      <button className="primary block" onClick={() => onBook(gpu.id)}>Book this GPU</button>
    </article>
  )
}
