import { useState, useEffect, useCallback } from 'react'
import { useParams, useNavigate, Link } from 'react-router-dom'
import {
  ChevronLeft,
  CheckCircle,
  XCircle,
  AlertTriangle,
  Shield,
  CreditCard,
  DollarSign,
  Clock,
  Loader2,
  Ban,
  RotateCcw,
  Info,
  Lock,
  ShieldAlert,
  Fingerprint,
} from 'lucide-react'
import { LoadingSpinner } from '../components/LoadingSpinner'
import { API_BASE_URL } from '../config/api'
import { useAppAuth } from '../context/AppAuthContext'
import type { DetectionDetail, PaymentIntent, PlaidAccount } from '../types/api'
import { requestPasskeyAssertion } from '../lib/webauthn'

interface BlockedErrorState {
  type: 'cap' | 'duplicate'
  detail: string
  cap_type?: string
  original_payment?: Record<string, unknown>
}

function parseExpiryMs(ts: string): number {
  const trimmed = ts.trim().replace(/^(\d{4}-\d{2}-\d{2})\s+/, '$1T')
  const hasTimezone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(trimmed)
  return Date.parse(hasTimezone ? trimmed : `${trimmed}Z`)
}

async function toIdempotencyKey(seed: string): Promise<string> {
  const bytes = new TextEncoder().encode(seed)
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')
}

