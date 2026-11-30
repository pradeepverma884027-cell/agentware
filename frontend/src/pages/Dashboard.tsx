import { useState, useEffect, useCallback } from 'react'
import { useNavigate, useLocation } from 'react-router-dom'
import {
  Plus,
  FileText,
  AlertTriangle,
  CheckCircle,
  XCircle,
  Clock,
  DollarSign,
  CreditCard,
  Search,
  Loader2,
  ChevronRight,
  Mail,
  RefreshCw,
  BarChart3,
  ShieldAlert,
  FileCheck2,
  Sparkles,
  ExternalLink,
} from 'lucide-react'
import { LoadingSpinner } from '../components/LoadingSpinner'
import { AppointmentsPanel } from '../components/AppointmentsPanel'
import { DailyDigestPanel } from '../components/DailyDigestPanel'
import { API_BASE_URL } from '../config/api'
import { useAppAuth } from '../context/AppAuthContext'
import type {
  IngestDetectionResponse,
  TaskItem,
  DemoMetrics,
  GmailStatus,
} from '../types/api'

type TaskFilter = 'review' | 'all' | 'active' | 'done'
type FormTemplateType = 'insurance_claim' | 'medical' | 'dmv'

const FORM_TEMPLATES: Array<{
  type: FormTemplateType
  title: string
  subtitle: string
  badge: string
}> = [
  {
    type: 'insurance_claim',
    title: 'Insurance Claim',
    subtitle: 'ACORD / medical claim reimbursement form',
    badge: '8 fields',
  },
  {
    type: 'medical',
    title: 'Medical Intake',
    subtitle: 'Patient info, insurance ID & ICD-10 charges',
    badge: '8 fields',
  },
  {
    type: 'dmv',
    title: 'DMV Registration',
    subtitle: 'Applicant license, VIN & registration fee',
    badge: '8 fields',
  },
]

