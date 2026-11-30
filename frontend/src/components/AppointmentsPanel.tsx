import { useCallback, useEffect, useState } from 'react'
import { CalendarDays, Check, Download, Loader2, Plus, SkipForward, X } from 'lucide-react'
import { API_BASE_URL } from '../config/api'
import { useAppAuth } from '../context/AppAuthContext'

interface AppointmentDraft {
  id: string
  title: string
  provider?: string | null
  location?: string | null
  starts_at: string
  notes?: string | null
  status: 'draft' | 'scheduled' | 'skipped'
}

export function AppointmentsPanel() {
  const { getToken } = useAppAuth()
  const [items, setItems] = useState<AppointmentDraft[]>([])
  const [form, setForm] = useState({ title: '', provider: '', location: '', starts_at: '', notes: '' })
  const [appointmentEmail, setAppointmentEmail] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/appointments`, { headers: { Authorization: `Bearer ${token}` } })
      if (!response.ok) throw new Error('Could not load appointment drafts')
      setItems((await response.json()).appointments || [])
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load appointments')
    }
  }, [getToken])

  useEffect(() => { void load() }, [load])

  const createDraft = async (event: React.FormEvent) => {
    event.preventDefault()
    setBusy(true); setError(null); setMessage(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/appointments`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ ...form, starts_at: new Date(form.starts_at).toISOString() }),
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.detail || 'Could not save appointment draft')
      setForm({ title: '', provider: '', location: '', starts_at: '', notes: '' })
      setMessage('Appointment saved as a draft. Confirm it to add it to your calendar.')
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save appointment draft')
    } finally { setBusy(false) }
  }

  const downloadCalendar = async (item: AppointmentDraft) => {
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/appointments/${item.id}/calendar.ics`, { headers: { Authorization: `Bearer ${token}` } })
      if (!response.ok) throw new Error('Could not download calendar file')
      const url = URL.createObjectURL(await response.blob())
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = `${item.id}.ics`
      anchor.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 2000)
    } catch (err) { setError(err instanceof Error ? err.message : 'Could not download calendar file') }
  }

  const extractFromEmail = async () => {
    setBusy(true); setError(null); setMessage(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/appointments/from-email`, {
        method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ raw_email: appointmentEmail }),
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.detail || 'Could not extract an appointment draft')
      setAppointmentEmail('')
      setMessage('Appointment details were extracted into a draft. Review the time and details before confirming.')
      await load()
    } catch (err) { setError(err instanceof Error ? err.message : 'Could not extract an appointment draft') }
    finally { setBusy(false) }
  }

  const decide = async (item: AppointmentDraft, action: 'confirm' | 'skip') => {
    setBusy(true); setError(null); setMessage(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/appointments/${item.id}/${action}`, {
        method: 'POST', headers: { Authorization: `Bearer ${token}` },
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.detail || 'Could not update appointment')
      if (action === 'confirm') {
        const calendar = await fetch(`${API_BASE_URL}/appointments/${item.id}/calendar.ics`, { headers: { Authorization: `Bearer ${token}` } })
        if (calendar.ok) {
          const anchor = document.createElement('a')
          anchor.href = URL.createObjectURL(await calendar.blob())
          anchor.download = `${item.id}.ics`
          anchor.click()
          window.setTimeout(() => URL.revokeObjectURL(anchor.href), 2000)
        }
        setMessage('Appointment confirmed. Calendar file downloaded.')
      } else setMessage('Appointment skipped.')
      await load()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update appointment')
    } finally { setBusy(false) }
  }

  return <section className="bg-white rounded-xl border border-slate-200 p-6 space-y-5">
    <div className="flex items-center gap-2"><CalendarDays className="w-5 h-5 text-blue-600"/><div><h2 className="text-lg font-semibold text-slate-900">Appointments &amp; drafts</h2><p className="text-sm text-slate-500">Save an appointment as a draft, then confirm or skip it. Confirmation downloads a calendar file.</p></div></div>
    <form onSubmit={createDraft} className="grid grid-cols-1 md:grid-cols-2 gap-3">
      <input aria-label="Appointment title" required maxLength={255} className="rounded-lg border border-slate-300 px-3 py-2" placeholder="Appointment (e.g. Dentist)" value={form.title} onChange={e => setForm({...form,title:e.target.value})}/>
      <input aria-label="Provider" className="rounded-lg border border-slate-300 px-3 py-2" placeholder="Provider" value={form.provider} onChange={e => setForm({...form,provider:e.target.value})}/>
      <input aria-label="Location" className="rounded-lg border border-slate-300 px-3 py-2" placeholder="Location" value={form.location} onChange={e => setForm({...form,location:e.target.value})}/>
      <input aria-label="Appointment date and time" required type="datetime-local" className="rounded-lg border border-slate-300 px-3 py-2" value={form.starts_at} onChange={e => setForm({...form,starts_at:e.target.value})}/>
      <textarea aria-label="Appointment notes" className="rounded-lg border border-slate-300 px-3 py-2 md:col-span-2" placeholder="Notes" value={form.notes} onChange={e => setForm({...form,notes:e.target.value})}/>
      <button disabled={busy} className="md:col-span-2 justify-self-start inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-white disabled:opacity-60">{busy ? <Loader2 className="w-4 h-4 animate-spin"/> : <Plus className="w-4 h-4"/>} Save draft</button>
    </form>
    <details className="rounded-lg border border-slate-200 p-4"><summary className="cursor-pointer text-sm font-medium text-slate-800">Extract an appointment from an email</summary><p className="my-2 text-xs text-slate-500">This lightweight extractor needs a clear date and time. Check the draft before confirming it.</p><textarea aria-label="Appointment email" value={appointmentEmail} onChange={e => setAppointmentEmail(e.target.value)} rows={3} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" placeholder="Paste appointment confirmation email..."/><button type="button" disabled={busy || !appointmentEmail.trim()} onClick={() => void extractFromEmail()} className="mt-2 inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:opacity-50"><CalendarDays className="h-4 w-4"/>Extract draft</button></details>
    {(error || message) && <div role="status" className={`rounded-lg px-3 py-2 text-sm ${error ? 'bg-red-50 text-red-700' : 'bg-green-50 text-green-700'}`}>{error || message}</div>}
    {items.length > 0 && <div className="space-y-2">{items.map(item => <div key={item.id} className="flex flex-col gap-3 rounded-lg border border-slate-200 bg-slate-50 p-4 sm:flex-row sm:items-center sm:justify-between"><div><p className="font-medium text-slate-900">{item.title}{item.provider ? ` · ${item.provider}` : ''}</p><p className="text-sm text-slate-600">{new Date(item.starts_at).toLocaleString()}{item.location ? ` · ${item.location}` : ''}</p><span className="text-xs uppercase tracking-wide text-slate-500">{item.status}</span></div>{item.status === 'draft' ? <div className="flex gap-2"><button type="button" disabled={busy} onClick={() => void decide(item,'confirm')} className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-3 py-2 text-sm text-white disabled:opacity-60"><Check className="w-4 h-4"/>Confirm</button><button type="button" disabled={busy} onClick={() => void decide(item,'skip')} className="inline-flex items-center gap-1 rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-700 disabled:opacity-60"><SkipForward className="w-4 h-4"/>Skip</button></div> : item.status === 'scheduled' ? <button type="button" className="inline-flex items-center gap-1 text-sm text-blue-700" onClick={() => void downloadCalendar(item)}><Download className="w-4 h-4"/>Calendar file</button> : <X className="w-4 h-4 text-slate-400"/>}</div>)}</div>}
  </section>
}
