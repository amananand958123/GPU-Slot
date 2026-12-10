import { useEffect, useState } from 'react'

/** Two-step cancel: the first click asks "Sure?", the second does it. Resets after 4 s. */
export default function CancelButton({ onConfirm }) {
  const [armed, setArmed] = useState(false)
  useEffect(() => {
    if (!armed) return
    const t = setTimeout(() => setArmed(false), 4000)
    return () => clearTimeout(t)
  }, [armed])

  return armed
    ? <button className="danger" onClick={onConfirm}>Yes, cancel it</button>
    : <button className="ghost" onClick={() => setArmed(true)}>Cancel</button>
}
