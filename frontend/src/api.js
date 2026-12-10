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
  history: (gpuId, minutes = 5) => req(`/api/gpus/${gpuId}/history?minutes=${minutes}`),
  /** Bookings overlapping [fromMs, toMs); each gets epoch-ms fields s and e. */
  bookings: (gpuId, fromMs, toMs) =>
    req(`/api/bookings?gpuId=${gpuId}&from=${new Date(fromMs).toISOString()}&to=${new Date(toMs).toISOString()}&size=200`)
      .then((p) => p.content.map((b) => ({ ...b, s: Date.parse(b.startAt), e: Date.parse(b.endAt) }))),
  book: (userId, gpuId, startMs, endMs) =>
    post('/api/bookings', { userId, gpuId, startAt: new Date(startMs).toISOString(), endAt: new Date(endMs).toISOString() }),
  cancel: (id) => req(`/api/bookings/${id}`, { method: 'DELETE' }),
  joinWaitlist: (userId, gpuId, wantedHours) => post('/api/waitlist', { userId, gpuId, wantedHours }),
}
