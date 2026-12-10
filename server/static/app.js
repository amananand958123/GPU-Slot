const $ = (s) => document.querySelector(s), app = $('#app')
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const IST = (t) => new Date(t * 1000).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit', hour12: true })
const dur = (s) => { s = Math.max(0, Math.floor(s)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m ${String(s % 60).padStart(2, '0')}s` }
let lastSig = null, lastEv = null, skew = 0, timer = null, logTimer = null, revealed = null, logOpen = { id: null, text: '', next: 0 }   // skew = server time - browser time, so countdowns follow the server clock

async function api(path, body, method) {
  const r = await fetch(path, { method: method || (body === undefined ? 'GET' : 'POST'), headers: { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body) })
  const j = await r.json().catch(() => ({}))
  if (!r.ok) { const d = j.detail; const e = new Error(typeof d === 'object' && d ? d.detail || d.error : d || r.statusText); e.status = r.status; throw e }
  return j
}
function toast(m, e) { const t = document.createElement('div'); t.className = 'toast' + (e ? ' e' : ''); t.textContent = m; document.body.append(t); setTimeout(() => t.remove(), 4500) }
const act = (fn) => async (...a) => { try { await fn(...a) } catch (e) { toast(e.message, true) } }
const gpuCard = (g) => !g ? '' : `<div class="card"><div class="row sp"><b>${esc(g.name)}</b><span class="mu sm">${g.temp}°C</span></div>
  <div class="grid2" style="margin-top:.6rem"><div><div class="row sp sm"><span>Compute</span><span>${g.util}%</span></div><div class="bar"><i style="width:${g.util}%"></i></div></div>
  <div><div class="row sp sm"><span>Memory</span><span>${(g.mem_used / 1024).toFixed(1)} / ${(g.mem_total / 1024).toFixed(0)} GB</span></div><div class="bar"><i style="width:${g.mem_used / g.mem_total * 100}%"></i></div></div></div>
  <p class="mu sm">Shared with other users outside this system, so free memory can be lower than the total.</p></div>`

const noticeHtml = (n) => (n.banner || n.frozen) ? `<div class="ban nt">${n.frozen ? '<b>New jobs are paused.</b> Running jobs continue. ' : ''}${esc(n.banner)}</div>` : ''
const DAY = 86400, IST_OFF = 19800
const timeline = (s) => {   // next 7 days in IST, one bar per day; the red tick is "now"
  const blocks = [...(s.current ? [[s.current.start, s.current.ends]] : []), ...s.queue.map((q) => [q.start, q.end])]
  const t0 = Math.floor((s.now + IST_OFF) / DAY) * DAY - IST_OFF
  const days = [...Array(7)].map((_, i) => { const a = t0 + i * DAY, b = a + DAY
    const bars = blocks.filter(([x, y]) => x < b && y > a).map(([x, y]) => `<i style="left:${(Math.max(x, a) - a) / DAY * 100}%;width:${(Math.min(y, b) - Math.max(x, a)) / DAY * 100}%"></i>`).join('')
    const now = i === 0 ? `<i class="now" style="left:${(s.now - a) / DAY * 100}%"></i>` : ''
    return `<div class="day"><span class="mu">${new Date((a + IST_OFF) * 1000).toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', timeZone: 'UTC' })}</span><div class="tl">${bars}${now}</div></div>` }).join('')
  return `<div class="card"><h2>Next 7 days <span class="mu sm">(IST)</span></h2>${days}<div class="row sp sm mu" style="margin-left:4.8rem"><span>00:00</span><span>12:00</span><span>24:00</span></div></div>` }

function route() { clearInterval(timer); clearInterval(logTimer); lastSig = null; lastEv = null; document.title = 'GPU Slot'; revealed = null; logOpen = { id: null, text: '', next: 0 }; const h = location.hash; const g = h.match(/^#\/g\/(.+)/)
  if (g) return guest(g[1]); if (h === '#/admin') return adminPage(); return home() }
addEventListener('hashchange', route); route()

// ---------- home ----------
async function home() {
  const draw = async () => { const s = await api('/api/status'); skew = s.now - Date.now() / 1000
    const mine = localStorage.gtoken
    app.innerHTML = `<header><b>GPU Slot</b><span class="row">${mine ? `<a href="#/g/${esc(mine)}">My request</a>` : ''}<a href="#/admin">Admin</a></span></header>
    <div><h1>Borrow the A100 for your AI agent</h1><p class="mu">Ask for a time slot. Once approved you get an API key your agent can use during that window.</p></div>
    ${noticeHtml(s)}${gpuCard(s.gpu)}${timeline(s)}
    <div class="card"><h2>${s.current ? 'In use now' : 'Free right now'}</h2>
      ${s.current ? `<p><b>${esc(s.current.who)}</b> until ${IST(s.current.ends)} IST</p>` : '<p class="mu">Nobody holds the GPU. Approved requests start immediately.</p>'}
      ${s.queue.length ? `<h2 style="margin-top:1rem">Up next</h2><div class="list">${s.queue.map((q) => `<div><span>${esc(q.who)}</span><span class="mu sm">${IST(q.start)} – ${IST(q.end)} IST</span></div>`).join('')}</div>` : ''}</div>
    <form class="card" id="f"><h2>Request access</h2><div class="grid2">
      <label>Your name<input name="name" required maxlength="80" autocomplete="name"></label>
      <label>Email<input name="email" type="email" required autocomplete="email"></label></div>
      <label style="margin-top:.8rem">What will you run?<textarea name="purpose" required rows="3" maxlength="500" placeholder="e.g. Fine-tune a 7B model with LoRA for ~2 hours"></textarea></label>
      <div class="grid2" style="margin-top:.8rem"><label>Hours needed (${s.min_hours} – ${s.max_hours})<input name="hours" type="number" step="any" min="${s.min_hours}" max="${s.max_hours}" value="${Math.min(1, s.max_hours)}" required></label>
      <label>Preferred start, IST (optional)<input name="start" type="datetime-local"></label></div>
      <label class="chk" style="margin-top:.8rem"><input type="checkbox" name="agree" required><span>I will only run the work I described: no crypto-mining, attacks or anything illegal. I understand the admin can see my jobs and network destinations and can end my slot at any time.</span></label>
      <input name="website" tabindex="-1" autocomplete="off" aria-hidden="true" style="position:absolute;left:-9999px;height:0;width:0;opacity:0">
      <p class="mu sm">No account needed. You will get a private link to follow your request. Times are IST.</p>
      <button style="margin-top:.4rem">Send request</button></form>`
    $('#f').onsubmit = act(async (e) => { e.preventDefault(); const f = new FormData(e.target)
      const st = f.get('start') ? Math.floor(new Date(f.get('start') + ':00+05:30').getTime() / 1000) : null
      const r = await api('/api/requests', { name: f.get('name'), email: f.get('email'), purpose: f.get('purpose'), hours: +f.get('hours'), preferred_start: st, website: f.get('website'), agree: true })
      localStorage.gtoken = r.gtoken; location.hash = '#/g/' + r.gtoken }) }
  await draw().catch((e) => toast(e.message, true))
}

// ---------- guest ----------
async function guest(g) {
  const draw = async () => { let d; try { d = await api('/api/guest/' + g) } catch (e) { app.innerHTML = `<header><a href="#/">← Home</a></header><div class="card"><h2>Link not found</h2><p class="mu">${esc(e.message)}</p></div>`; return }
    skew = d.now - Date.now() / 1000; alertNew(d)
    const sig = JSON.stringify(d, (k, v) => (k === 'now' || k === 'seconds_left') ? 0 : v)
    if (sig === lastSig) return; lastSig = sig          // nothing changed: leave the page (and any click in progress) alone
    const L = d.lease, r = d.request
    let body = ''
    if (r.status === 'PENDING') body = `<div class="card"><span class="pill wn">Waiting for approval</span><p>The admin has your request. Keep this page's link: it is your private status page.</p><button class="s" id="cancel">Cancel request</button></div>`
    else if (r.status === 'DENIED') body = `<div class="card"><span class="pill bd">Not approved</span><p>${esc(r.deny_reason || 'No reason given.')}</p></div>`
    else if (r.status === 'CANCELLED') body = `<div class="card"><span class="pill">Cancelled</span></div>`
    else if (L) body = leaseView(g, d)
    app.innerHTML = `<header><a href="#/">← Home</a><span class="mu sm">${esc(r.name)}</span></header>${noticeHtml(d)}<h1>Your request</h1><p class="mu">${esc(r.purpose)} · ${r.hours} h</p>${body}`
    wire(g, d) }
  await draw(); timer = setInterval(() => { draw().catch(() => {}) }, 3000)
  logTimer = setInterval(() => { if (logOpen.id) refreshLog(g).catch(() => {}) }, 2500)   // live tail of the open log
}
const ALERT = ['started', 'ending_soon', 'grace_started', 'ended', 'unclaimed', 'limit', 'suspicious', 'job_finished', 'key_reissued', 'extended']
function alertNew(d) {   // toast + browser notification for events that arrived since the last poll
  const ids = d.events.map((e) => e.id); if (lastEv === null) { lastEv = Math.max(0, ...ids); return }
  d.events.filter((e) => e.id > lastEv && ALERT.includes(e.kind)).reverse().forEach((e) => { toast(e.msg); document.title = '● GPU Slot'
    if (window.Notification && Notification.permission === 'granted') new Notification('GPU Slot', { body: e.msg }) })
  lastEv = Math.max(lastEv, ...ids) }
const left = (L) => L.end - (Date.now() / 1000 + skew)
function leaseView(g, d) { const L = d.lease
  const ev = d.events.length ? `<div class="card"><h2>Activity</h2><div class="list">${d.events.map((e) => `<div><span>${esc(e.msg)}</span><span class="mu sm">${IST(e.ts)}</span></div>`).join('')}</div></div>` : ''
  if (L.state === 'QUEUED') return `<div class="card"><span class="pill wn">Approved: waiting for your turn</span><p>Position <b>${d.position}</b> in the queue. Scheduled ${IST(L.start)} – ${IST(L.end)} IST. It starts as soon as the GPU is free.</p>
    <p class="sm mu">Your key already works for queueing: jobs your agent submits now start by themselves when your slot begins (they must fetch their own inputs, e.g. git clone or curl). <a href="/api/guest/${g}/calendar.ics">Add to calendar</a></p>
    ${d.key_ready || revealed ? keyBox() : ''}<button class="s" id="cancel">Cancel slot</button></div>${jobsView(d)}${ev}`
  if (L.state === 'ENDED' || L.state === 'REVOKED') return `<div class="card"><span class="pill">Slot ended</span><p>${esc({ completed: 'Your time was up.', left: 'You left; jobs were stopped.', no_answer: 'No answer after time ran out; jobs were stopped.', admin: 'The admin ended this slot.', cancelled: 'You cancelled.', extension_denied: 'Extension not approved; jobs were stopped.' }[L.ended_reason] || '')}</p><p class="mu sm">Outputs stay downloadable for 24 hours.${d.can_download ? ` <a href="/api/guest/${g}/archive">Download everything (.tar.gz)</a>` : ''}</p></div>${jobsView(d)}${ev}`
  const grace = L.state === 'GRACE'
  return `${grace ? `<div class="ban"><b>Time is up, but a job is still running.</b><p>Extend (+1 h) or leave? If you leave, or do not answer within <b id="gl">${dur((L.grace_until || 0) - (Date.now() / 1000 + skew))}</b>, the job is stopped so the next person can start.</p>
      ${L.ext_pending ? '<p><b>Extension requested.</b> Someone is waiting, so the admin must approve it.</p>' : `<div class="row"><button id="ext">Extend 1 hour</button><button class="d" id="leave">Leave and stop my job</button></div>`}</div>` : ''}
    <div class="card"><div class="row sp"><span class="pill ok">${grace ? 'Grace period' : 'Active'}</span><span class="mu sm">Ends ${IST(L.end)} IST · extensions used ${L.extensions}</span></div>
    <div class="big" id="cd">${grace ? '0m 00s' : dur(left(L))}</div>
    ${d.key_ready || revealed ? keyBox() : '<p class="mu sm">Your API key was already shown. Ask the admin to reissue if lost.</p>'}
    ${window.Notification && Notification.permission === 'default' ? '<p class="sm"><button class="g" id="notif">Alert me in this browser when time is almost up</button></p>' : ''}<div class="row"><button class="s" id="ext2" ${L.ext_pending ? 'disabled' : ''}>${L.ext_pending ? 'Extension pending admin' : 'Request +1 hour'}</button><button class="g" id="leave2">End my slot now</button></div>
    <p class="sm">${d.can_download ? `<a href="/api/guest/${g}/archive">Download outputs (.tar.gz)</a> · ` : ''}<a href="/api/guest/${g}/calendar.ics">Add to calendar</a></p></div>
    ${jobsView(d)}${ev}`
}
const keyHtml = (k) => `<p class="sm"><b>Copy this now. It will not be shown again.</b></p><pre>${esc(k)}</pre>
  <p class="sm">Give your agent this key and the instructions at <a href="/AGENTS.md" target="_blank">${esc(location.origin)}/AGENTS.md</a>. Base URL: <code>${esc(location.origin)}</code></p><button class="s" id="cp">Copy key</button>`
const keyBox = () => `<div style="margin:.8rem 0" id="keyout">${revealed ? keyHtml(revealed) : '<button class="s" id="rev">Show my API key (shown once)</button>'}</div>`
const jobsView = (d) => `<div class="card"><h2>Jobs run by your agent</h2>${d.jobs.length ? `<div class="list">${d.jobs.map((j) => `<div><div class="t"><code>${esc(j.command.slice(0, 120))}</code><div class="mu sm">#${j.id} · ${IST(j.started)}${j.exit_code != null ? ' · exit ' + j.exit_code : ''}</div></div><span class="row"><span class="pill ${j.state === 'RUNNING' ? 'ok' : j.state === 'SUCCEEDED' ? '' : 'wn'}">${j.state}</span><button class="s" data-log="${j.id}">Log</button></span></div>`).join('')}</div><pre id="logbox" ${logOpen.id ? '' : 'hidden'}>${esc(logOpen.text)}</pre>` : '<p class="mu">Nothing yet. Your agent starts jobs through the API.</p>'}</div>`
const refreshLog = async (g) => {   // incremental: fetch only what is new, keep the last 200 KB, stay pinned to the bottom if the reader is there
  const j = await api(`/api/guest/${g}/jobs/${logOpen.id}/log?offset=${logOpen.next}`); logOpen.next = j.next; if (j.text) logOpen.text = (logOpen.text + j.text).slice(-200000)
  const box = $('#logbox'); if (box) { const end = box.scrollTop + box.clientHeight >= box.scrollHeight - 8; box.hidden = false; box.textContent = logOpen.text || '(no output yet)'; if (end) box.scrollTop = box.scrollHeight } }
const wireCopy = () => { const b = $('#cp'); if (b) b.onclick = () => navigator.clipboard.writeText(revealed).then(() => toast('Copied')) }
function wire(g, d) {
  const on = (id, fn) => { const el = $(id); if (el) el.onclick = act(fn) }
  on('#notif', async () => { await Notification.requestPermission(); toast('Alerts on') })
  on('#cancel', async () => { await api(`/api/guest/${g}/cancel`, {}); toast('Cancelled') })
  on('#ext', async () => toast({ granted: 'Extended by 1 hour', pending_admin: 'Sent to the admin for approval', max_extensions: 'No more extensions allowed' }[(await api(`/api/guest/${g}/answer`, { answer: 'extend' })).result]))
  on('#ext2', async () => toast({ granted: 'Extended by 1 hour', pending_admin: 'Sent to the admin for approval', max_extensions: 'No more extensions allowed' }[(await api(`/api/guest/${g}/answer`, { answer: 'extend' })).result]))
  on('#leave', async () => { if (confirm('Stop your running job and give up the GPU?')) await api(`/api/guest/${g}/answer`, { answer: 'leave' }) })
  on('#leave2', async () => { if (confirm('End your slot now? Running jobs will be stopped.')) await api(`/api/guest/${g}/end`, {}) })
  on('#rev', async () => { revealed = (await api(`/api/guest/${g}/reveal-key`, {})).key; $('#keyout').innerHTML = keyHtml(revealed); wireCopy() })
  wireCopy()
  document.querySelectorAll('[data-log]').forEach((b) => b.onclick = act(async () => { logOpen = { id: b.dataset.log, text: '', next: 0 }; await refreshLog(g) }))
  if (logOpen.id) refreshLog(g)
  const cd = $('#cd'); if (cd && d.lease) { const t = setInterval(() => { if (!cd.isConnected) return clearInterval(t); if (d.lease.state === 'ACTIVE') cd.textContent = dur(left(d.lease)); const gl = $('#gl'); if (gl) gl.textContent = dur(d.lease.grace_until - (Date.now() / 1000 + skew)) }, 1000) }
}

// ---------- admin ----------
async function adminPage() {
  const draw = async () => { let b
    try { b = await api('/api/admin/board') } catch (e) { if (e.status === 401) return login(); throw e }
    skew = b.now - Date.now() / 1000
    const sig = JSON.stringify(b, (k, v) => (k === 'now' || k === 'gpu' || k === 'seconds_left' || k === 'tick_age') ? 0 : v)
    if (sig === lastSig && $('#gpu')) { $('#gpu').innerHTML = gpuCard(b.gpu); return }
    lastSig = sig
    const act_ = b.leases.filter((l) => ['ACTIVE', 'GRACE'].includes(l.state)), q = b.leases.filter((l) => l.state === 'QUEUED'), past = b.leases.filter((l) => ['ENDED', 'REVOKED'].includes(l.state))
    const net = (id) => { const n = b.conns.filter((c) => c.lease_id === id); return n.length ? `<div class="mu sm">Network: ${n.slice(0, 6).map((c) => c.flagged ? `<span class="pill bd">${esc(c.ip)}:${c.port}</span>` : `${esc(c.ip)}:${c.port}`).join(', ')}${n.length > 6 ? ` +${n.length - 6} more` : ''}</div>` : '' }
    const lease = (l) => `<div><div class="t"><b>${esc(l.name)}</b> <span class="pill ${l.state === 'ACTIVE' ? 'ok' : l.state === 'GRACE' ? 'wn' : ''}">${l.state}</span>${l.ext_pending ? ' <span class="pill wn">extension requested</span>' : ''}
      <div class="mu sm">${esc(l.purpose)} · ${esc(l.email || '')}</div>${net(l.id)}<div class="mu sm">${IST(l.start)} – ${IST(l.end)} IST${l.state === 'ENDED' || l.state === 'REVOKED' ? ' · ' + esc(l.ended_reason) : ''}${l.state === 'QUEUED' && !l.claimed ? ' · waiting for the guest to open their page' : ''}</div></div>
      <span class="row">${l.ext_pending ? `<button data-ext="${l.id}:1">Approve +1h</button><button class="s" data-ext="${l.id}:0">Decline</button>` : ''}${['QUEUED', 'ACTIVE', 'GRACE'].includes(l.state) ? `<button class="s" data-adj="${l.id}:30" title="Add 30 minutes">+30m</button><button class="s" data-adj="${l.id}:-30" title="Remove 30 minutes">−30m</button><button class="s" data-reissue="${l.id}">New key</button><button class="s" data-block="${esc(l.email || '')}">Block</button><button class="d" data-end="${l.id}">End</button>` : ''}</span></div>`
    app.innerHTML = `<header><b>GPU Slot · Admin</b><span class="row"><a href="#/">Public page</a><button class="s" id="out">Sign out</button></span></header>${noticeHtml(b)}<div id="gpu">${gpuCard(b.gpu)}</div>
    <div class="card"><h2>Requests waiting (${b.pending.length})</h2>${b.pending.length ? `<div class="list">${b.pending.map((r) => `<div><div class="t"><b>${esc(r.name)}</b> <span class="mu sm">${esc(r.email)}</span><div>${esc(r.purpose)}</div><div class="mu sm">wants ${r.hours} h${r.preferred_start ? ' from ' + IST(r.preferred_start) : ''}</div></div>
      <span class="row"><input type="number" step="0.25" min="0.25" value="${r.hours}" style="width:5.5rem" id="h${r.id}" aria-label="Hours to grant"><button data-ok="${r.id}">Approve</button><button class="s" data-no="${r.id}">Deny</button></span></div>`).join('')}</div>` : '<p class="mu">Nothing waiting.</p>'}</div>
    <div class="card"><h2>Now</h2>${act_.length ? `<div class="list">${act_.map(lease).join('')}</div>` : '<p class="mu">GPU is free.</p>'}${b.jobs.length ? `<h2 style="margin-top:1rem">Running jobs</h2><div class="list">${b.jobs.map((j) => `<div><span class="t"><code>${esc(j.command.slice(0, 100))}</code> <span class="mu sm">#${j.id} lease ${j.lease_id}</span></span><button class="d" data-kill="${j.id}">Kill</button></div>`).join('')}</div>` : ''}</div>
    <div class="card"><h2>Queue (${q.length})</h2>${q.length ? `<div class="list">${q.map(lease).join('')}</div>` : '<p class="mu">Empty.</p>'}</div>
    <div class="card"><h2>Recent</h2>${past.length ? `<div class="list">${past.map(lease).join('')}</div>` : '<p class="mu">Nothing in the last 24 h.</p>'}</div>
    <div class="card"><h2>Pause and banner</h2><form id="nf" class="grid2"><label class="chk" style="grid-column:1/-1"><input type="checkbox" name="frozen" ${b.frozen ? 'checked' : ''}><span>Pause new jobs. Running jobs continue; queued ones wait.</span></label><label style="grid-column:1/-1">Banner shown on every page<input name="banner" maxlength="300" value="${esc(b.banner)}" placeholder="e.g. Maintenance tonight 11 PM IST"></label><div><button>Apply</button></div></form></div>
    <div class="card"><h2>Settings</h2><form id="sf" class="grid2">${Object.entries(b.settings).filter(([k]) => k !== 'frozen').map(([k, v]) => `<label>${esc(k.replace(/_/g, ' '))}<input name="${k}" type="number" step="any" min="${b.limits[k][0]}" max="${b.limits[k][1]}" value="${v}"></label>`).join('')}
      <div style="grid-column:1/-1"><button>Save settings</button> <span class="mu sm">${b.mail ? 'Email alerts on.' : 'Email alerts are off (set GS_SMTP_* on the server).'} ${b.totp ? '2FA on.' : '2FA off.'} ${b.push ? 'Phone alerts on.' : 'Phone alerts off (set GS_ADMIN_NTFY).'} Lease timer last ran ${b.tick_age}s ago.</span></div></form></div>
    ${b.blocked.length ? `<div class="card"><h2>Blocked emails</h2><div class="list">${b.blocked.map((x) => `<div><span>${esc(x.email)}</span><button class="s" data-unblock="${esc(x.email)}">Unblock</button></div>`).join('')}</div></div>` : ''}
    <div class="card"><div class="row sp"><h2>Audit log</h2><button class="s" id="av">Verify integrity</button></div><div class="list">${b.audit.map((a) => `<div><span>${esc(a.action)} <span class="mu">${esc(a.detail)}</span></span><span class="mu sm">${IST(a.ts)}</span></div>`).join('')}</div></div>`
    $('#out').onclick = act(async () => { await api('/api/admin/logout', {}); clearInterval(timer); login() })
    document.querySelectorAll('[data-ok]').forEach((x) => x.onclick = act(async () => { await api(`/api/admin/requests/${x.dataset.ok}/approve`, { hours: +$('#h' + x.dataset.ok).value }); draw() }))
    document.querySelectorAll('[data-no]').forEach((x) => x.onclick = act(async () => { const reason = prompt('Reason (shown to the guest)', '') ; if (reason === null) return; await api(`/api/admin/requests/${x.dataset.no}/deny`, { reason }); draw() }))
    document.querySelectorAll('[data-end]').forEach((x) => x.onclick = act(async () => { if (confirm('End this slot now? Running jobs will be stopped.')) { await api(`/api/admin/leases/${x.dataset.end}/end`, {}); draw() } }))
    document.querySelectorAll('[data-ext]').forEach((x) => x.onclick = act(async () => { const [id, a] = x.dataset.ext.split(':'); await api(`/api/admin/leases/${id}/extension`, { approve: a === '1' }); draw() }))
    document.querySelectorAll('[data-adj]').forEach((x) => x.onclick = act(async () => { const [id, m] = x.dataset.adj.split(':'); await api(`/api/admin/leases/${id}/adjust`, { minutes: +m }); draw() }))
    document.querySelectorAll('[data-reissue]').forEach((x) => x.onclick = act(async () => { if (confirm('Issue a new key? The old key stops working immediately.')) { await api(`/api/admin/leases/${x.dataset.reissue}/reissue-key`, {}); toast('New key ready. The guest can reveal it on their page.'); draw() } }))
    document.querySelectorAll('[data-block]').forEach((x) => x.onclick = act(async () => { if (confirm(`Block ${x.dataset.block}? Their live slot ends and they cannot request again.`)) { await api('/api/admin/block', { email: x.dataset.block }); draw() } }))
    document.querySelectorAll('[data-unblock]').forEach((x) => x.onclick = act(async () => { await api('/api/admin/unblock', { email: x.dataset.unblock }); draw() }))
    $('#sf').onsubmit = act(async (e) => { e.preventDefault(); const v = {}; new FormData(e.target).forEach((val, k) => v[k] = +val); await api('/api/admin/settings', { values: v }); toast('Settings saved'); draw() })
    $('#nf').onsubmit = act(async (e) => { e.preventDefault(); const f = new FormData(e.target); await api('/api/admin/notice', { frozen: f.get('frozen') === 'on', banner: f.get('banner') || '' }); toast('Applied'); draw() })
    $('#av').onclick = act(async () => { const v = await api('/api/admin/audit/verify'); v.ok ? toast(`Audit log intact (${v.entries} entries)`) : toast(`Tampering detected at entry #${v.first_bad_id}`, true) })
    document.querySelectorAll('[data-kill]').forEach((x) => x.onclick = act(async () => { if (confirm('Kill this job?')) { await api(`/api/admin/jobs/${x.dataset.kill}/kill`, {}); draw() } })) }
  const login = async () => { clearInterval(timer); const info = await api('/api/admin/login-info').catch(() => ({}))
    app.innerHTML = `<header><a href="#/">← Home</a></header><form class="card" id="lf" style="max-width:380px;margin:2rem auto;display:grid;gap:.8rem"><h2>Admin sign in</h2><label>Password<input type="password" name="p" required autocomplete="current-password" autofocus></label>${info.totp ? '<label>6-digit code<input name="code" inputmode="numeric" autocomplete="one-time-code" required></label>' : ''}<button>Sign in</button></form>`
    $('#lf').onsubmit = act(async (e) => { e.preventDefault(); const f = new FormData(e.target); await api('/api/admin/login', { password: f.get('p'), code: f.get('code') || '' }); adminPage() }) }
  await draw().catch((e) => toast(e.message, true)); if ($('#out')) timer = setInterval(() => draw().catch(() => {}), 4000)
}
