import { useCallback, useEffect, useState } from 'react'
import { api, BASE } from './api'
import Bookings from './Bookings'
import GpuCard from './GpuCard'
import Usage from './Usage'
import { useLive } from './useLive'

const TABS = [['dashboard', 'Dashboard'], ['bookings', 'Bookings'], ['usage', 'My usage']]

export default function App() {
  const [users, setUsers] = useState([])
  const [userId, setUserId] = useState(() => Number(localStorage.getItem('userId')) || null)
  const [gpus, setGpus] = useState([])
  const [tab, setTab] = useState('dashboard')
  const [down, setDown] = useState(false)

  const pickUser = (id) => { setUserId(id); localStorage.setItem('userId', id) }
  const loadGpus = useCallback(() => api.gpus().then((g) => { setGpus(g); setDown(false) }).catch(() => setDown(true)), [])

  useEffect(() => {
    api.users().then((u) => { setUsers(u); if (!userId && u[0]) pickUser(u[0].id) }).catch(() => setDown(true))
    loadGpus()
    const t = setInterval(loadGpus, 15_000)   // refresh "booked by" status
    return () => clearInterval(t)
  }, [loadGpus]) // eslint-disable-line react-hooks/exhaustive-deps

  const { series, alerts, connected, dismiss } = useLive(gpus, userId)

  const addUser = async (e) => {
    e.preventDefault()
    const name = new FormData(e.target).get('name').trim()
    if (!name) return
    try { const u = await api.createUser(name); setUsers((x) => [...x, u]); pickUser(u.id); e.target.reset() }
    catch (err) { alert(err.message) }
  }

  return (
    <div className="app">
      <header className="top">
        <h1>GPU Slot</h1>
        <nav>{TABS.map(([k, label]) => <button key={k} className={tab === k ? 'tab on' : 'tab'} onClick={() => setTab(k)}>{label}</button>)}</nav>
        <div className="who">
          <span className={`dot ${connected ? 'ok' : 'off'}`} title={connected ? 'live' : 'not connected'} />
          <select value={userId ?? ''} onChange={(e) => pickUser(Number(e.target.value))} aria-label="Current user">
            {!userId && <option value="">No user</option>}
            {users.map((u) => <option key={u.id} value={u.id}>{u.username}</option>)}
          </select>
          <form onSubmit={addUser}><input name="name" placeholder="new user" aria-label="New username" /><button className="secondary">Add</button></form>
        </div>
      </header>

      {down && <p className="notice err">Backend not reachable at {BASE}. Start it with <code>./mvnw spring-boot:run</code>.</p>}

      {alerts.length > 0 && (
        <div className="alerts" aria-live="polite">
          {alerts.slice(0, 4).map((a) => (
            <p key={a.id} className="notice warn">{a.message}<button className="link" onClick={() => dismiss(a.id)}>dismiss</button></p>
          ))}
        </div>
      )}

      <main>
        {tab === 'dashboard' && (gpus.length === 0
          ? <p className="muted">No GPUs yet. They register when the agent sends its first metrics (<code>agent/agent.py</code>).</p>
          : <div className="grid">{gpus.map((g) => <GpuCard key={g.id} gpu={g} points={series[g.id] ?? (g.latest ? [g.latest] : [])} />)}</div>)}
        {tab === 'bookings' && <Bookings gpus={gpus} userId={userId} refreshKey={alerts[0]?.id} />}
        {tab === 'usage' && <Usage gpus={gpus} userId={userId} />}
      </main>
    </div>
  )
}
