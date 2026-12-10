import { useState } from 'react'
import Availability from './Availability'
import CancelButton from './CancelButton'
import { DAY, fmtDay, fmtRange, istMidnight } from './time'

const DAYS = 7

export default function Schedule({ gpus, bookingsByGpu, userId, now, onBook, onCancel }) {
  const [picked, setPicked] = useState(null)
  const gpu = gpus.find((g) => g.id === picked) ?? gpus[0]
  if (!gpu) return <Empty />
  const list = bookingsByGpu[gpu.id] ?? []
  const upcoming = list.filter((b) => b.e > now)

  return (
    <section>
      <div className="page-head">
        <div>
          <h1>Schedule</h1>
          <p className="muted">Click a day to book it. Times are in IST.</p>
        </div>
        <div className="segmented" role="tablist" aria-label="GPU">
          {gpus.map((g) => (
            <button key={g.id} role="tab" aria-selected={g.id === gpu.id} className={g.id === gpu.id ? 'on' : ''} onClick={() => setPicked(g.id)}>
              {g.server} GPU {g.index}
            </button>
          ))}
        </div>
      </div>

      <div className="card week">
        {Array.from({ length: DAYS }, (_, d) => {
          const ds = istMidnight(d)
          return (
            <div className="week-row" key={d}>
              <button className="week-day" onClick={() => onBook(gpu.id, d)} aria-label={`Book ${fmtDay(ds + 12 * 36e5)}`}>
                <b>{fmtDay(ds + 12 * 36e5)}</b><span>+ Book</span>
              </button>
              <Availability from={ds} to={ds + DAY} bookings={list} userId={userId} now={now} onPick={() => onBook(gpu.id, d)}
                            label={`${gpu.server} GPU ${gpu.index}, ${fmtDay(ds + 12 * 36e5)}`} />
            </div>
          )
        })}
        <p className="legend"><i className="sw mine" />Your bookings <i className="sw other" />Others <i className="sw now" />Now</p>
      </div>

      <h2 className="h2">Upcoming on this GPU</h2>
      {upcoming.length === 0 ? <p className="muted">Nothing booked. This GPU is all yours.</p> : (
        <ul className="rows card">
          {upcoming.map((b) => (
            <li key={b.id} className={b.userId === userId ? 'mine' : ''}>
              <span className="avatar" aria-hidden="true">{b.username[0].toUpperCase()}</span>
              <div><b>{b.userId === userId ? 'You' : b.username}</b><span className="muted">{fmtRange(b.s, b.e)}</span></div>
              {b.userId === userId && <CancelButton onConfirm={() => onCancel(b.id)} />}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function Empty() {
  return <p className="muted">No GPUs registered yet. They appear when the agent sends its first metrics.</p>
}
