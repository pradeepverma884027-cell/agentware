import { useCallback, useEffect, useState } from 'react'
import { BellRing, Loader2, RefreshCw, Send } from 'lucide-react'
import { API_BASE_URL } from '../config/api'
import { useAppAuth } from '../context/AppAuthContext'

interface DigestPreview {
  generated_at: string
  pending_count: number
  pending_bills: Array<{ merchant: string; amount_cents: number; due_date: string | null }>
  appointment_drafts: Array<{ id: string; title: string; starts_at: string }>
}

export function DailyDigestPanel() {
  const { getToken } = useAppAuth()
  const [digest, setDigest] = useState<DigestPreview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)

  const load = useCallback(async () => {
    setError(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/notifications/digest`, { headers: { Authorization: `Bearer ${token}` } })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.detail || 'Could not load digest preview')
      setDigest(data)
    } catch (err) { setError(err instanceof Error ? err.message : 'Could not load digest preview') }
  }, [getToken])

  useEffect(() => { void load() }, [load])

  const send = async () => {
    setBusy(true); setError(null); setMessage(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/notifications/digest/send`, { method: 'POST', headers: { Authorization: `Bearer ${token}` } })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.detail || 'Digest email could not be sent')
      setMessage(`Digest sent to ${data.recipient}`)
    } catch (err) { setError(err instanceof Error ? err.message : 'Digest email could not be sent') }
    finally { setBusy(false) }
  }

  return <section className="bg-white rounded-xl border border-slate-200 p-6 space-y-4">
    <div className="flex items-start justify-between gap-3"><div className="flex gap-3"><BellRing className="mt-1 h-5 w-5 text-blue-600"/><div><h2 className="text-lg font-semibold text-slate-900">Daily digest</h2><p className="text-sm text-slate-500">Preview bills needing review and appointment drafts. Email delivery runs daily when SendGrid is configured.</p></div></div><button type="button" onClick={() => void load()} className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-3 py-2 text-sm"><RefreshCw className="h-4 w-4"/>Refresh</button></div>
    {digest && <div className="rounded-lg bg-slate-50 p-4 text-sm"><p><strong>{digest.pending_count}</strong> bill{digest.pending_count === 1 ? '' : 's'} awaiting review · <strong>{digest.appointment_drafts.length}</strong> appointment draft{digest.appointment_drafts.length === 1 ? '' : 's'}</p>{(digest.pending_bills.length > 0 || digest.appointment_drafts.length > 0) && <ul className="mt-2 list-inside list-disc text-slate-600">{digest.pending_bills.map((bill, index) => <li key={`b${index}`}>{bill.merchant} · ${(bill.amount_cents / 100).toFixed(2)} · due {bill.due_date || 'date not provided'}</li>)}{digest.appointment_drafts.map(item => <li key={item.id}>{item.title} · {new Date(item.starts_at).toLocaleString()}</li>)}</ul>}</div>}
    {(error || message) && <p role="status" className={`text-sm ${error ? 'text-red-700' : 'text-emerald-700'}`}>{error || message}</p>}
    <button type="button" onClick={() => void send()} disabled={busy} className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-60">{busy ? <Loader2 className="h-4 w-4 animate-spin"/> : <Send className="h-4 w-4"/>}Send digest now</button>
  </section>
}
