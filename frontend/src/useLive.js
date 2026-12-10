import { Client } from '@stomp/stompjs'
import { useEffect, useState } from 'react'
import { WS_URL } from './api'

/** Subscribes to live GPU metrics and alerts over STOMP. series[gpuId] = last 60 samples. */
export function useLive(gpus, userId) {
  const [series, setSeries] = useState({})
  const [alerts, setAlerts] = useState([])
  const [connected, setConnected] = useState(false)
  const ids = gpus.map((g) => g.id).join(',')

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
        const onAlert = (m) => setAlerts((a) => [{ ...JSON.parse(m.body), id: crypto.randomUUID() }, ...a].slice(0, 20))
        client.subscribe('/topic/alerts/admin', onAlert)   // no login yet, so everyone sees lab-wide alerts
        if (userId) client.subscribe(`/topic/alerts/${userId}`, onAlert)
      },
      onWebSocketClose: () => setConnected(false),
    })
    client.activate()
    return () => { client.deactivate() }
  }, [ids, userId])

  return { series, alerts, connected, dismiss: (id) => setAlerts((a) => a.filter((x) => x.id !== id)) }
}
