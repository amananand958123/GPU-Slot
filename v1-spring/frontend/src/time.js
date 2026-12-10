// All lab times are IST (UTC+5:30, no DST). The backend speaks UTC; the UI always shows IST.
const IST = 5.5 * 3600e3
export const DAY = 864e5
export const HOUR = 3600e3
const HALF = 30 * 60e3
const TZ = { timeZone: 'Asia/Kolkata' }

export const dayStart = (ms) => Math.floor((ms + IST) / DAY) * DAY - IST
export const istMidnight = (offsetDays = 0) => dayStart(Date.now()) + offsetDays * DAY
/** Monday 00:00 IST of the week containing ms (quota weeks run Mon-Sun). */
export const weekStart = (ms) => dayStart(ms) - ((new Date(ms + IST).getUTCDay() + 6) % 7) * DAY

export const fmtTime = (ms) => new Date(ms).toLocaleTimeString('en-IN', { ...TZ, hour: 'numeric', minute: '2-digit', hour12: true })
export function fmtDay(ms) {
  const diff = Math.round((dayStart(ms) - istMidnight()) / DAY)
  if (diff === 0) return 'Today'
  if (diff === 1) return 'Tomorrow'
  return new Date(ms).toLocaleDateString('en-IN', { ...TZ, weekday: 'short', day: 'numeric', month: 'short' })
}
export const fmtWhen = (ms) => `${fmtDay(ms)}, ${fmtTime(ms)}`
export const fmtRange = (s, e) => (dayStart(s) === dayStart(e - 1) ? `${fmtDay(s)}, ${fmtTime(s)} to ${fmtTime(e)}` : `${fmtWhen(s)} to ${fmtWhen(e)}`)
export const fmtHours = (h) => `${Number.isInteger(h) ? h : h.toFixed(1)}h`

/** Hour labels ("6 am") every stepH hours strictly inside (from, to). */
export function ticks(from, to, stepH) {
  const step = stepH * HOUR
  const out = []
  for (let t = Math.floor((from + IST) / step) * step - IST + step; t < to; t += step) {
    out.push({ at: t, label: new Date(t).toLocaleTimeString('en-IN', { ...TZ, hour: 'numeric', hour12: true }) })
  }
  return out
}

/** The booking (if any) that overlaps [s, e). Bookings carry epoch-ms fields s and e. */
export const overlap = (list, s, e) => list.find((b) => b.s < e && b.e > s)

/** Earliest half-hour start at or after `from` where a booking of `dur` ms fits between existing ones. */
export function nextFree(list, dur, from = Date.now()) {
  let t = Math.ceil(from / HALF) * HALF   // :00/:30 boundaries are the same in UTC and IST
  for (const b of [...list].sort((a, c) => a.s - c.s)) {
    if (b.e <= t) continue
    if (t + dur <= b.s) return t
    t = Math.ceil(b.e / HALF) * HALF
  }
  return t
}
