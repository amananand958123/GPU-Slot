import { fmtTime, ticks } from './time'

/**
 * A horizontal time strip. Booked time is a block labelled with the person's name (yours is accent-coloured),
 * `proposed` overlays the slot being chosen (green = free, red = clash), the thin line is "now".
 * Colour is never the only signal: blocks carry names and the strip has a text summary for screen readers.
 */
export default function Availability({ from, to, bookings, userId, proposed, tickEvery = 6, onPick, label, now }) {
  const span = to - from
  const pct = (t) => ((Math.min(Math.max(t, from), to) - from) / span) * 100
  const visible = bookings.filter((b) => b.e > from && b.s < to)
  const summary = visible.length
    ? visible.map((b) => `${b.username} ${fmtTime(b.s)} to ${fmtTime(b.e)}`).join('; ')
    : 'nothing booked'

  return (
    <div className="avail">
      <div className={`avail-track ${onPick ? 'pickable' : ''}`} onClick={onPick} role={onPick ? 'button' : 'img'} tabIndex={onPick ? 0 : undefined}
           onKeyDown={onPick ? (e) => (e.key === 'Enter' || e.key === ' ') && (e.preventDefault(), onPick()) : undefined}
           aria-label={`${label ?? 'Availability'}: ${summary}`}>
        {visible.map((b) => (
          <div key={b.id} className={`avail-block ${b.userId === userId ? 'mine' : ''}`}
               style={{ left: `${pct(b.s)}%`, width: `${pct(b.e) - pct(b.s)}%` }}
               title={`${b.username}: ${fmtTime(b.s)} to ${fmtTime(b.e)}`}>
            <span>{b.userId === userId ? 'You' : b.username}</span>
          </div>
        ))}
        {proposed && (
          <div className={`avail-proposed ${proposed.conflict ? 'bad' : 'ok'}`}
               style={{ left: `${pct(proposed.s)}%`, width: `${pct(proposed.e) - pct(proposed.s)}%` }} />
        )}
        {now > from && now < to && <div className="avail-now" style={{ left: `${pct(now)}%` }} title="Now" />}
      </div>
      <div className="avail-ticks" aria-hidden="true">
        {ticks(from, to, tickEvery).map((t) => <span key={t.at} style={{ left: `${pct(t.at)}%` }}>{t.label}</span>)}
      </div>
    </div>
  )
}
