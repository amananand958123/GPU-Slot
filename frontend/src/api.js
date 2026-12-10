export const BASE = import.meta.env.VITE_API_URL ?? 'http://localhost:8080'
export const WS_URL = BASE.replace(/^http/, 'ws') + '/ws'

async function req(path, opts = {}) {
  const r = await fetch(BASE + path, { headers: { 'Content-Type': 'application/json' }, ...opts })
  if (!r.ok) {
    let detail
    try { detail = (await r.json()).detail } catch { /* not JSON */ }
    throw new Error(detail || `${r.status} ${r.statusText}`)
  }
  return r.status === 204 ? null : r.json()
}

const post = (path, body) => req(path, { method: 'POST', body: JSON.stringify(body) })

export const api = {
  users: () => req('/api/users'),
  createUser: (username) => post('/api/users', { username }),
  usage: (userId) => req(`/api/users/${userId}/usage`),
  gpus: () => req('/api/gpus'),
  bookings: (gpuId, from, to) =>
    req(`/api/bookings?gpuId=${gpuId}&from=${from.toISOString()}&to=${to.toISOString()}&size=200`).then((p) => p.content),
  book: (userId, gpuId, startAt, endAt) => post('/api/bookings', { userId, gpuId, startAt, endAt }),
  cancel: (id) => req(`/api/bookings/${id}`, { method: 'DELETE' }),
  joinWaitlist: (userId, gpuId, wantedHours) => post('/api/waitlist', { userId, gpuId, wantedHours }),
}

// The lab runs on IST; the backend stores and returns UTC.
const IST_MS = 5.5 * 3600e3
export const fmt = (iso) =>
  new Date(iso).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short' })
export const istMidnight = (offsetDays = 0) =>
  Math.floor((Date.now() + IST_MS) / 864e5) * 864e5 - IST_MS + offsetDays * 864e5