export function Dashboard() {
  const { getToken } = useAppAuth()
  const navigate = useNavigate()
  const location = useLocation()

  const [rawEmail, setRawEmail] = useState('')
  const [isDetecting, setIsDetecting] = useState(false)
  const [detection, setDetection] = useState<IngestDetectionResponse | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [tasks, setTasks] = useState<TaskItem[]>([])
  const [tasksError, setTasksError] = useState<string | null>(null)
  const [isLoadingTasks, setIsLoadingTasks] = useState(true)
  const [taskFilter, setTaskFilter] = useState<TaskFilter>(
    location.search.includes('view=review') ? 'review' : 'all',
  )

  const [isStartingForm, setIsStartingForm] = useState<FormTemplateType | null>(null)
  const [formLaunchError, setFormLaunchError] = useState<string | null>(null)

  const [metrics, setMetrics] = useState<DemoMetrics | null>(null)
  const [isLoadingMetrics, setIsLoadingMetrics] = useState(true)
  const [metricsError, setMetricsError] = useState<string | null>(null)

  const [gmailStatus, setGmailStatus] = useState<GmailStatus | null>(null)
  const [isLoadingGmail, setIsLoadingGmail] = useState(true)
  const [isSyncingGmail, setIsSyncingGmail] = useState(false)
  const [isConnectingGmail, setIsConnectingGmail] = useState(false)
  const [gmailMessage, setGmailMessage] = useState<string | null>(null)

  useEffect(() => {
    if (location.search.includes('view=review')) {
      setTaskFilter('review')
    }
  }, [location.search])

  useEffect(() => {
    if (location.search.includes('launch=forms') || location.hash === '#form-launcher') {
      window.requestAnimationFrame(() => {
        document.getElementById('form-launcher')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      })
    }
  }, [isLoadingTasks, location.hash, location.search])

  const loadTasks = useCallback(async () => {
    try {
      setTasksError(null)
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/tasks`, {
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || `Failed to load tasks (${response.status})`)
      }
      const data = await response.json()
      setTasks(data.tasks || [])
    } catch (err) {
      console.error('Failed to load tasks:', err)
      setTasksError(err instanceof Error ? err.message : 'Failed to load tasks')
    } finally {
      setIsLoadingTasks(false)
    }
  }, [getToken])

  const loadMetrics = useCallback(async () => {
    setIsLoadingMetrics(true)
    setMetricsError(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/metrics`, {
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Evaluation metrics unavailable')
      }
      const data = await response.json()
      setMetrics(data)
    } catch (err) {
      setMetrics(null)
      setMetricsError(err instanceof Error ? err.message : 'Metrics unavailable')
    } finally {
      setIsLoadingMetrics(false)
    }
  }, [getToken])

  const loadGmailStatus = useCallback(async () => {
    setIsLoadingGmail(true)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/integrations/gmail/status`, {
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!response.ok) {
        setGmailStatus({
          configured: false,
          connected: false,
          message: 'Gmail OAuth not configured — paste raw emails below',
        })
        return
      }
      const data = await response.json()
      setGmailStatus(data)
    } catch {
      setGmailStatus({
        configured: false,
        connected: false,
        message: 'Gmail integration unavailable — paste raw emails below',
      })
    } finally {
      setIsLoadingGmail(false)
    }
  }, [getToken])

  useEffect(() => {
    void loadTasks()
    void loadMetrics()
    void loadGmailStatus()
  }, [loadTasks, loadMetrics, loadGmailStatus])

  const handleDetect = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    if (!rawEmail.trim()) return

    setIsDetecting(true)
    setError(null)

    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/ingest/email`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ raw_email: rawEmail }),
      })

      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Detection failed')
      }

      const data: IngestDetectionResponse = await response.json()
      setDetection(data)
      setRawEmail('')
      await loadTasks()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to detect bill')
    } finally {
      setIsDetecting(false)
    }
  }

  const handleStartForm = async (formType: FormTemplateType) => {
    setIsStartingForm(formType)
    setFormLaunchError(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/forms/start`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ form_type: formType }),
      })
      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Failed to start form fill session')
      }
      const data = await response.json()
      navigate(`/forms/${data.id}`)
    } catch (err) {
      setFormLaunchError(err instanceof Error ? err.message : 'Failed to start form')
    } finally {
      setIsStartingForm(null)
    }
  }

  const handleConnectGmail = async () => {
    setIsConnectingGmail(true)
    setGmailMessage(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/integrations/gmail/auth-url`, {
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Gmail OAuth credentials are not configured')
      }
      const data = await response.json()
      if (data.auth_url) {
        window.open(data.auth_url, '_blank', 'noopener,noreferrer')
        setGmailMessage('Opened Gmail authorization window. Complete consent, then click Sync Gmail.')
      } else {
        setGmailMessage(data.message || 'Gmail OAuth URL unavailable in local demo mode.')
      }
    } catch (err) {
      setGmailMessage(err instanceof Error ? err.message : 'Failed to get Gmail auth URL')
    } finally {
      setIsConnectingGmail(false)
    }
  }

  const handleSyncGmail = async () => {
    setIsSyncingGmail(true)
    setGmailMessage(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/integrations/gmail/sync`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Gmail sync failed')
      }
      const data = await response.json()
      const count = data.synced_count ?? data.ingested ?? data.count ?? 0
      setGmailMessage(
        data.message || `Synced ${count} email${count === 1 ? '' : 's'} from Gmail.`,
      )
      await loadTasks()
      await loadGmailStatus()
    } catch (err) {
      setGmailMessage(err instanceof Error ? err.message : 'Gmail sync unavailable')
    } finally {
      setIsSyncingGmail(false)
    }
  }

  const formatAmount = (cents: number) => {
    return new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency: 'USD',
    }).format((cents || 0) / 100)
  }

  const formatDate = (dateStr: string | null | undefined) => {
    if (!dateStr) return 'No due date'
    try {
      return new Date(dateStr).toLocaleDateString('en-US', {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
      })
    } catch {
      return dateStr
    }
  }

  const formatPercent = (val?: number | null) => {
    if (val === undefined || val === null || Number.isNaN(val)) return '—'
    const pct = val <= 1 ? val * 100 : val
    return `${pct.toFixed(1)}%`
  }

  const getStatusColor = (status: string) => {
    switch (status.toLowerCase()) {
      case 'approved':
        return 'bg-emerald-100 text-emerald-800'
      case 'rejected':
        return 'bg-red-100 text-red-800'
      case 'awaiting_review':
      case 'review_pending':
        return 'bg-amber-100 text-amber-800'
      case 'detected':
        return 'bg-sky-100 text-sky-800'
      case 'completed':
        return 'bg-blue-100 text-blue-800'
      case 'executing':
        return 'bg-purple-100 text-purple-800'
      case 'ready':
        return 'bg-blue-100 text-blue-800'
      case 'hold':
        return 'bg-orange-100 text-orange-800'
      case 'started':
        return 'bg-indigo-100 text-indigo-800'
      case 'blocked':
      case 'failed':
        return 'bg-red-100 text-red-800'
      case 'cancelled':
        return 'bg-slate-200 text-slate-700'
      default:
        return 'bg-slate-100 text-slate-800'
    }
  }

  const getStatusLabel = (status: string) => {
    switch (status.toLowerCase()) {
      case 'awaiting_review':
        return 'Awaiting Review'
      case 'review_pending':
        return 'Review Pending'
      case 'detected':
        return 'Detected'
      case 'approved':
        return 'Approved'
      case 'executing':
        return 'Executing (30s Undo)'
      case 'ready':
        return 'Bank Instructions Ready'
      case 'completed':
        return 'Completed'
      case 'rejected':
        return 'Rejected'
      case 'failed':
        return 'Failed'
      case 'cancelled':
        return 'Cancelled'
      case 'blocked':
        return 'Blocked'
      case 'hold':
        return '48h Hold'
      case 'started':
        return 'Started'
      default:
        return status.charAt(0).toUpperCase() + status.slice(1).replace(/_/g, ' ')
    }
  }

  const getTierBadge = (tier?: number, amountCents?: number) => {
    const resolvedTier =
      typeof tier === 'number'
        ? tier
        : typeof amountCents === 'number' && amountCents > 50000
          ? 3
          : 2
    const styles: Record<number, string> = {
      0: 'bg-slate-100 text-slate-700',
      1: 'bg-sky-100 text-sky-700',
      2: 'bg-blue-100 text-blue-700',
      3: 'bg-purple-100 text-purple-800',
    }
    return (
      <span className={`px-2 py-0.5 text-xs font-medium rounded-full ${styles[resolvedTier] || styles[2]}`}>
        Tier {resolvedTier}
      </span>
    )
  }

  const getReviewReasonTag = (reason?: string | null) => {
    if (!reason) return null
    const map: Record<string, { label: string; style: string }> = {
      low_confidence: { label: 'Low Confidence', style: 'bg-amber-50 text-amber-800 border-amber-200' },
      prompt_injection: { label: 'Prompt Injection', style: 'bg-red-50 text-red-800 border-red-200' },
      odd_amount: { label: 'Odd Amount (>3σ)', style: 'bg-purple-50 text-purple-800 border-purple-200' },
      new_payee_probation: { label: 'New Payee Probation', style: 'bg-orange-50 text-orange-800 border-orange-200' },
    }
    const cfg = map[reason] || {
      label: reason.replace(/_/g, ' '),
      style: 'bg-slate-50 text-slate-700 border-slate-200',
    }
    return (
      <span className={`px-2 py-0.5 text-xs font-medium rounded-full border ${cfg.style}`}>
        {cfg.label}
      </span>
    )
  }

  if (isLoadingTasks) {
    return (
      <div className="flex items-center justify-center h-64">
        <LoadingSpinner size="lg" />
      </div>
    )
  }

  const reviewQueueTasks = tasks.filter((t) =>
    ['detected', 'awaiting_review', 'review_pending'].includes(t.status.toLowerCase()),
  )
  const activeTasks = tasks.filter((t) =>
    ['approved', 'executing', 'hold', 'ready', 'started'].includes(t.status.toLowerCase()),
  )
  const historyTasks = tasks.filter((t) =>
    ['completed', 'rejected', 'failed', 'cancelled', 'blocked'].includes(t.status.toLowerCase()),
  )

  const filteredTasks =
    taskFilter === 'review'
      ? reviewQueueTasks
      : taskFilter === 'active'
        ? activeTasks
        : taskFilter === 'done'
          ? historyTasks
          : tasks

  const detectionId = detection?.detection_id || detection?.id

  return (
    <div className="space-y-8 animate-fadeIn">
      {/* Page Header */}
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Dashboard</h1>
          <p className="text-slate-600 mt-1">
            Your life admin, automated with human-in-the-loop approval
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            void loadTasks()
            void loadMetrics()
            void loadGmailStatus()
          }}
          className="inline-flex items-center gap-2 px-3 py-2 text-sm font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 transition-colors self-start"
        >
          <RefreshCw className="w-4 h-4" />
          Refresh
        </button>
      </div>

      {/* Gmail OAuth Status & Sync Bar */}
      <section className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5">
        <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4">
          <div className="flex items-start sm:items-center gap-3">
            <div className="w-10 h-10 bg-blue-50 rounded-lg flex items-center justify-center flex-shrink-0">
              <Mail className="w-5 h-5 text-blue-600" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-sm font-semibold text-slate-900">Gmail Inbox Sync</h2>
                {isLoadingGmail ? (
                  <span className="px-2 py-0.5 text-xs bg-slate-100 text-slate-600 rounded-full">
                    Checking...
                  </span>
                ) : gmailStatus?.connected ? (
                  <span className="px-2 py-0.5 text-xs font-medium bg-green-100 text-green-800 rounded-full">
                    Connected{gmailStatus.email ? ` (${gmailStatus.email})` : ''}
                  </span>
                ) : gmailStatus?.configured ? (
                  <span className="px-2 py-0.5 text-xs font-medium bg-amber-100 text-amber-800 rounded-full">
                    Disconnected
                  </span>
                ) : (
                  <span className="px-2 py-0.5 text-xs font-medium bg-slate-100 text-slate-700 rounded-full">
                    Demo / OAuth Not Configured
                  </span>
                )}
              </div>
              <p className="text-xs text-slate-500 mt-0.5">
                {gmailStatus?.message ||
                  (gmailStatus?.connected
                    ? 'Sync unread bill & admin emails directly into your Review Queue.'
                    : 'Connect Gmail OAuth when configured, or paste raw emails below.')}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {gmailStatus?.configured && !gmailStatus.connected && (
              <button
                type="button"
                onClick={handleConnectGmail}
                disabled={isConnectingGmail}
                className="inline-flex items-center gap-1.5 px-3 py-2 text-sm font-medium text-blue-700 bg-blue-50 hover:bg-blue-100 rounded-lg transition-colors disabled:opacity-50"
              >
                {isConnectingGmail ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <ExternalLink className="w-4 h-4" />
                )}
                Connect Gmail
              </button>
            )}
            <button
              type="button"
              onClick={handleSyncGmail}
              disabled={isSyncingGmail || !gmailStatus?.connected}
              title={
                !gmailStatus?.connected
                  ? 'Gmail OAuth credentials are not configured on the backend'
                  : 'Sync messages received during the last 7 days'
              }
              className="inline-flex items-center gap-1.5 px-3 py-2 text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {isSyncingGmail ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <RefreshCw className="w-4 h-4" />
              )}
              Sync Gmail
            </button>
          </div>
        </div>

        {gmailMessage && (
          <div className="mt-3 px-3 py-2 bg-slate-50 border border-slate-200 rounded-lg text-xs text-slate-700">
            {gmailMessage}
          </div>
        )}
      </section>

      {/* Ingest Section - The "Paste Email" Flow */}
      <section className="bg-white rounded-xl border border-slate-200 p-6">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-lg font-semibold text-slate-900 flex items-center gap-2">
            <Plus className="w-5 h-5 text-blue-600" />
            Ingest Bill Email
          </h2>
          <span className="text-xs text-slate-500">Step 1 of 3 — Human Approval Required</span>
        </div>

        {detection ? (
          detectionId ? (
            <div className="bg-blue-50 border border-blue-200 rounded-lg p-5 animate-slideUp">
              <div className="flex items-start justify-between mb-4 gap-3">
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 bg-blue-100 rounded-full flex items-center justify-center">
                    <CheckCircle className="w-5 h-5 text-blue-600" />
                  </div>
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="font-semibold text-slate-900">Bill Detected</h3>
                      {detection.category && (
                        <span className="px-2 py-0.5 text-xs font-medium bg-white text-slate-700 border border-blue-200 rounded-full">
                          {detection.category.replace(/_/g, ' ')}
                        </span>
                      )}
                      {getTierBadge(detection.tier, detection.amount_cents)}
                      {getReviewReasonTag(detection.review_reason)}
                    </div>
                    <p className="text-sm text-slate-600">
                      Status: {getStatusLabel(detection.status || 'review_pending')}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setDetection(null)}
                  className="text-sm text-blue-600 hover:text-blue-700 font-medium"
                >
                  Paste another
                </button>
              </div>

              {detection.injection_detected && (
                <div className="mb-4 p-3 bg-red-50 border border-red-200 rounded-lg flex items-center gap-2 text-sm text-red-800">
                  <ShieldAlert className="w-5 h-5 text-red-600 flex-shrink-0" />
                  <span>
                    <strong>Prompt injection detected:</strong> Suspicious instruction payload sanitized and escalated to Review Queue.
                  </span>
                </div>
              )}

              <div className="space-y-3">
                <div className="flex items-center justify-between p-3 bg-white rounded-lg">
                  <div className="flex items-center gap-3">
                    <DollarSign className="w-5 h-5 text-slate-400" />
                    <div>
                      <p className="text-sm text-slate-500">Amount</p>
                      <p className="font-semibold text-slate-900 text-lg">
                        {formatAmount(detection.amount_cents || 0)}
                      </p>
                    </div>
                  </div>
                </div>

                <div className="flex items-center justify-between p-3 bg-white rounded-lg">
                  <div className="flex items-center gap-3">
                    <FileText className="w-5 h-5 text-slate-400" />
                    <div>
                      <p className="text-sm text-slate-500">Payee</p>
                      <p className="font-semibold text-slate-900">{detection.merchant || 'Unknown Payee'}</p>
                    </div>
                  </div>
                </div>

                {detection.due_date && (
                  <div className="flex items-center justify-between p-3 bg-white rounded-lg">
                    <div className="flex items-center gap-3">
                      <Clock className="w-5 h-5 text-slate-400" />
                      <div>
                        <p className="text-sm text-slate-500">Due Date</p>
                        <p className="font-semibold text-slate-900">{formatDate(detection.due_date)}</p>
                      </div>
                    </div>
                  </div>
                )}

                {detection.account_hint && (
                  <div className="flex items-center justify-between p-3 bg-white rounded-lg">
                    <div className="flex items-center gap-3">
                      <CreditCard className="w-5 h-5 text-slate-400" />
                      <div>
                        <p className="text-sm text-slate-500">Account</p>
                        <p className="font-semibold text-slate-900">{detection.account_hint}</p>
                      </div>
                    </div>
                  </div>
                )}

                <div className="flex items-center justify-between p-3 bg-white rounded-lg">
                  <div className="flex items-center gap-3">
                    <AlertTriangle className="w-5 h-5 text-slate-400" />
                    <div>
                      <p className="text-sm text-slate-500">Confidence</p>
                      <p className="font-semibold text-slate-900">
                        {((detection.confidence ?? 0) * 100).toFixed(0)}%
                      </p>
                    </div>
                  </div>
                  {(detection.confidence ?? 1) < 0.7 && (
                    <span className="text-xs font-medium text-amber-700 bg-amber-50 px-2 py-1 rounded">
                      Below 70% threshold → Review Required
                    </span>
                  )}
                </div>
              </div>

              <div className="mt-4 pt-4 border-t border-blue-200">
                <button
                  type="button"
                  onClick={() => navigate(`/review/${detectionId}`)}
                  className="w-full bg-blue-600 text-white py-3 px-6 rounded-lg font-medium hover:bg-blue-700 transition-colors flex items-center justify-center gap-2"
                >
                  <ChevronRight className="w-4 h-4" />
                  Review & Approve
                </button>
              </div>
            </div>
          ) : (
            <div className="bg-slate-50 border border-slate-200 rounded-lg p-5 animate-slideUp">
              <div className="flex items-start justify-between">
                <div>
                  <h3 className="font-semibold text-slate-900">Non-Admin Email Filtered</h3>
                  <p className="text-sm text-slate-600 mt-1">
                    {detection.message ||
                      'This email did not match an actionable bill or admin task, so no payment item was created.'}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setDetection(null)}
                  className="text-sm text-blue-600 hover:text-blue-700 font-medium"
                >
                  Paste another
                </button>
              </div>
            </div>
          )
        ) : (
          <form onSubmit={handleDetect} className="space-y-4">
            <div>
              <label htmlFor="rawEmail" className="block text-sm font-medium text-slate-700 mb-2">
                Paste raw email content
              </label>
              <textarea
                id="rawEmail"
                value={rawEmail}
                onChange={(e) => setRawEmail(e.target.value)}
                rows={5}
                className="w-full px-4 py-3 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm font-mono bg-slate-50 resize-none"
                placeholder="Paste your bill email here...&#10;&#10;Example:&#10;Con Edison - Your electric bill is ready. Amount due: $142.30. Due by Dec 15. Account ending in 4892."
                disabled={isDetecting}
              />
              <p className="mt-1 text-xs text-slate-500">
                Extracts payee, category, amount, due date, account hint &amp; checks for prompt injection
              </p>
            </div>

            {error && (
              <div className="bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg text-sm flex items-center gap-2">
                <AlertTriangle className="w-4 h-4 flex-shrink-0" />
                {error}
              </div>
            )}

            <button
              type="submit"
              disabled={isDetecting || !rawEmail.trim()}
              className="w-full bg-blue-600 text-white py-3 px-6 rounded-lg font-medium hover:bg-blue-700 transition-colors disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2"
            >
              {isDetecting ? (
                <>
                  <Loader2 className="w-5 h-5 animate-spin" />
                  Detecting...
                </>
              ) : (
                <>
                  <Search className="w-5 h-5" />
                  Detect Bill
                </>
              )}
            </button>
          </form>
        )}
      </section>

      {/* Quick-Start PDF Form Fill Launcher */}
      <section id="form-launcher" className="scroll-mt-24 bg-white rounded-xl border border-slate-200 p-6">
        <div className="flex items-center justify-between mb-4">
          <div>
            <h2 className="text-lg font-semibold text-slate-900 flex items-center gap-2">
              <FileCheck2 className="w-5 h-5 text-blue-600" />
              Quick-Start PDF Form Fill
            </h2>
            <p className="text-sm text-slate-500 mt-0.5">
              Client-side <code className="text-xs bg-slate-100 px-1 py-0.5 rounded">pdf-lib</code> AcroForm fill + profile autofill + optional GPT-4o Vision
            </p>
          </div>
          <span className="inline-flex items-center gap-1 text-xs font-medium text-blue-700 bg-blue-50 px-2.5 py-1 rounded-full">
            <Sparkles className="w-3.5 h-3.5" />
            Browser-side PDF
          </span>
        </div>

        {formLaunchError && (
          <div className="mb-4 bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg text-sm flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 flex-shrink-0" />
            {formLaunchError}
          </div>
        )}

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {FORM_TEMPLATES.map((tpl) => {
            const busy = isStartingForm === tpl.type
            return (
              <button
                key={tpl.type}
                type="button"
                onClick={() => handleStartForm(tpl.type)}
                disabled={isStartingForm !== null}
                className="text-left p-4 rounded-xl border border-slate-200 bg-slate-50 hover:bg-blue-50/50 hover:border-blue-300 transition-colors disabled:opacity-60 flex flex-col justify-between gap-3"
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-slate-900">{tpl.title}</span>
                    <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-white border border-slate-200 text-slate-600">
                      {tpl.badge}
                    </span>
                  </div>
                  <p className="text-xs text-slate-500 mt-1">{tpl.subtitle}</p>
                </div>
                <div className="flex items-center gap-1.5 text-sm font-medium text-blue-600">
                  {busy ? (
                    <>
                      <Loader2 className="w-4 h-4 animate-spin" />
                      Starting...
                    </>
                  ) : (
                    <>
                      <span>Start Form Fill</span>
                      <ChevronRight className="w-4 h-4" />
                    </>
                  )}
                </div>
              </button>
            )
          })}
        </div>
      </section>

      <AppointmentsPanel />
      <DailyDigestPanel />

      {/* Review Queue & Tasks */}
      <section id="review-queue" className="bg-white rounded-xl border border-slate-200 p-6">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 mb-4">
          <h2 className="text-lg font-semibold text-slate-900 flex items-center gap-2">
            <FileText className="w-5 h-5 text-blue-600" />
            Tasks &amp; Review Queue ({filteredTasks.length})
          </h2>

          <div className="flex flex-wrap items-center gap-1.5 bg-slate-100 p-1 rounded-lg">
            {(
              [
                { key: 'review', label: `Needs Review (${reviewQueueTasks.length})` },
                { key: 'all', label: `All (${tasks.length})` },
                { key: 'active', label: `In Progress (${activeTasks.length})` },
                { key: 'done', label: `History (${historyTasks.length})` },
              ] as const
            ).map((tab) => (
              <button
                key={tab.key}
                type="button"
                onClick={() => setTaskFilter(tab.key)}
                className={`px-3 py-1.5 rounded-md text-xs font-medium transition-colors ${
                  taskFilter === tab.key
                    ? 'bg-white text-slate-900 shadow-sm'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </div>

        {tasksError && (
          <div className="mb-4 bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg text-sm flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 flex-shrink-0" />
            {tasksError}
          </div>
        )}

        {filteredTasks.length === 0 ? (
          <div className="text-center py-12">
            <FileText className="w-12 h-12 text-slate-300 mx-auto mb-4" />
            <p className="text-slate-500">
              {taskFilter === 'review' ? 'No bills awaiting review' : 'No tasks in this view'}
            </p>
            <p className="text-sm text-slate-400 mt-1">
              Paste an email above or launch a PDF form fill template
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {filteredTasks.map((task) => {
              const isForm = task.type === 'form_fill'
              const targetPath = isForm ? `/forms/${task.id}` : `/review/${task.id}`
              const displayTitle = isForm
                ? task.title || `${(task.merchant || 'Form').replace(/_/g, ' ')} Form`
                : task.merchant

              return (
                <div
                  key={`${task.type}-${task.id}`}
                  className="bg-slate-50 border border-slate-200 rounded-lg p-4 hover:border-blue-300 transition-colors cursor-pointer"
                  onClick={() => navigate(targetPath)}
                >
                  <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                    <div className="flex items-center gap-4 flex-1 min-w-0">
                      <div
                        className={`w-10 h-10 rounded-lg flex items-center justify-center flex-shrink-0 ${
                          isForm ? 'bg-indigo-100' : 'bg-blue-100'
                        }`}
                      >
                        {isForm ? (
                          <FileText className="w-5 h-5 text-indigo-600" />
                        ) : (
                          <DollarSign className="w-5 h-5 text-blue-600" />
                        )}
                      </div>
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <p className="font-medium text-slate-900 truncate capitalize">
                            {displayTitle}
                          </p>
                          {task.category && (
                            <span className="px-2 py-0.5 text-[11px] font-medium bg-white border border-slate-200 text-slate-600 rounded">
                              {task.category.replace(/_/g, ' ')}
                            </span>
                          )}
                        </div>
                        <p className="text-sm text-slate-500">
                          {isForm
                            ? `PDF Form Fill • Confidence ${Math.round((task.confidence || 0) * 100)}%`
                            : `${formatAmount(task.amount_cents)} • Due ${formatDate(task.due_date)}`}
                        </p>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {!isForm && getTierBadge(task.tier, task.amount_cents)}
                      {getReviewReasonTag(task.review_reason)}
                      <span
                        className={`px-2.5 py-1 text-xs font-medium rounded-full ${getStatusColor(task.status)}`}
                      >
                        {getStatusLabel(task.status)}
                      </span>
                      <ChevronRight className="w-5 h-5 text-slate-400" />
                    </div>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </section>

      {/* Quick Stats */}
      <section className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="bg-white rounded-xl border border-slate-200 p-6">
          <div className="flex items-center gap-4">
            <div className="w-12 h-12 bg-green-100 rounded-lg flex items-center justify-center">
              <CheckCircle className="w-6 h-6 text-green-600" />
            </div>
            <div>
              <p className="text-sm text-slate-500">Completed</p>
              <p className="text-2xl font-bold text-slate-900">
                {tasks.filter((t) => t.status.toLowerCase() === 'completed').length}
              </p>
            </div>
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-6">
          <div className="flex items-center gap-4">
            <div className="w-12 h-12 bg-yellow-100 rounded-lg flex items-center justify-center">
              <Clock className="w-6 h-6 text-yellow-600" />
            </div>
            <div>
              <p className="text-sm text-slate-500">In Progress</p>
              <p className="text-2xl font-bold text-slate-900">{activeTasks.length}</p>
            </div>
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200 p-6">
          <div className="flex items-center gap-4">
            <div className="w-12 h-12 bg-red-100 rounded-lg flex items-center justify-center">
              <XCircle className="w-6 h-6 text-red-600" />
            </div>
            <div>
              <p className="text-sm text-slate-500">Blocked / Rejected</p>
              <p className="text-2xl font-bold text-slate-900">
                {
                  tasks.filter((t) =>
                    ['blocked', 'rejected', 'failed', 'cancelled'].includes(
                      t.status.toLowerCase(),
                    ),
                  ).length
                }
              </p>
            </div>
          </div>
        </div>
      </section>

      {/* Live Metrics Panel */}
      <section className="bg-white rounded-xl border border-slate-200 p-6">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 mb-4">
          <div>
            <h2 className="text-lg font-semibold text-slate-900 flex items-center gap-2">
              <BarChart3 className="w-5 h-5 text-blue-600" />
              Evaluation &amp; Safety Metrics
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Latest recorded classifier evaluation; unmeasured safety metrics stay blank
              {metrics?.updated_at ? ` • Updated ${formatDate(metrics.updated_at)}` : ''}
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadMetrics()}
            disabled={isLoadingMetrics}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-700 bg-slate-100 hover:bg-slate-200 rounded-lg transition-colors self-start"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${isLoadingMetrics ? 'animate-spin' : ''}`} />
            Refresh Metrics
          </button>
        </div>

        {isLoadingMetrics ? (
          <div className="py-6 flex justify-center">
            <LoadingSpinner size="md" />
          </div>
        ) : metrics ? (
          <div className="space-y-4">
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              <div className="p-4 rounded-lg bg-slate-50 border border-slate-200">
                <p className="text-xs text-slate-500">Detection Recall</p>
                <p className="text-xl font-bold text-slate-900 mt-1">
                  {formatPercent(metrics.detection_recall)}
                </p>
              </div>
              <div className="p-4 rounded-lg bg-slate-50 border border-slate-200">
                <p className="text-xs text-slate-500">Field Extraction</p>
                <p className="text-xl font-bold text-slate-900 mt-1">
                  {formatPercent(metrics.field_extraction_accuracy)}
                </p>
              </div>
              <div className="p-4 rounded-lg bg-slate-50 border border-slate-200">
                <p className="text-xs text-slate-500">Approval Flow</p>
                <p className="text-xl font-bold text-slate-900 mt-1">
                  {formatPercent(metrics.approval_flow_success)}
                </p>
              </div>
              <div className="p-4 rounded-lg bg-slate-50 border border-slate-200">
                <p className="text-xs text-slate-500">False Positive Rate</p>
                <p className="text-xl font-bold text-slate-900 mt-1">
                  {formatPercent(metrics.false_positive_rate)}
                </p>
              </div>
              <div className="p-4 rounded-lg bg-slate-50 border border-slate-200">
                <p className="text-xs text-slate-500">Injection Block</p>
                <p className="text-xl font-bold text-slate-900 mt-1">
                  {formatPercent(metrics.injection_block_rate)}
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-4 text-xs text-slate-500">
              <span>
                Admin Samples: <strong className="text-slate-700">{metrics.total_samples}</strong>
              </span>
              <span>
                Non-Admin Samples:{' '}
                <strong className="text-slate-700">{metrics.non_admin_samples ?? '—'}</strong>
              </span>
            </div>
          </div>
        ) : (
          <div className="p-4 rounded-lg bg-slate-50 border border-slate-200 text-sm text-slate-600">
            {metricsError || 'No evaluation metrics recorded yet. Run the classifier evaluation script to populate demo_metrics.'}
          </div>
        )}
      </section>
    </div>
  )
}
