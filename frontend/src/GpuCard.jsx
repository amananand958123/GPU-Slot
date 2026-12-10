import { useEffect, useState } from 'react'
import { Area, AreaChart, ResponsiveContainer, Tooltip, YAxis } from 'recharts'
import { fmt } from './api'

const STALE_MS = 30_000

export default function GpuCard({ gpu, points }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 5000); return () => clearInterval(t) }, [])
  const last = points.at(-1)
  const online = last && now - new Date(last.ts).getTime() < STALE_MS
  const memPct = last ? Math.round((last.memUsed / last.memTotal) * 100) : 0

  return (
    <article className="card">
      <header className="card-head">
        <div>
          <h3>{gpu.server}#{gpu.index}</h3>
          <span className="muted">{gpu.model ?? 'unknown model'}</span>
        </div>
        <span className={`chip ${online ? 'ok' : 'off'}`}>{online ? 'agent live' : 'agent offline'}</span>
      </header>

      <p className={`booked ${gpu.current ? 'busy' : 'free'}`}>
        {gpu.current
          ? <>Booked by <b>{gpu.current.username}</b> until {fmt(gpu.current.endAt)}</>
          : 'Free right now'}
      </p>

      {last ? (
        <>
          <div className="stats">
            <Stat label="Utilization" value={`${last.util}%`} />
            <Stat label="Memory" value={`${(last.memUsed / 1024).toFixed(1)} / ${(last.memTotal / 1024).toFixed(0)} GB`} sub={`${memPct}%`} />
            <Stat label="Temp" value={`${last.temp}°C`} />
          </div>
          <div className="chart" role="img" aria-label={`GPU utilization over the last ${points.length} samples, now ${last.util}%`}>
            <ResponsiveContainer width="100%" height={90}>
              <AreaChart data={points} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
                <YAxis domain={[0, 100]} width={28} tick={{ fontSize: 10 }} tickLine={false} axisLine={false} />
                <Tooltip formatter={(v) => [`${v}%`, 'Utilization']} labelFormatter={() => ''} />
                <Area type="monotone" dataKey="util" stroke="var(--accent)" fill="var(--accent)" fillOpacity={0.15}
                      strokeWidth={2} isAnimationActive={false} dot={false} />
              </AreaChart>
            </ResponsiveContainer>
          </div>
        </>
      ) : (
        <p className="muted">No metrics yet. Start the agent on the GPU server.</p>
      )}
    </article>
  )
}

function Stat({ label, value, sub }) {
  return (
    <div className="stat">
      <span className="muted">{label}</span>
      <b>{value}</b>
      {sub && <span className="muted">{sub}</span>}
    </div>
  )
}
