import { useCallback, useEffect, useMemo, useState } from 'react'
import { api, BASE } from './api'
import BookDrawer from './BookDrawer'
import GpuCard from './GpuCard'
import MyWeek from './MyWeek'
import Schedule from './Schedule'
import Toasts from './Toasts'
import UserMenu from './UserMenu'
import { fmtHours, fmtTime, fmtWhen, istMidnight } from './time'
import { useLive } from './useLive'

const TABS = [['dashboard', 'Dashboard'], ['schedule', 'Schedule'], ['mine', 'My bookings']]

export default function App() {
  const [users, setUsers] = useState([])
  const [userId, setUserId] = useState(() => Number(localStorage.getItem('userId')) || null)
  const [gpus, setGpus] = useState(null)               // null while the first load is in flight
  const [bookingsByGpu, setBookings] = useState({})
  const [usage, setUsage] = useState(null)
  const [tab, setTab] = useState('dashboard')
  const [drawer, setDrawer] = useState(null)           // { gpuId, day } while the booking panel is open
  const [down, setDown] = useState(false)
  const [toasts, setToasts] = useState([])
  const [now, setNow] = useState(() => Date.now())   // refreshed on every reload, so render stays pure

  const dismiss = (id) => setToasts((t) => t.filter((x) => x.id !== id))
  const toast = useCallback((text, kind = 'info') => {
    const id = crypto.randomUUID()
    setToasts((t) => [...t, { id, text, kind }].slice(-4))
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === 'error' ? 9000 : 6500)
  }, [])

  const reload = useCallback(async () => {
    try {
      const g = await api.gpus()
      setGpus(g); setDown(false); setNow(Date.now())
      const lists = await Promise.all(g.map((x) => api.bookings(x.id, istMidnight(0), istMidnight(31))))
      setBookings(Object.fromEntries(g.map((x, i) => [x.id, lists[i]])))
      if (userId) setUsage(await api.usage(userId))
    } catch { setDown(true) }
  }, [userId])

  useEffect(() => {
    reload()
    const t = setInterval(reload, 15_000)   // keeps "in use by" and the availability strips fresh
    return () => clearInterval(t)
  }, [reload])

  const pickUser = (id) => { setUserId(id); localStorage.setItem('userId', id) }
  useEffect(() => {
    api.users().then((u) => { setUsers(u); if (!userId && u[0]) pickUser(u[0].id) }).catch(() => setDown(true))
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  const { series, connected } = useLive(gpus ?? [], userId, (msg) => { toast(msg, 'alert'); reload() })

  const mine = useMemo(() => Object.values(bookingsByGpu).flat()
    .filter((b) => b.userId === userId && b.e > now).sort((a, b) => a.s - b.s), [bookingsByGpu, userId, now])

  const openBook = (gpuId, day) => setDrawer({ gpuId: gpuId ?? gpus?.[0]?.id, day })
  const onDone = (text) => { setDrawer(null); toast(text, 'success'); reload() }
  const cancel = async (id) => {
    try { await api.cancel(id); toast('Booking cancelled.', 'success'); reload() } catch (e) { toast(e.message, 'error') }
  }
  const addUser = async (name) => {
    try { const u = await api.createUser(name); setUsers((x) => [...x, u]); pickUser(u.id) }
    catch { toast('That name is already taken.', 'error') }
  }

  return (
    <>
      <a className="skip" href="#main">Skip to content</a>
      <header className="top">
        <div className="top-in">
          <div className="brand"><span className="logo" aria-hidden="true">G</span>GPU Slot</div>
          <nav aria-label="Main">
            {TABS.map(([k, label]) => <button key={k} className={tab === k ? 'tab on' : 'tab'} aria-current={tab === k ? 'page' : undefined} onClick={() => setTab(k)}>{label}</button>)}
          </nav>
          <div className="top-right">
            <span className={`live ${connected ? 'on' : ''}`} title={connected ? 'Receiving live updates' : 'Reconnecting…'}><i aria-hidden="true" />{connected ? 'Live' : 'Offline'}</span>
            <UserMenu users={users} userId={userId} onPick={pickUser} onAdd={addUser} />
          </div>
        </div>
      </header>

      <main id="main" className="page">
        {down && (
          <div className="banner bad" role="alert">
            <b>Can't reach the server</b> at {BASE}. Start the backend with <code>./mvnw spring-boot:run</code>; this page retries by itself.
          </div>
        )}

        {tab === 'dashboard' && (
          <section>
            <div className="page-head">
              <div><h1>Dashboard</h1><p className="muted">Live status of every GPU, and when each one is free.</p></div>
              <button className="primary" onClick={() => openBook()} disabled={!gpus?.length}>New booking</button>
            </div>
            {gpus === null ? <Skeletons /> : gpus.length === 0 ? <NoGpus /> : (
              <>
                <Summary gpus={gpus} mine={mine} usage={usage} now={now} />
                <div className="grid">
                  {gpus.map((g) => <GpuCard key={g.id} gpu={g} points={series[g.id] ?? (g.latest ? [g.latest] : [])}
                                           bookings={bookingsByGpu[g.id] ?? []} userId={userId} onBook={openBook} />)}
                </div>
              </>
            )}
          </section>
        )}
        {tab === 'schedule' && (gpus === null ? <Skeletons /> :
          <Schedule gpus={gpus} bookingsByGpu={bookingsByGpu} userId={userId} now={now} onBook={openBook} onCancel={cancel} />)}
        {tab === 'mine' && <MyWeek usage={usage} mine={mine} gpus={gpus ?? []} userId={userId} now={now} onBook={openBook} onCancel={cancel} />}
      </main>

      {drawer && gpus && (
        <BookDrawer gpus={gpus} bookingsByGpu={bookingsByGpu} userId={userId} usage={usage} init={drawer} now={now}
                    onClose={() => setDrawer(null)} onDone={onDone} />
      )}
      <Toasts toasts={toasts} dismiss={dismiss} />
    </>
  )
}

function Summary({ gpus, mine, usage, now }) {
  const free = gpus.filter((g) => !g.current)
  const next = mine[0]
  const pct = usage ? Math.min(100, (usage.hoursThisWeek / usage.weeklyQuotaHours) * 100) : 0
  const g = next && gpus.find((x) => x.id === next.gpuId)
  return (
    <div className="summary">
      <div className="card tile">
        <span className="muted">Free right now</span>
        <b className="big">{free.length}<small> of {gpus.length} GPUs</small></b>
        <span className="muted">{free.length ? free.map((x) => `GPU ${x.index}`).join(', ') : 'Everything is booked. Check the schedule.'}</span>
      </div>
      <div className="card tile">
        <span className="muted">Your next booking</span>
        <b className="big sm">{next ? (next.s <= now ? `Now, until ${fmtTime(next.e)}` : fmtWhen(next.s)) : 'Nothing yet'}</b>
        <span className="muted">{next ? (g ? `${g.server} GPU ${g.index}` : next.gpu) : 'Book a slot with the button above.'}</span>
      </div>
      <div className="card tile">
        <span className="muted">Your week</span>
        <b className="big">{usage ? fmtHours(usage.hoursThisWeek) : '–'}<small> of {usage ? usage.weeklyQuotaHours : '–'}h</small></b>
        <div className={`meter ${pct > 85 ? 'warn' : ''}`} role="progressbar" aria-label="Weekly quota used" aria-valuenow={Math.round(pct)} aria-valuemin={0} aria-valuemax={100}><div style={{ width: `${pct}%` }} /></div>
      </div>
    </div>
  )
}

const Skeletons = () => <div className="grid" aria-busy="true"><div className="card skeleton" /><div className="card skeleton" /></div>

const NoGpus = () => (
  <div className="card empty">
    <p><b>No GPUs yet</b></p>
    <p className="muted">A GPU shows up here as soon as the agent on the server reports in.</p>
    <code>GPUSLOT_URL={BASE} GPUSLOT_TOKEN=… python agent/agent.py</code>
  </div>
)
