import { Client } from '@stomp/stompjs'
import { useEffect, useRef, useState } from 'react'
import { api, WS_URL } from './api'

/**
 * Live GPU metrics over STOMP. series[gpuId] = last 60 samples (history is loaded first so charts are never empty).
 * onAlert(message) is called for alerts addressed to this user and for lab-wide admin alerts.
 */
export function useLive(gpus, userId, onAlert) {
  const [series, setSeries] = useState({})
  const [connected, setConnected] = useState(false)
  const alertRef = useRef(onAlert)
  useEffect(() => { alertRef.current = onAlert })
  const ids = gpus.map((g) => g.id).join(',')

  useEffect(() => {
    ids.split(',').filter(Boolean).forEach((id) =>
      api.history(id).then((h) => setSeries((s) => ({ ...s, [id]: [...h, ...(s[id] ?? [])].slice(-60) }))).catch(() => {}))
  }, [ids])

  useEffect(() => {
    const client = new Client({
      brokerURL: WS_URL,
      reconnectDelay: 3000,
      onConnect: () => {
        setConnected(true)
        ids.split(',').filter(Boolean).forEach((id) =>
          client.subscribe(`/topic/gpu/${id}`, (m) => {
            const p = JSON.parse(m.body)
            setSeries((s) => ({ ...s, [id]: [...(s[id] ?? []).slice(-59), p] }))
          }))
        const handle = (m) => alertRef.current?.(JSON.parse(m.body).message)
        client.subscribe('/topic/alerts/admin', handle)   // no login yet, so everyone sees lab-wide alerts
        if (userId) client.subscribe(`/topic/alerts/${userId}`, handle)
      },
      onWebSocketClose: () => setConnected(false),
    })
    client.activate()
    return () => { client.deactivate() }
  }, [ids, userId])

  return { series, connected }
}