export function Review() {
  const { taskId } = useParams<{ taskId: string }>()
  const { getToken } = useAppAuth()
  const navigate = useNavigate()

  const [detection, setDetection] = useState<DetectionDetail | null>(null)
  const [paymentIntent, setPaymentIntent] = useState<PaymentIntent | null>(null)
  const [accounts, setAccounts] = useState<PlaidAccount[]>([])
  const [selectedAccountId, setSelectedAccountId] = useState<string>('')
  const [selectedTier, setSelectedTier] = useState<number>(3)
  const [idempotencyKey, setIdempotencyKey] = useState<string>(() => crypto.randomUUID())
  const [perTxCapCents, setPerTxCapCents] = useState<number>(50000)
  const [pinConfigured, setPinConfigured] = useState(false)
  const [passkeyCount, setPasskeyCount] = useState(0)
  const [editPayee, setEditPayee] = useState('')
  const [editAmount, setEditAmount] = useState('')
  const [editDueDate, setEditDueDate] = useState('')
  const [isSavingEdits, setIsSavingEdits] = useState(false)

  const [isLoading, setIsLoading] = useState(true)
  const [isApproving, setIsApproving] = useState(false)
  const [isExecuting, setIsExecuting] = useState(false)
  const [isCancelling, setIsCancelling] = useState(false)
  const [isFinalizing, setIsFinalizing] = useState(false)
  const [isTestingDuplicate, setIsTestingDuplicate] = useState(false)

  const [error, setError] = useState<string | null>(null)
  const [blockedError, setBlockedError] = useState<BlockedErrorState | null>(null)
  const [success, setSuccess] = useState<string | null>(null)
  const [showBiometric, setShowBiometric] = useState(false)
  const [undoSecondsLeft, setUndoSecondsLeft] = useState<number | null>(null)

  const computeSecondsLeft = (intent: PaymentIntent | null): number | null => {
    if (!intent || intent.status?.toUpperCase() !== 'EXECUTING') return null
    if (typeof intent.undo_seconds_remaining === 'number') {
      return Math.max(0, Math.ceil(intent.undo_seconds_remaining))
    }
    if (intent.undo_expires_at) {
      const diffMs = parseExpiryMs(intent.undo_expires_at) - Date.now()
      return Number.isNaN(diffMs) ? 30 : Math.max(0, Math.ceil(diffMs / 1000))
    }
    return 30
  }

  const loadData = useCallback(async () => {
    if (!taskId) return

    try {
      const token = await getToken()
      const headers = { Authorization: `Bearer ${token}` }

      const [detResponse, accResponse, prefResponse] = await Promise.all([
        fetch(`${API_BASE_URL}/detections/${taskId}`, { headers }),
        fetch(`${API_BASE_URL}/accounts`, { headers }),
        fetch(`${API_BASE_URL}/preferences`, { headers }).catch(() => null),
      ])
      const pinResponse = await fetch(`${API_BASE_URL}/me/pin/status`, { headers }).catch(() => null)
      if (pinResponse?.ok) setPinConfigured(Boolean((await pinResponse.json()).configured))
      const passkeyResponse = await fetch(`${API_BASE_URL}/me/webauthn/credentials`, { headers }).catch(() => null)
      if (passkeyResponse?.ok) setPasskeyCount(((await passkeyResponse.json()).credentials || []).length)

      let effectivePerTxCap = 50000
      if (prefResponse && prefResponse.ok) {
        const prefData = await prefResponse.json()
        if (typeof prefData.per_transaction_cap === 'number') {
          effectivePerTxCap = prefData.per_transaction_cap
          setPerTxCapCents(effectivePerTxCap)
        }
      }

      if (detResponse.ok) {
        const detData: DetectionDetail = await detResponse.json()
        const normalizedId = detData.id || detData.detection_id || taskId
        setDetection({ ...detData, id: normalizedId, detection_id: normalizedId })
        setEditPayee(detData.merchant)
        setEditAmount((detData.amount_cents / 100).toFixed(2))
        setEditDueDate(detData.due_date || '')

        setSelectedTier(3)

        if (detData.account_id) {
          setSelectedAccountId(detData.account_id)
        }
        if (detData.payment_intent) {
          setPaymentIntent(detData.payment_intent)
          if (detData.payment_intent.idempotency_key) {
            setIdempotencyKey(detData.payment_intent.idempotency_key)
          }
          setUndoSecondsLeft(computeSecondsLeft(detData.payment_intent))
        }
      } else if (detResponse.status !== 404) {
        const err = await detResponse.json().catch(() => ({}))
        setError(err.detail || `Failed to load detection (${detResponse.status})`)
      }

      if (accResponse.ok) {
        const accData = await accResponse.json()
        const list: PlaidAccount[] = accData.accounts || []
        setAccounts(list)
        if (list.length > 0) {
          setSelectedAccountId((prev) => prev || list[0].id)
        }
      }
    } catch (err) {
      console.error('Failed to load review data:', err)
      setError('Failed to load review data')
    } finally {
      setIsLoading(false)
    }
  }, [taskId, getToken])

  useEffect(() => {
    void loadData()
  }, [loadData])

  // Live 30-second undo countdown
  useEffect(() => {
    if (!paymentIntent || paymentIntent.status?.toUpperCase() !== 'EXECUTING') {
      return
    }

    setUndoSecondsLeft(computeSecondsLeft(paymentIntent))

    const timer = window.setInterval(() => {
      if (paymentIntent.undo_expires_at) {
        const diffMs = parseExpiryMs(paymentIntent.undo_expires_at) - Date.now()
        const remaining = Number.isNaN(diffMs) ? 0 : Math.max(0, Math.ceil(diffMs / 1000))
        setUndoSecondsLeft(remaining)
      } else {
        setUndoSecondsLeft((prev) => (prev !== null ? Math.max(0, prev - 1) : 0))
      }
    }, 1000)

    return () => window.clearInterval(timer)
  }, [paymentIntent])

  const getDetectionId = () => detection?.id || detection?.detection_id || taskId || ''

  const handleApprove = async () => {
    if (!detection || !selectedAccountId) return

    setIsApproving(true)
    setError(null)
    setSuccess(null)
    setBlockedError(null)

    const detId = getDetectionId()

    try {
      const token = await getToken()
      const currentStatus = detection.status.toLowerCase()

      // Step 1: Explicit human approval (never auto-approve)
      if (['awaiting_review', 'review_pending', 'classified', 'detected'].includes(currentStatus)) {
        const approvalResponse = await fetch(`${API_BASE_URL}/approvals/${detId}`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({
            action: 'approve',
            tier_confirmed: selectedTier,
          }),
        })

        if (!approvalResponse.ok) {
          const err = await approvalResponse.json().catch(() => ({}))
          throw new Error(err.detail || 'Approval failed')
        }

        setDetection((prev) => (prev ? { ...prev, status: 'approved', tier: selectedTier } : prev))
      }

      // Step 2: Create payment intent (idempotency + safety cap checks)
      const keyToUse = /^[a-f0-9]{64}$/i.test(idempotencyKey)
        ? idempotencyKey
        : await toIdempotencyKey(`${getDetectionId()}:${idempotencyKey || crypto.randomUUID()}`)
      setIdempotencyKey(keyToUse)

      const intentResponse = await fetch(`${API_BASE_URL}/payments/intent`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          detection_id: detId,
          account_id: selectedAccountId,
          idempotency_key: keyToUse,
        }),
      })

      if (intentResponse.status === 403) {
        const err = await intentResponse.json().catch(() => ({}))
        setBlockedError({
          type: 'cap',
          detail: err.detail || 'Payment blocked by spending cap',
          cap_type: err.cap_type || 'per_transaction',
        })
        return
      }

      if (intentResponse.status === 409) {
        const err = await intentResponse.json().catch(() => ({}))
        setBlockedError({
          type: 'duplicate',
          detail: err.detail || 'Duplicate payment blocked by idempotency check',
          original_payment: err.original_payment,
        })
        return
      }

      if (!intentResponse.ok) {
        const err = await intentResponse.json().catch(() => ({}))
        throw new Error(err.detail || 'Failed to create payment intent')
      }

      const data: PaymentIntent = await intentResponse.json()
      setPaymentIntent(data)
      if (data.idempotency_key) {
        setIdempotencyKey(data.idempotency_key)
      }

      const effectiveTier = 3
      if (data.status === 'HOLD') {
        setSuccess('Approved as Tier 3. This new payee is held for the required 48-hour probation period.')
      } else if (effectiveTier >= 3) {
        setSuccess('Approval recorded. A 6-digit PIN is required before the 30-second undo window.')
        setShowBiometric(true)
      } else {
        setSuccess('Approval recorded and payment intent queued. Click Execute Payment to start the 30s undo window.')
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Approval failed')
    } finally {
      setIsApproving(false)
    }
  }

  const executePayment = async (authorization: Record<string, unknown>) => {
    if (!paymentIntent) return
    setShowBiometric(false)
    setIsExecuting(true)
    setError(null)
    setBlockedError(null)

    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/payments/${paymentIntent.id}/execute`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(authorization),
      })

      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Execution failed')
      }

      const data = await response.json()
      const updatedIntent: PaymentIntent = {
        ...paymentIntent,
        ...data,
        status: data.status || 'EXECUTING',
      }
      setPaymentIntent(updatedIntent)
      setUndoSecondsLeft(computeSecondsLeft(updatedIntent))

      if (updatedIntent.status.toUpperCase() === 'EXECUTING') {
        setSuccess('Payment executing — 30-second undo window active. Cancel now if needed.')
      } else {
        setSuccess('Payment state updated and recorded in the audit trail.')
      }
      await loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Execution failed')
    } finally {
      setIsExecuting(false)
    }
  }

  const handleExecuteWithPin = async () => {
    if (!pinConfigured) {
      setError('Set an approval PIN or register a passkey in Settings before continuing.')
      setShowBiometric(false)
      return
    }
    const pin = window.prompt('Enter your 6-digit approval PIN')
    if (!pin) return
    if (!/^\d{6}$/.test(pin)) {
      setError('PIN must be exactly 6 digits.')
      return
    }
    await executePayment({ pin })
  }

  const handleExecuteWithPasskey = async () => {
    try {
      const token = await getToken()
      const passkey_assertion = await requestPasskeyAssertion(API_BASE_URL, token)
      await executePayment({ passkey_assertion })
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Passkey approval failed')
    }
  }

  const handleCancelPayment = async () => {
    if (!paymentIntent) return
    setIsCancelling(true)
    setError(null)
    setSuccess(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/payments/${paymentIntent.id}/cancel`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Cancel failed — undo window may have expired')
      }
      const data = await response.json()
      setPaymentIntent((prev) => (prev ? { ...prev, ...data, status: data.status || 'CANCELLED' } : prev))
      setUndoSecondsLeft(null)
      setSuccess('Payment cancelled within the 30-second undo window.')
      await loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to cancel payment')
    } finally {
      setIsCancelling(false)
    }
  }

  const handleFinalizePayment = async () => {
    if (!paymentIntent) return
    setIsFinalizing(true)
    setError(null)
    setSuccess(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/payments/${paymentIntent.id}/finalize`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Failed to finalize payment')
      }
      const data = await response.json()
      setPaymentIntent((prev) => (prev ? { ...prev, ...data, status: data.status || 'COMPLETED' } : prev))
      setUndoSecondsLeft(null)
      setSuccess('Payment instructions are ready. Complete bill pay through your bank; no funds were moved by this app.')
      await loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to finalize payment')
    } finally {
      setIsFinalizing(false)
    }
  }

  const handleReleaseHold = async () => {
    if (!paymentIntent) return
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/payments/${paymentIntent.id}/release`, {
        method: 'POST', headers: { Authorization: `Bearer ${token}` },
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.detail || 'Payment hold could not be released')
      setPaymentIntent((prev) => prev ? { ...prev, ...data } : prev)
      setSuccess('Probation period ended. Payment is ready for Tier 3 PIN approval.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Payment hold could not be released')
    }
  }

  const handleConfirmPaid = async () => {
    if (!paymentIntent || !window.confirm('Confirm that you completed this payment in your bank?')) return
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/payments/${paymentIntent.id}/confirm`, {
        method: 'POST', headers: { Authorization: `Bearer ${token}` },
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.detail || 'Could not record payment confirmation')
      setPaymentIntent((prev) => prev ? { ...prev, ...data } : prev)
      setSuccess('Your bank payment confirmation was recorded in the audit log.')
      await loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not record payment confirmation')
    }
  }

  const copyPaymentInstructions = async () => {
    if (!detection || !paymentIntent) return
    const account = accounts.find((item) => item.id === paymentIntent.account_id)
    const memo = `Life Admin ${paymentIntent.id}`
    const instructions = `Payee: ${detection.merchant}\nAmount: ${formatAmount(paymentIntent.amount_cents)}\nDue date: ${detection.due_date || 'Not provided'}\nFrom: ${account?.name || 'Selected funding source'} •••• ${account?.mask || ''}\nMemo: ${memo}`
    try {
      await navigator.clipboard.writeText(instructions)
      setSuccess('Payment instructions copied. Paste them into your bank bill-pay page.')
    } catch {
      setError(instructions)
    }
  }

  const handleTestDuplicate = async () => {
    if (!detection || !selectedAccountId) return
    setIsTestingDuplicate(true)
    setError(null)
    setBlockedError(null)

    const detId = getDetectionId()
    const keyToReplay = paymentIntent?.idempotency_key || idempotencyKey

    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/payments/intent`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          detection_id: detId,
          account_id: selectedAccountId,
          idempotency_key: keyToReplay,
        }),
      })

      if (response.status === 409) {
        const err = await response.json().catch(() => ({}))
        setBlockedError({
          type: 'duplicate',
          detail: err.detail || 'Duplicate payment blocked by idempotency check',
          original_payment: err.original_payment,
        })
        return
      }

      if (response.status === 403) {
        const err = await response.json().catch(() => ({}))
        setBlockedError({
          type: 'cap',
          detail: err.detail || 'Payment blocked by spending cap',
          cap_type: err.cap_type || 'per_transaction',
        })
        return
      }

      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Unexpected response testing duplicate block')
      }

      setSuccess('Intent request succeeded.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to test duplicate block')
    } finally {
      setIsTestingDuplicate(false)
    }
  }

  const handleReject = async () => {
    if (!detection) return
    setError(null)
    setSuccess(null)
    const detId = getDetectionId()

    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/approvals/${detId}`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ action: 'reject' }),
      })

      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Rejection failed')
      }

      setDetection((prev) => (prev ? { ...prev, status: 'rejected' } : prev))
      setSuccess('Payment rejected and logged to audit chain')
      await loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Rejection failed')
    }
  }

  const saveDetectionEdits = async () => {
    if (!detection) return
    setIsSavingEdits(true)
    setError(null)
    setSuccess(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/detections/${getDetectionId()}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ merchant: editPayee, amount_cents: Math.round(Number(editAmount) * 100), due_date: editDueDate || null }),
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.detail || 'Bill changes could not be saved')
      setDetection((prev) => prev ? { ...prev, ...data } : prev)
      setSuccess('Edited bill details saved and recorded in the audit log. Review the safety checks again before approving.')
      await loadData()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Bill changes could not be saved')
    } finally { setIsSavingEdits(false) }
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
        month: 'long',
        day: 'numeric',
        year: 'numeric',
      })
    } catch {
      return dateStr
    }
  }

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-64">
        <LoadingSpinner size="lg" />
      </div>
    )
  }

  if (!detection) {
    return (
      <div className="text-center py-12">
        <AlertTriangle className="w-12 h-12 text-slate-300 mx-auto mb-4" />
        <p className="text-slate-500">Detection not found</p>
        <button
          type="button"
          onClick={() => navigate('/')}
          className="mt-4 text-blue-600 hover:text-blue-700 font-medium"
        >
          Back to Dashboard
        </button>
      </div>
    )
  }

  const safety = detection.safety_checks
  const withinPerTxCap = safety ? safety.within_per_tx_cap : detection.amount_cents <= perTxCapCents
  const withinDailyCap = safety ? safety.within_daily_cap : true
  const isOddAmount = Boolean(safety?.is_odd_amount)
  const isNewPayeeProbation = Boolean(safety?.is_new_payee_probation)
  const payeeCount = safety?.payee_payment_count ?? 0
  const injectionDetected = Boolean(safety?.injection_detected || detection.review_reason === 'prompt_injection')
  const isLowConfidence = Boolean(safety?.low_confidence ?? detection.confidence < 0.7)
  const holdUntil = detection.hold_until || paymentIntent?.hold_until

  const mustEscalateTier3 = true
  const detStatus = detection.status.toLowerCase()
  const intentStatus = paymentIntent?.status?.toUpperCase() || ''

  const canReviewOrCreateIntent =
    !['rejected', 'completed', 'cancelled', 'failed', 'hold'].includes(detStatus) &&
    !['EXECUTING', 'COMPLETED', 'CANCELLED', 'QUEUED', 'READY', 'HOLD', 'FAILED', 'BLOCKED'].includes(intentStatus)

  return (
    <div className="max-w-2xl mx-auto space-y-6 animate-fadeIn">
      {/* Header */}
      <div className="flex items-center gap-4">
        <button
          type="button"
          onClick={() => navigate('/')}
          className="p-2 rounded-lg text-slate-500 hover:bg-slate-100 hover:text-slate-700 transition-colors"
          aria-label="Back to dashboard"
        >
          <ChevronLeft className="w-5 h-5" />
        </button>
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Review Payment</h1>
          <p className="text-slate-600">Verify extracted fields, safety checks &amp; confirmation tier</p>
        </div>
      </div>

      {/* Detection Card */}
      <div className="bg-white rounded-xl border border-slate-200 p-6">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-6">
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-semibold text-slate-900">Bill Details</h2>
            {detection.category && (
              <span className="px-2.5 py-0.5 text-xs font-medium bg-slate-100 text-slate-700 rounded-full">
                {detection.category.replace(/_/g, ' ')}
              </span>
            )}
          </div>
          <span
            className={`px-3 py-1 text-xs font-medium rounded-full ${
              selectedTier >= 3
                ? 'bg-purple-50 text-purple-700 border border-purple-200'
                : 'bg-blue-50 text-blue-700 border border-blue-200'
            }`}
          >
            Tier 3 — Payment execution
          </span>
        </div>

        <div className="space-y-4">
          <div className="flex items-center justify-between gap-4 p-4 bg-slate-50 rounded-lg">
            <div className="flex items-center gap-4">
              <div className="w-12 h-12 bg-blue-100 rounded-lg flex items-center justify-center">
                <DollarSign className="w-6 h-6 text-blue-600" />
              </div>
              <div>
                <p className="text-sm text-slate-500">Amount</p>
                <p className="text-2xl font-bold text-slate-900">{formatAmount(detection.amount_cents)}</p>
              </div>
            </div>
            <span className="px-2.5 py-1 text-xs font-medium rounded-full bg-white border border-slate-200 text-slate-700 capitalize">
              Status: {detection.status.replace(/_/g, ' ')}
            </span>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="p-4 bg-slate-50 rounded-lg">
              <p className="text-sm text-slate-500">Payee</p>
              <p className="font-semibold text-slate-900">{detection.merchant}</p>
            </div>

            <div className="p-4 bg-slate-50 rounded-lg">
              <p className="text-sm text-slate-500">Due Date</p>
              <p className="font-semibold text-slate-900">{formatDate(detection.due_date)}</p>
            </div>
          </div>

          {detection.account_hint && (
            <div className="p-4 bg-slate-50 rounded-lg">
              <p className="text-sm text-slate-500">Account Hint</p>
              <p className="font-semibold text-slate-900">{detection.account_hint}</p>
            </div>
          )}

          <div className="p-4 bg-slate-50 rounded-lg flex items-center justify-between">
            <div className="flex items-center gap-3">
              <Shield className="w-5 h-5 text-slate-400" />
              <div>
                <p className="text-sm text-slate-500">Detection Confidence</p>
                <p className="font-semibold text-slate-900">{(detection.confidence * 100).toFixed(0)}%</p>
              </div>
            </div>
            {detection.review_reason && (
              <span className="px-2.5 py-1 text-xs font-medium rounded-full bg-amber-100 text-amber-800">
                Review reason: {detection.review_reason.replace(/_/g, ' ')}
              </span>
            )}
          </div>
        </div>
      </div>

      {['awaiting_review', 'review_pending'].includes(detStatus) && (
        <section className="bg-white rounded-xl border border-slate-200 p-6 space-y-4">
          <h2 className="text-lg font-semibold text-slate-900">Edit extracted bill details</h2>
          <p className="text-sm text-slate-500">Correct the payee, amount, or due date before approval. Changes are audited, and payment caps still apply.</p>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <label className="text-sm text-slate-700">Payee<input value={editPayee} onChange={e => setEditPayee(e.target.value)} maxLength={128} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2"/></label>
            <label className="text-sm text-slate-700">Amount (USD)<input type="number" min="0.01" max="500" step="0.01" value={editAmount} onChange={e => setEditAmount(e.target.value)} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2"/></label>
            <label className="text-sm text-slate-700">Due date<input type="date" value={editDueDate} onChange={e => setEditDueDate(e.target.value)} className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2"/></label>
          </div>
          <button type="button" disabled={isSavingEdits || !editPayee.trim() || !Number.isFinite(Number(editAmount)) || Number(editAmount) <= 0 || Number(editAmount) > 500} onClick={() => void saveDetectionEdits()} className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 disabled:opacity-50">{isSavingEdits ? <Loader2 className="w-4 h-4 animate-spin"/> : <CheckCircle className="w-4 h-4"/>}Save edits</button>
        </section>
      )}

      {/* Tier 0–3 Confirmation Selector */}
      <div className="bg-white rounded-xl border border-slate-200 p-6">
        <div className="flex items-center justify-between mb-3">
          <h2 className="text-lg font-semibold text-slate-900 flex items-center gap-2">
            <Lock className="w-5 h-5 text-blue-600" />
            Confirmation Tier (0–3)
          </h2>
          {mustEscalateTier3 && (
            <span className="px-2.5 py-1 text-xs font-medium bg-purple-100 text-purple-800 rounded-full">
              Tier 3 Escalated
            </span>
          )}
        </div>
        <p className="text-xs text-slate-500 mb-4">
          Human-in-the-loop control — no payment is ever auto-approved.
        </p>
        <div className="rounded-lg border-2 border-purple-200 bg-purple-50 p-4">
          <p className="font-semibold text-purple-900">Tier 3 — Payment execution</p>
          <p className="text-sm text-purple-800 mt-1">Every payment requires explicit approval and a PIN. No payment is auto-approved.</p>
        </div>
      </div>

      {/* Funding Source Selection */}
      <div className="bg-white rounded-xl border border-slate-200 p-6">
        <h2 className="text-lg font-semibold text-slate-900 mb-4 flex items-center gap-2">
          <CreditCard className="w-5 h-5 text-blue-600" />
          Funding Source
        </h2>

        <div className="space-y-2">
          {accounts.map((account) => (
            <label
              key={account.id}
              className={`flex items-center gap-4 p-4 rounded-lg border-2 cursor-pointer transition-colors ${
                selectedAccountId === account.id
                  ? 'border-blue-500 bg-blue-50'
                  : 'border-slate-200 hover:border-slate-300'
              }`}
            >
              <input
                type="radio"
                name="funding"
                value={account.id}
                checked={selectedAccountId === account.id}
                onChange={() => setSelectedAccountId(account.id)}
                disabled={!canReviewOrCreateIntent}
                className="w-4 h-4 text-blue-600 border-slate-300 focus:ring-2 focus:ring-blue-500"
              />
              <div className="w-10 h-10 bg-slate-100 rounded-lg flex items-center justify-center">
                <CreditCard className="w-5 h-5 text-slate-600" />
              </div>
              <div className="flex-1">
                <p className="font-medium text-slate-900">{account.name}</p>
                <p className="text-sm text-slate-500">Ending in {account.mask}</p>
              </div>
              <div className="text-right">
                <p className="font-medium text-slate-900">
                  ${parseFloat(account.balance_current || '0').toLocaleString('en-US', { minimumFractionDigits: 2 })}
                </p>
                <p className="text-xs text-slate-500">Available</p>
              </div>
            </label>
          ))}

          {accounts.length === 0 && (
            <div className="text-center py-8 text-slate-500">
              <CreditCard className="w-12 h-12 text-slate-300 mx-auto mb-2" />
              <p>No linked accounts found</p>
              <Link to="/settings" className="text-sm text-blue-600 hover:underline">
                Connect or add a funding account in Settings
              </Link>
            </div>
          )}
        </div>
      </div>

      {/* Dynamic Safety Checks */}
      <div className="bg-white rounded-xl border border-slate-200 p-6">
        <h2 className="text-lg font-semibold text-slate-900 mb-4 flex items-center gap-2">
          <Shield className="w-5 h-5 text-blue-600" />
          Safety Checks (PRD Section 6)
        </h2>

        <div className="space-y-2.5">
          {/* Per-transaction cap */}
          <div
            className={`flex items-center gap-3 p-3 rounded-lg ${
              withinPerTxCap ? 'bg-green-50 text-green-900' : 'bg-red-50 text-red-900'
            }`}
          >
            {withinPerTxCap ? (
              <CheckCircle className="w-5 h-5 text-green-600 flex-shrink-0" />
            ) : (
              <Ban className="w-5 h-5 text-red-600 flex-shrink-0" />
            )}
            <span className="text-sm">
              {withinPerTxCap
                ? `Amount ${formatAmount(detection.amount_cents)} is within ${formatAmount(perTxCapCents)} per-transaction cap`
                : `Amount ${formatAmount(detection.amount_cents)} exceeds ${formatAmount(perTxCapCents)} per-transaction cap (will be blocked)`}
            </span>
          </div>

          {/* Rolling 24h daily cap */}
          <div
            className={`flex items-center gap-3 p-3 rounded-lg ${
              withinDailyCap ? 'bg-green-50 text-green-900' : 'bg-red-50 text-red-900'
            }`}
          >
            {withinDailyCap ? (
              <CheckCircle className="w-5 h-5 text-green-600 flex-shrink-0" />
            ) : (
              <Ban className="w-5 h-5 text-red-600 flex-shrink-0" />
            )}
            <span className="text-sm">
              {withinDailyCap
                ? 'Within rolling 24-hour daily spending cap'
                : 'Exceeds rolling 24-hour daily spending cap'}
            </span>
          </div>

          {/* Odd amount > 3 sigma */}
          <div
            className={`flex items-center gap-3 p-3 rounded-lg ${
              isOddAmount ? 'bg-amber-50 text-amber-900' : 'bg-green-50 text-green-900'
            }`}
          >
            {isOddAmount ? (
              <AlertTriangle className="w-5 h-5 text-amber-600 flex-shrink-0" />
            ) : (
              <CheckCircle className="w-5 h-5 text-green-600 flex-shrink-0" />
            )}
            <span className="text-sm">
              {isOddAmount
                ? 'Odd amount detected (> 3σ above payee history) — escalated to Tier 3'
                : 'Amount consistent with payee payment history'}
            </span>
          </div>

          {/* New payee probation */}
          <div
            className={`flex items-center gap-3 p-3 rounded-lg ${
              isNewPayeeProbation ? 'bg-amber-50 text-amber-900' : 'bg-green-50 text-green-900'
            }`}
          >
            {isNewPayeeProbation ? (
              <Clock className="w-5 h-5 text-amber-600 flex-shrink-0" />
            ) : (
              <CheckCircle className="w-5 h-5 text-green-600 flex-shrink-0" />
            )}
            <div className="text-sm">
              <p>
                {isNewPayeeProbation
                  ? `New payee probation (${payeeCount}/3 prior payments) — Tier 3 + 48h hold applies`
                  : `Established payee (${payeeCount} prior completed payments)`}
              </p>
              {holdUntil && (
                <p className="text-xs opacity-80 mt-0.5">Hold until: {formatDate(holdUntil)}</p>
              )}
            </div>
          </div>

          {/* Prompt injection */}
          {injectionDetected && (
            <div className="flex items-center gap-3 p-3 rounded-lg bg-red-50 text-red-900">
              <ShieldAlert className="w-5 h-5 text-red-600 flex-shrink-0" />
              <span className="text-sm">
                Prompt injection attempt detected and sanitized — manual review required
              </span>
            </div>
          )}

          {/* Low confidence */}
          {isLowConfidence && (
            <div className="flex items-center gap-3 p-3 rounded-lg bg-amber-50 text-amber-900">
              <Info className="w-5 h-5 text-amber-600 flex-shrink-0" />
              <span className="text-sm">
                Classifier confidence {(detection.confidence * 100).toFixed(0)}% is below 70% threshold
              </span>
            </div>
          )}

          {/* Idempotency key preview */}
          <div className="flex items-center gap-3 p-3 bg-slate-50 rounded-lg text-slate-700">
            <Info className="w-5 h-5 text-slate-500 flex-shrink-0" />
            <span className="text-xs font-mono break-all">
              Idempotency Key: {paymentIntent?.idempotency_key || idempotencyKey}
            </span>
          </div>
        </div>
      </div>

      {/* 403 BLOCKED_CAP Banner */}
      {blockedError?.type === 'cap' && (
        <div className="bg-red-50 border-2 border-red-300 rounded-xl p-5 animate-slideUp">
          <div className="flex items-start gap-3">
            <Ban className="w-6 h-6 text-red-600 flex-shrink-0 mt-0.5" />
            <div className="flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="font-semibold text-red-900">Payment Blocked by Spending Cap</h3>
                <span className="px-2 py-0.5 text-xs font-mono bg-red-100 text-red-800 rounded">
                  403 BLOCKED_CAP ({blockedError.cap_type || 'per_transaction'})
                </span>
              </div>
              <p className="text-sm text-red-800 mt-1">{blockedError.detail}</p>
              <div className="mt-3 flex flex-wrap gap-3">
                <Link
                  to="/settings"
                  className="text-sm font-medium text-red-900 underline hover:text-red-700"
                >
                  Adjust Spending Caps in Settings →
                </Link>
                <Link
                  to="/audit"
                  className="text-sm font-medium text-red-900 underline hover:text-red-700"
                >
                  View BLOCK_CAP in Audit Log →
                </Link>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 409 BLOCKED_DUPLICATE Banner */}
      {blockedError?.type === 'duplicate' && (
        <div className="bg-orange-50 border-2 border-orange-300 rounded-xl p-5 animate-slideUp">
          <div className="flex items-start gap-3">
            <AlertTriangle className="w-6 h-6 text-orange-600 flex-shrink-0 mt-0.5" />
            <div className="flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="font-semibold text-orange-900">Duplicate Payment Blocked (Idempotency)</h3>
                <span className="px-2 py-0.5 text-xs font-mono bg-orange-100 text-orange-800 rounded">
                  409 BLOCKED_DUPLICATE
                </span>
              </div>
              <p className="text-sm text-orange-800 mt-1">{blockedError.detail}</p>
              {blockedError.original_payment && (
                <div className="mt-3 p-3 bg-white rounded-lg border border-orange-200 text-xs text-slate-700 space-y-1">
                  <p className="font-semibold text-slate-900">Original Payment Record:</p>
                  {typeof blockedError.original_payment.id === 'string' && (
                    <p>
                      ID: <code className="font-mono">{blockedError.original_payment.id}</code>
                    </p>
                  )}
                  {typeof blockedError.original_payment.status === 'string' && (
                    <p>Status: {blockedError.original_payment.status}</p>
                  )}
                  {typeof blockedError.original_payment.amount_cents === 'number' && (
                    <p>Amount: {formatAmount(blockedError.original_payment.amount_cents)}</p>
                  )}
                </div>
              )}
              <div className="mt-3">
                <Link
                  to="/audit"
                  className="text-sm font-medium text-orange-900 underline hover:text-orange-700"
                >
                  Inspect BLOCK_DUPLICATE in Audit Log →
                </Link>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Error / Success Messages */}
      {error && (
        <div className="bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg flex items-center gap-2 animate-slideUp">
          <AlertTriangle className="w-5 h-5 flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {success && (
        <div className="bg-green-50 border border-green-200 text-green-700 px-4 py-3 rounded-lg flex items-center gap-2 animate-slideUp">
          <CheckCircle className="w-5 h-5 flex-shrink-0" />
          <span>{success}</span>
        </div>
      )}

      {/* Biometric / Tier 3 Confirmation Modal */}
      {showBiometric && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 animate-fadeIn">
          <div className="bg-white rounded-xl p-8 max-w-md w-full mx-4 text-center animate-slideUp">
            <div className="w-20 h-20 bg-blue-100 rounded-full flex items-center justify-center mx-auto mb-4">
              <Lock className="w-10 h-10 text-blue-600" />
            </div>
            <h3 className="text-xl font-semibold text-slate-900 mb-2">Tier 3 Verification</h3>
            <p className="text-slate-600 mb-2">
              Confirm payment of <strong>{formatAmount(detection.amount_cents)}</strong> to{' '}
              <strong>{detection.merchant}</strong>
            </p>
            <p className="text-xs text-slate-500 mb-6">
              {passkeyCount > 0 && window.isSecureContext
                ? 'Verify with your device passkey or use your 6-digit approval PIN.'
                : 'Verify with your 6-digit approval PIN. You can also register a passkey in Settings on localhost or HTTPS.'}
            </p>
            {!pinConfigured && passkeyCount === 0 && (
              <Link to="/settings" onClick={() => setShowBiometric(false)} className="block text-sm text-blue-700 underline mb-4">Open Settings to set a PIN or register a passkey</Link>
            )}
            <div className="space-y-3">
              {passkeyCount > 0 && window.isSecureContext && (
              <button
                type="button"
                onClick={() => void handleExecuteWithPasskey()}
                disabled={isExecuting}
                className="w-full bg-blue-600 text-white py-3 px-6 rounded-lg font-medium hover:bg-blue-700 transition-colors disabled:opacity-50 flex items-center justify-center gap-2"
              >
                <Fingerprint className="w-5 h-5" />Confirm with Passkey
              </button>
              )}
              {pinConfigured && <button
                type="button"
                onClick={() => void handleExecuteWithPin()}
                disabled={isExecuting}
                className="w-full bg-slate-900 text-white py-3 px-6 rounded-lg font-medium hover:bg-slate-800 transition-colors disabled:opacity-50 flex items-center justify-center gap-2"
              >
                {isExecuting ? <Loader2 className="w-5 h-5 animate-spin" /> : <Lock className="w-5 h-5" />}
                {isExecuting ? 'Executing...' : 'Confirm with PIN (30s Undo)'}
              </button>}
              <button
                type="button"
                onClick={() => setShowBiometric(false)}
                disabled={isExecuting}
                className="w-full text-slate-600 hover:text-slate-700 font-medium py-1"
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Review Action Buttons (Approve / Reject) */}
      {canReviewOrCreateIntent && !showBiometric && !isExecuting && (
        <div className="flex gap-4">
          <button
            type="button"
            onClick={handleReject}
            disabled={isApproving}
            className="flex-1 border-2 border-slate-300 text-slate-700 py-3 px-6 rounded-lg font-medium hover:bg-slate-50 hover:border-slate-400 transition-colors flex items-center justify-center gap-2 disabled:opacity-50"
          >
            <XCircle className="w-5 h-5" />
            Reject
          </button>
          <button
            type="button"
            onClick={handleApprove}
            disabled={isApproving || !selectedAccountId}
            className="flex-1 bg-blue-600 text-white py-3 px-6 rounded-lg font-medium hover:bg-blue-700 transition-colors disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2"
          >
            {isApproving ? (
              <>
                <Loader2 className="w-5 h-5 animate-spin" />
                Approving...
              </>
            ) : (
              <>
                <CheckCircle className="w-5 h-5" />
                {detStatus === 'approved' ? 'Create Payment Intent' : 'Approve & Queue Payment'}
              </>
            )}
          </button>
        </div>
      )}

      {/* Queued Payment Intent Ready to Execute */}
      {paymentIntent && intentStatus === 'QUEUED' && (
        <div className="bg-blue-50 border border-blue-200 rounded-xl p-6 space-y-4 animate-slideUp">
          <div className="flex items-center justify-between gap-4">
            <div>
              <h3 className="font-semibold text-slate-900">Payment Intent Queued</h3>
              <p className="text-sm text-slate-600">
                Execute to open the 30-second undo window before finalizing.
              </p>
            </div>
            <span className="px-2.5 py-1 text-xs font-medium bg-blue-100 text-blue-800 rounded-full">
              QUEUED
            </span>
          </div>

          <div className="flex flex-wrap gap-3">
            <button
              type="button"
              onClick={() =>
                Math.max(selectedTier, paymentIntent.tier ?? 0) >= 3
                  ? setShowBiometric(true)
                  : void handleExecuteWithPin()
              }
              disabled={isExecuting}
              className="flex-1 bg-blue-600 text-white py-3 px-5 rounded-lg font-medium hover:bg-blue-700 transition-colors disabled:opacity-50 flex items-center justify-center gap-2"
            >
              {isExecuting ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  Executing...
                </>
              ) : (
                <>
                    <Lock className="w-4 h-4" />
                  Execute Payment
                </>
              )}
            </button>

            <button
              type="button"
              onClick={handleTestDuplicate}
              disabled={isTestingDuplicate}
              className="px-4 py-3 rounded-lg border border-orange-300 bg-white text-orange-800 hover:bg-orange-50 text-sm font-medium transition-colors flex items-center gap-2 disabled:opacity-50"
            >
              {isTestingDuplicate ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Ban className="w-4 h-4" />
              )}
              Test Duplicate Block (Replay Key)
            </button>
          </div>
        </div>
      )}

      {/* 30-Second Undo Window (EXECUTING) */}
      {paymentIntent && intentStatus === 'EXECUTING' && (
        <div className="bg-amber-50 border-2 border-amber-300 rounded-xl p-6 space-y-4 animate-slideUp">
          <div className="flex items-start justify-between gap-4">
            <div className="flex items-center gap-3">
              <div className="w-12 h-12 bg-amber-100 rounded-full flex items-center justify-center flex-shrink-0">
                <Clock className="w-6 h-6 text-amber-700" />
              </div>
              <div>
                <h3 className="font-semibold text-amber-950">30-Second Undo Window Active</h3>
                <p className="text-sm text-amber-800">
                  {undoSecondsLeft !== null && undoSecondsLeft > 0
                    ? `You have ${undoSecondsLeft}s remaining to cancel this payment.`
                    : 'Undo window elapsed — finalize to prepare bank bill-pay instructions.'}
                </p>
              </div>
            </div>
            <span className="px-3 py-1 text-sm font-bold font-mono bg-white border border-amber-300 text-amber-900 rounded-lg">
              {undoSecondsLeft ?? 0}s
            </span>
          </div>

          {/* Progress Bar */}
          <div className="w-full h-2 bg-amber-200 rounded-full overflow-hidden">
            <div
              className="h-full bg-amber-600 transition-all duration-1000"
              style={{ width: `${Math.min(100, Math.max(0, ((undoSecondsLeft ?? 0) / 30) * 100))}%` }}
            />
          </div>

          <div className="flex flex-col sm:flex-row gap-3">
            <button
              type="button"
              onClick={handleCancelPayment}
              disabled={isCancelling || (undoSecondsLeft !== null && undoSecondsLeft <= 0)}
              className="flex-1 bg-red-600 text-white py-3 px-5 rounded-lg font-medium hover:bg-red-700 transition-colors disabled:opacity-50 flex items-center justify-center gap-2"
            >
              {isCancelling ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <RotateCcw className="w-4 h-4" />
              )}
              Cancel Payment (Undo)
            </button>

            <button
              type="button"
              onClick={handleFinalizePayment}
              disabled={isFinalizing || (undoSecondsLeft !== null && undoSecondsLeft > 0)}
              className="flex-1 bg-emerald-600 text-white py-3 px-5 rounded-lg font-medium hover:bg-emerald-700 transition-colors disabled:opacity-50 flex items-center justify-center gap-2"
            >
              {isFinalizing ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <CheckCircle className="w-4 h-4" />
              )}
              Prepare Bank Instructions
            </button>
          </div>
        </div>
      )}

      {paymentIntent && intentStatus === 'READY' && (
        <div className="bg-blue-50 border border-blue-200 rounded-xl p-6 space-y-4 animate-slideUp">
          <div>
            <h3 className="font-semibold text-slate-900">Payment Instructions Ready</h3>
            <p className="text-sm text-slate-600 mt-1">The app has not sent money. Use your bank’s bill-pay page, then return here to record your confirmation.</p>
          </div>
          <div className="rounded-lg bg-white border border-blue-100 p-4 text-sm space-y-1">
            <p><strong>Payee:</strong> {detection?.merchant}</p>
            <p><strong>Amount:</strong> {formatAmount(paymentIntent.amount_cents)}</p>
            <p><strong>Due:</strong> {formatDate(detection?.due_date)}</p>
            <p><strong>Funding source:</strong> {accounts.find((item) => item.id === paymentIntent.account_id)?.name} •••• {accounts.find((item) => item.id === paymentIntent.account_id)?.mask}</p>
            <p><strong>Memo:</strong> Life Admin {paymentIntent.id}</p>
          </div>
          <div className="flex flex-wrap gap-3">
            {paymentIntent.billpay_link && <a href={paymentIntent.billpay_link} target="_blank" rel="noreferrer" className="px-4 py-2 bg-emerald-700 text-white rounded-lg text-sm font-medium">Open Bank Bill Pay</a>}
            <button type="button" onClick={() => void copyPaymentInstructions()} className="px-4 py-2 bg-blue-600 text-white rounded-lg text-sm font-medium">Copy Bill-Pay Instructions</button>
            <button type="button" onClick={handleConfirmPaid} className="px-4 py-2 bg-white border border-slate-300 text-slate-800 rounded-lg text-sm font-medium">I Paid This in My Bank</button>
            <button type="button" onClick={handleTestDuplicate} disabled={isTestingDuplicate} className="px-4 py-2 bg-white border border-orange-300 text-orange-800 rounded-lg text-sm font-medium">Test Duplicate Block</button>
          </div>
        </div>
      )}

      {/* User-confirmed payment result */}
      {paymentIntent && intentStatus === 'COMPLETED' && (
        <div className="bg-green-50 border border-green-200 rounded-xl p-6 space-y-4 animate-slideUp">
          <div className="flex items-start gap-4">
            <div className="w-12 h-12 bg-green-100 rounded-full flex items-center justify-center flex-shrink-0">
              <CheckCircle className="w-6 h-6 text-green-600" />
            </div>
            <div className="flex-1">
              <h3 className="font-semibold text-slate-900">Marked Paid by You</h3>
              <p className="text-sm text-slate-600 mt-1">
                You confirmed that you paid through your bank. The app records your confirmation; it cannot verify bank settlement.
              </p>
              <div className="mt-3 flex flex-wrap gap-3">
                <button type="button" onClick={() => void copyPaymentInstructions()} className="inline-flex items-center gap-1.5 px-4 py-2 bg-blue-600 text-white text-sm font-medium rounded-lg hover:bg-blue-700 transition-colors">Copy Instructions</button>

                <button
                  type="button"
                  onClick={handleTestDuplicate}
                  disabled={isTestingDuplicate}
                  className="inline-flex items-center gap-1.5 px-4 py-2 bg-white border border-orange-300 text-orange-800 text-sm font-medium rounded-lg hover:bg-orange-50 transition-colors disabled:opacity-50"
                >
                  {isTestingDuplicate ? (
                    <Loader2 className="w-4 h-4 animate-spin" />
                  ) : (
                    <Ban className="w-4 h-4" />
                  )}
                  Test Duplicate Block (Replay Key)
                </button>
              </div>
            </div>
          </div>

          {paymentIntent.idempotency_key && (
            <div className="p-3 bg-white rounded-lg text-sm">
              <p className="text-slate-500">
                Idempotency Key:{' '}
                <code className="text-slate-900 font-mono break-all">
                  {paymentIntent.idempotency_key}
                </code>
              </p>
            </div>
          )}
        </div>
      )}

      {/* Cancelled Payment Card */}
      {paymentIntent && intentStatus === 'CANCELLED' && (
        <div className="bg-slate-100 border border-slate-300 rounded-xl p-6 animate-slideUp">
          <div className="flex items-center gap-3">
            <RotateCcw className="w-6 h-6 text-slate-700" />
            <div>
              <h3 className="font-semibold text-slate-900">Payment Cancelled</h3>
              <p className="text-sm text-slate-600">
                Cancelled within the 30-second undo window. No funds were transferred.
              </p>
            </div>
          </div>
        </div>
      )}

      {/* On-Hold Payment / Probation Hold Card */}
      {(intentStatus === 'HOLD' || (detStatus === 'hold' && !['EXECUTING', 'COMPLETED', 'CANCELLED', 'QUEUED', 'READY', 'FAILED', 'BLOCKED'].includes(intentStatus))) && (
        <div className="bg-amber-50 border border-amber-300 rounded-xl p-6 animate-slideUp">
          <div className="flex items-start gap-3">
            <Clock className="w-6 h-6 text-amber-700 flex-shrink-0 mt-0.5" />
            <div className="flex-1">
              <h3 className="font-semibold text-amber-950">Payment On Safety Hold</h3>
              <p className="text-sm text-amber-800 mt-1">
                {holdUntil
                  ? `Held under new payee probation / Tier 3 safety hold until ${formatDate(holdUntil)}.`
                  : 'Held under Tier 3 safety probation. No funds will be transferred while on hold.'}
              </p>
              {holdUntil && Date.parse(holdUntil) <= Date.now() && (
                <button type="button" onClick={() => void handleReleaseHold()} className="mt-3 px-4 py-2 bg-amber-700 text-white rounded-lg text-sm font-medium">Release Expired Hold</button>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Failed Payment Card */}
      {(intentStatus === 'FAILED' || (detStatus === 'failed' && !paymentIntent)) && (
        <div className="bg-red-50 border border-red-300 rounded-xl p-6 animate-slideUp">
          <div className="flex items-start gap-3">
            <XCircle className="w-6 h-6 text-red-600 flex-shrink-0 mt-0.5" />
            <div className="flex-1">
              <h3 className="font-semibold text-red-900">Payment Failed</h3>
              <p className="text-sm text-red-800 mt-1">
                This payment could not be completed. Inspect the audit log or return to the dashboard.
              </p>
            </div>
          </div>
        </div>
      )}

      {/* Blocked Payment Intent Card */}
      {intentStatus === 'BLOCKED' && (
        <div className="bg-red-50 border border-red-300 rounded-xl p-6 animate-slideUp">
          <div className="flex items-start gap-3">
            <Ban className="w-6 h-6 text-red-600 flex-shrink-0 mt-0.5" />
            <div className="flex-1">
              <h3 className="font-semibold text-red-900">Payment Blocked</h3>
              <p className="text-sm text-red-800 mt-1">
                Execution was blocked by PRD Section 6 safety controls (cap, duplicate, or policy check).
              </p>
              <div className="mt-3 flex flex-wrap gap-3">
                <Link
                  to="/settings"
                  className="text-sm font-medium text-red-900 underline hover:text-red-700"
                >
                  Review Spending Caps in Settings →
                </Link>
                <Link
                  to="/audit"
                  className="text-sm font-medium text-red-900 underline hover:text-red-700"
                >
                  Inspect Audit Log →
                </Link>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Audit Trail Link */}
      <div className="text-center pt-4 border-t border-slate-200">
        <button
          type="button"
          onClick={() => navigate('/audit')}
          className="text-blue-600 hover:text-blue-700 font-medium text-sm flex items-center justify-center gap-1 mx-auto"
        >
          <Shield className="w-4 h-4" />
          View Audit Log
        </button>
      </div>
    </div>
  )
}
