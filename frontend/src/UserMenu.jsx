import { useRef } from 'react'

/** "Signed in as" menu. There is no login yet, so this just switches which user the app acts as. */
export default function UserMenu({ users, userId, onPick, onAdd }) {
  const ref = useRef(null)
  const me = users.find((u) => u.id === userId)
  const close = () => { if (ref.current) ref.current.open = false }

  return (
    <details className="usermenu" ref={ref}>
      <summary aria-label="Switch user">
        <span className="avatar">{me ? me.username[0].toUpperCase() : '?'}</span>
        <span className="uname">{me ? me.username : 'Pick a user'}</span>
        <span aria-hidden="true">▾</span>
      </summary>
      <div className="menu">
        <p className="muted">Acting as (no login yet)</p>
        {users.map((u) => (
          <button key={u.id} className={u.id === userId ? 'on' : ''} onClick={() => { onPick(u.id); close() }}>
            <span className="avatar sm">{u.username[0].toUpperCase()}</span>{u.username}{u.id === userId && <span aria-hidden="true"> ✓</span>}
          </button>
        ))}
        <form onSubmit={(e) => { e.preventDefault(); const f = e.target; const v = f.name.value.trim(); if (v) { onAdd(v); f.reset(); close() } }}>
          <input name="name" placeholder="Add a person…" aria-label="New username" maxLength={40} />
          <button className="secondary">Add</button>
        </form>
      </div>
    </details>
  )
}
