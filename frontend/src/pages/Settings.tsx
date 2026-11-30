import { useState, useEffect, useCallback } from 'react'
import {
  CreditCard,
  Shield,
  DollarSign,
  Bell,
  User,
  Save,
  Loader2,
  Plus,
  Trash2,
  AlertTriangle,
  CheckCircle,
  Landmark,
  RefreshCw,
  X,
  Fingerprint,
} from 'lucide-react'
import { LoadingSpinner } from '../components/LoadingSpinner'
import { API_BASE_URL } from '../config/api'
import { useAppAuth } from '../context/AppAuthContext'
import type { MeResponse, PlaidAccount, UserPreferences, UserProfile } from '../types/api'
import { registerPasskey } from '../lib/webauthn'

interface CapInputStrings {
  per_transaction: string
  daily: string
  monthly: string
}

const SANDBOX_INSTITUTIONS = [
  { id: 'ins_109508', name: 'First Platypus Bank (Sandbox)' },
  { id: 'ins_56', name: 'Chase (Sandbox)' },
  { id: 'ins_127991', name: 'Wells Fargo (Sandbox)' },
]

export function Settings() {
  const { getToken, userId, userName, userEmail } = useAppAuth()

  const [accounts, setAccounts] = useState<PlaidAccount[]>([])
  const [preferences, setPreferences] = useState<UserPreferences>({
    per_transaction_cap: 50000,
    daily_cap: 200000,
    monthly_cap: 1000000,
    notify_email: true,
    notify_push: false,
  })
  const [capInputs, setCapInputs] = useState<CapInputStrings>({
    per_transaction: '500',
    daily: '2000',
    monthly: '10000',
  })

  const [profile, setProfile] = useState<UserProfile>({
    name: '',
    email: '',
    address: '',
    phone: '',
    dob: '',
    ssn_last4: '',
    license_number: '',
    policy_number: '',
    default_account_id: null,
  })

  const [isLoading, setIsLoading] = useState(true)
  const [isSavingPrefs, setIsSavingPrefs] = useState(false)
  const [isSavingProfile, setIsSavingProfile] = useState(false)
  const [isAddingAccount, setIsAddingAccount] = useState(false)
  const [isPlaidLoading, setIsPlaidLoading] = useState(false)
  const [isPlaidSyncing, setIsPlaidSyncing] = useState(false)
  const [isPlaidExchanging, setIsPlaidExchanging] = useState(false)
  const [plaidModalOpen, setPlaidModalOpen] = useState(false)
  const [plaidLinkToken, setPlaidLinkToken] = useState<string>('')
  const [plaidInstitution, setPlaidInstitution] = useState<string>(SANDBOX_INSTITUTIONS[0].name)
  const [plaidPublicToken, setPlaidPublicToken] = useState<string>('')
  const [plaidModalError, setPlaidModalError] = useState<string | null>(null)

  const [error, setError] = useState<string | null>(null)
  const [success, setSuccess] = useState<string | null>(null)
  const [newAccount, setNewAccount] = useState({ name: '', mask: '', type: 'depository' })
  const [pinValue, setPinValue] = useState('')
  const [currentPinValue, setCurrentPinValue] = useState('')
  const [pinConfigured, setPinConfigured] = useState(false)
  const [isSavingPin, setIsSavingPin] = useState(false)
  const [passkeyCount, setPasskeyCount] = useState(0)
  const [isRegisteringPasskey, setIsRegisteringPasskey] = useState(false)

  const formatCentsInput = (cents: number): string =>
    cents % 100 === 0 ? String(cents / 100) : (cents / 100).toFixed(2)

  const syncCapInputsFromPrefs = (prefs: UserPreferences) => {
    setCapInputs({
      per_transaction: formatCentsInput(prefs.per_transaction_cap ?? 50000),
      daily: formatCentsInput(prefs.daily_cap ?? 200000),
      monthly: formatCentsInput(prefs.monthly_cap ?? 1000000),
    })
  }

  const showSuccessBanner = (msg: string) => {
    setSuccess(msg)
    window.setTimeout(() => setSuccess(null), 3500)
  }

  const loadData = useCallback(async () => {
    try {
      setError(null)
      const token = await getToken()
      const headers = { Authorization: `Bearer ${token}` }

      const [accRes, meRes, prefRes] = await Promise.all([
        fetch(`${API_BASE_URL}/accounts`, { headers }),
        fetch(`${API_BASE_URL}/me`, { headers }).catch(() => null),
        fetch(`${API_BASE_URL}/preferences`, { headers }).catch(() => null),
      ])
      const pinRes = await fetch(`${API_BASE_URL}/me/pin/status`, { headers }).catch(() => null)
      if (pinRes?.ok) setPinConfigured(Boolean((await pinRes.json()).configured))
      const passkeyRes = await fetch(`${API_BASE_URL}/me/webauthn/credentials`, { headers }).catch(() => null)
      if (passkeyRes?.ok) setPasskeyCount(((await passkeyRes.json()).credentials || []).length)

      let loadedAccounts: PlaidAccount[] = []
      if (accRes.ok) {
        const accData = await accRes.json()
        loadedAccounts = accData.accounts || []
        setAccounts(loadedAccounts)
      }

      let mePrefs: Partial<UserPreferences> = {}
      if (meRes && meRes.ok) {
        const meData: MeResponse = await meRes.json()
        const rawProfile = meData.profile || {}
        setProfile({
          name: rawProfile.name ?? meData.name ?? userName ?? '',
          email: rawProfile.email ?? meData.email ?? userEmail ?? '',
          address: rawProfile.address ?? '',
          phone: rawProfile.phone ?? '',
          dob: rawProfile.dob ?? '',
          ssn_last4: rawProfile.ssn_last4 ?? '',
          license_number: rawProfile.license_number ?? '',
          policy_number: rawProfile.policy_number ?? '',
          default_account_id: rawProfile.default_account_id ?? loadedAccounts[0]?.id ?? null,
        })
        if (meData.preferences) {
          mePrefs = meData.preferences
        }
      } else if (loadedAccounts.length > 0) {
        setProfile((prev) => ({
          ...prev,
          name: prev.name || userName,
          email: prev.email || userEmail || '',
          default_account_id: prev.default_account_id || loadedAccounts[0].id,
        }))
      }

      if (prefRes && prefRes.ok) {
        const prefData = await prefRes.json()
        const mergedPrefs: UserPreferences = {
          per_transaction_cap: prefData.per_transaction_cap ?? mePrefs.per_transaction_cap ?? 50000,
          daily_cap: prefData.daily_cap ?? mePrefs.daily_cap ?? 200000,
          monthly_cap: prefData.monthly_cap ?? mePrefs.monthly_cap ?? 1000000,
          notify_email: Boolean(prefData.notify_email ?? mePrefs.notify_email ?? true),
          notify_push: Boolean(prefData.notify_push ?? mePrefs.notify_push ?? false),
        }
        setPreferences(mergedPrefs)
        syncCapInputsFromPrefs(mergedPrefs)
      } else if (Object.keys(mePrefs).length > 0) {
        const mergedPrefs: UserPreferences = {
          per_transaction_cap: mePrefs.per_transaction_cap ?? 50000,
          daily_cap: mePrefs.daily_cap ?? 200000,
          monthly_cap: mePrefs.monthly_cap ?? 1000000,
          notify_email: Boolean(mePrefs.notify_email ?? true),
          notify_push: Boolean(mePrefs.notify_push ?? false),
        }
        setPreferences(mergedPrefs)
        syncCapInputsFromPrefs(mergedPrefs)
      }
    } catch (err) {
      console.error('Failed to load settings:', err)
      setError('Failed to load settings')
    } finally {
      setIsLoading(false)
    }
  }, [getToken, userName, userEmail])

  const savePin = async () => {
    setIsSavingPin(true)
    setError(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/me/pin`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ pin: pinValue, current_pin: currentPinValue || undefined }),
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.detail || 'Failed to save approval PIN')
      setPinConfigured(true)
      setPinValue('')
      setCurrentPinValue('')
      showSuccessBanner('Payment approval PIN saved')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save approval PIN')
    } finally {
      setIsSavingPin(false)
    }
  }

  const addPasskey = async () => {
    setIsRegisteringPasskey(true)
    setError(null)
    try {
      const token = await getToken()
      await registerPasskey(API_BASE_URL, token)
      const response = await fetch(`${API_BASE_URL}/me/webauthn/credentials`, { headers: { Authorization: `Bearer ${token}` } })
      const data = await response.json().catch(() => ({}))
      if (response.ok) setPasskeyCount((data.credentials || []).length)
      showSuccessBanner('Passkey registered on this device')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not register passkey')
    } finally { setIsRegisteringPasskey(false) }
  }

  useEffect(() => {
    void loadData()
  }, [loadData])

  const parseDollarsToCents = (raw: string): number => {
    const cleaned = raw.replace(/[^0-9.]/g, '')
    const num = parseFloat(cleaned)
    return Number.isNaN(num) ? 0 : Math.max(0, Math.round(num * 100))
  }

  const handleCapInputChange = (
    field: keyof CapInputStrings,
    prefKey: 'per_transaction_cap' | 'daily_cap' | 'monthly_cap',
    rawVal: string,
  ) => {
    const sanitized = rawVal.replace(/[^0-9.]/g, '')
    setCapInputs((prev) => ({ ...prev, [field]: sanitized }))
    setPreferences((prev) => ({
      ...prev,
      [prefKey]: parseDollarsToCents(sanitized),
    }))
  }

  const savePreferences = async (nextPrefs?: UserPreferences) => {
    setIsSavingPrefs(true)
    setError(null)
    const payload = nextPrefs ?? preferences

    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/preferences`, {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          per_transaction_cap: payload.per_transaction_cap,
          daily_cap: payload.daily_cap,
          monthly_cap: payload.monthly_cap,
          notify_email: payload.notify_email,
          notify_push: payload.notify_push,
        }),
      })

      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Failed to save preferences')
      }

      const saved: UserPreferences = await response.json()
      setPreferences(saved)
      syncCapInputsFromPrefs(saved)
      window.dispatchEvent(new CustomEvent('life-admin-preferences-changed', { detail: saved }))
      showSuccessBanner('Preferences saved successfully')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save preferences')
    } finally {
      setIsSavingPrefs(false)
    }
  }

  const togglePushNotifications = async () => {
    const enable = !preferences.notify_push
    let desktopDenied = false
    if (enable && window.isSecureContext && 'Notification' in window && Notification.permission === 'default') {
      const permission = await Notification.requestPermission()
      desktopDenied = permission === 'denied'
    }
    const next = { ...preferences, notify_push: enable }
    setPreferences(next)
    await savePreferences(next)
    if (desktopDenied || (enable && !('Notification' in window))) setError('In-app live alerts are enabled; this browser will not show desktop notification popups.')
  }

  const saveProfile = async (nextProfile?: UserProfile): Promise<boolean> => {
    setIsSavingProfile(true)
    setError(null)
    const payloadProfile = nextProfile ?? profile

    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/me/profile`, {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ profile: payloadProfile }),
      })

      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Failed to save profile')
      }

      const data = await response.json().catch(() => ({}))
      const updatedProfile = data.profile ?? payloadProfile
      setProfile((prev) => ({ ...prev, ...updatedProfile }))
      showSuccessBanner('Profile saved successfully')
      return true
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save profile')
      return false
    } finally {
      setIsSavingProfile(false)
    }
  }

  const setDefaultAccount = async (accountId: string) => {
    const previousDefault = profile.default_account_id ?? null
    const nextProfile: UserProfile = {
      ...profile,
      default_account_id: accountId,
    }
    setProfile(nextProfile)
    const ok = await saveProfile(nextProfile)
    if (!ok) {
      setProfile((prev) => ({
        ...prev,
        default_account_id: previousDefault,
      }))
    }
  }

  const removeAccount = async (accountId: string) => {
    if (!confirm('Remove this account? This cannot be undone.')) return
    setError(null)

    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/accounts/${accountId}`, {
        method: 'DELETE',
        headers: { Authorization: `Bearer ${token}` },
      })

      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Failed to remove account')
      }

      setAccounts((prev) => prev.filter((a) => a.id !== accountId))
      if (profile.default_account_id === accountId) {
        const nextProfile = { ...profile, default_account_id: null }
        setProfile(nextProfile)
        await saveProfile(nextProfile)
      } else {
        showSuccessBanner('Account removed')
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to remove account')
    }
  }

  const handleAddAccount = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    if (!newAccount.name.trim() || !newAccount.mask.trim()) return

    setIsAddingAccount(true)
    setError(null)

    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/accounts`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          name: newAccount.name.trim(),
          mask: newAccount.mask.trim(),
          type: newAccount.type,
        }),
      })

      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Failed to add account')
      }

      const data = await response.json()
      const added: PlaidAccount | undefined = data.account ?? (data.id ? data : undefined)
      if (added) {
        setAccounts((prev) => [...prev, added])
      } else {
        await loadData()
      }
      setNewAccount({ name: '', mask: '', type: 'depository' })
      showSuccessBanner('Funding account added')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to add account')
    } finally {
      setIsAddingAccount(false)
    }
  }

  const handleOpenPlaidSandbox = async () => {
    setIsPlaidLoading(true)
    setError(null)
    setPlaidModalError(null)

    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/accounts/plaid/link-token`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      })

      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || 'Failed to create Plaid link token')
      }

      const data = await response.json()
      if (!data.link_token) throw new Error('Plaid did not return a Link token')
      setPlaidLinkToken(data.link_token)
      setPlaidPublicToken('')
      setPlaidModalOpen(true)
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Plaid Sandbox unavailable'
      if (plaidModalOpen) {
        setPlaidModalError(msg)
      } else {
        setError(msg)
      }
    } finally {
      setIsPlaidLoading(false)
    }
  }

  const handleStartPlaidLink = () => {
    if (!plaidLinkToken || !window.Plaid) {
      setPlaidModalError('Plaid Link did not load. Refresh the page and try again.')
      return
    }
    const handler = window.Plaid.create({
      token: plaidLinkToken,
      onSuccess: (publicToken, metadata) => {
        setPlaidPublicToken(publicToken)
        setPlaidInstitution(metadata.institution?.name || 'Plaid Sandbox')
        void exchangePlaidToken(publicToken, metadata.institution?.name || 'Plaid Sandbox')
      },
      onExit: (linkError) => {
        if (linkError?.display_message) setPlaidModalError(linkError.display_message)
      },
    })
    handler.open()
  }

  const exchangePlaidToken = async (publicToken: string, institutionName: string) => {
    setIsPlaidExchanging(true)
    setError(null)
    setPlaidModalError(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/accounts/plaid/exchange`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ public_token: publicToken, institution_name: institutionName }),
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.detail || 'Plaid token exchange failed')
      const newAccounts: PlaidAccount[] = Array.isArray(data.accounts) ? data.accounts : []
      setAccounts((prev) => [...prev, ...newAccounts])
      setPlaidModalOpen(false)
      showSuccessBanner(`Connected ${institutionName} via Plaid Sandbox`)
    } catch (err) {
      setPlaidModalError(err instanceof Error ? err.message : 'Plaid token exchange failed')
    } finally {
      setIsPlaidExchanging(false)
    }
  }

  const handlePlaidExchange = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault()
    if (!plaidPublicToken.trim()) {
      setPlaidModalError('Open Plaid Link to choose a Sandbox institution first.')
      return
    }
    await exchangePlaidToken(plaidPublicToken.trim(), plaidInstitution)
  }

  const syncPlaidTransactions = async () => {
    setIsPlaidSyncing(true)
    setError(null)
    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/accounts/plaid/sync`, {
        method: 'POST', headers: { Authorization: `Bearer ${token}` },
      })
      const data = await response.json().catch(() => ({}))
      if (!response.ok) throw new Error(data.detail || 'Plaid Sandbox sync failed')
      showSuccessBanner(`Plaid Sandbox sync complete: ${data.added_count ?? 0} new transactions`)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Plaid Sandbox sync failed')
    } finally {
      setIsPlaidSyncing(false)
    }
  }

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-64">
        <LoadingSpinner size="lg" />
      </div>
    )
  }

  return (
    <div className="max-w-3xl mx-auto space-y-6 animate-fadeIn">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-bold text-slate-900">Settings</h1>
        <p className="text-slate-600">
          Configure safety spending caps, funding sources, notifications &amp; autofill profile
        </p>
      </div>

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

      {/* Spending Caps */}
      <section className="bg-white rounded-xl border border-slate-200 p-6">
        <h2 className="text-lg font-semibold text-slate-900 mb-6 flex items-center gap-2">
          <DollarSign className="w-5 h-5 text-green-600" />
          Spending Caps
        </h2>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="space-y-2">
            <label htmlFor="cap-per-tx" className="block text-sm font-medium text-slate-700">
              Per-Transaction Cap
            </label>
            <div className="relative">
              <span className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400">$</span>
              <input
                id="cap-per-tx"
                type="text"
                inputMode="decimal"
                maxLength={7}
                value={capInputs.per_transaction}
                onChange={(e) =>
                  handleCapInputChange('per_transaction', 'per_transaction_cap', e.target.value)
                }
                className="w-full pl-7 pr-4 py-2 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm"
                placeholder="500"
              />
            </div>
            <p className="text-xs text-slate-500">
              Maximum $500 per payment; your limit is ${capInputs.per_transaction || '0'}
            </p>
          </div>

          <div className="space-y-2">
            <label htmlFor="cap-daily" className="block text-sm font-medium text-slate-700">
              Daily Cap (24h)
            </label>
            <div className="relative">
              <span className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400">$</span>
              <input
                id="cap-daily"
                type="text"
                inputMode="decimal"
                maxLength={8}
                value={capInputs.daily}
                onChange={(e) => handleCapInputChange('daily', 'daily_cap', e.target.value)}
                className="w-full pl-7 pr-4 py-2 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm"
                placeholder="2000"
              />
            </div>
            <p className="text-xs text-slate-500">Rolling 24-hour limit, up to $2,000</p>
          </div>

          <div className="space-y-2">
            <label htmlFor="cap-monthly" className="block text-sm font-medium text-slate-700">
              Monthly Cap
            </label>
            <div className="relative">
              <span className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400">$</span>
              <input
                id="cap-monthly"
                type="text"
                inputMode="decimal"
                maxLength={9}
                value={capInputs.monthly}
                onChange={(e) => handleCapInputChange('monthly', 'monthly_cap', e.target.value)}
                className="w-full pl-7 pr-4 py-2 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm"
                placeholder="10000"
              />
            </div>
            <p className="text-xs text-slate-500">Calendar month limit, up to $10,000</p>
          </div>
        </div>

        <div className="mt-4 p-4 bg-slate-50 rounded-lg">
          <p className="text-sm text-slate-600">
            <strong>Safety Features:</strong> Payments exceeding caps return HTTP 403{' '}
            <code className="text-xs bg-slate-200 px-1 rounded">BLOCKED_CAP</code> with an audit
            entry. New payees trigger Tier 3 + 48h probation. Odd amounts (&gt;3σ) trigger Tier 3 review.
          </p>
        </div>
      </section>

      <section className="bg-white rounded-xl border border-slate-200 p-6">
        <h2 className="text-lg font-semibold text-slate-900 mb-2 flex items-center gap-2">
          <Shield className="w-5 h-5 text-blue-600" />
          Payment Approval PIN
        </h2>
        <p className="text-sm text-slate-600 mb-4">
          Tier 3 payments require this 6-digit PIN before the undo window starts. The server stores a salted hash.
          {pinConfigured ? ' Enter your current PIN to replace it.' : ' Set it before approving a payment.'}
        </p>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          {pinConfigured && (
            <input aria-label="Current approval PIN" inputMode="numeric" autoComplete="current-password" type="password" maxLength={6} value={currentPinValue} onChange={(e) => setCurrentPinValue(e.target.value.replace(/\D/g, ''))} placeholder="Current 6-digit PIN" className="px-3 py-2 border border-slate-300 rounded-lg text-sm" />
          )}
          <input aria-label="New approval PIN" inputMode="numeric" autoComplete="new-password" type="password" maxLength={6} value={pinValue} onChange={(e) => setPinValue(e.target.value.replace(/\D/g, ''))} placeholder="New 6-digit PIN" className="px-3 py-2 border border-slate-300 rounded-lg text-sm" />
          <button type="button" onClick={() => void savePin()} disabled={isSavingPin || pinValue.length !== 6 || (pinConfigured && currentPinValue.length !== 6)} className="sm:col-span-2 justify-self-start bg-slate-900 text-white px-4 py-2 rounded-lg text-sm font-medium disabled:opacity-50">
            {isSavingPin ? 'Saving…' : pinConfigured ? 'Update PIN' : 'Set PIN'}
          </button>
        </div>
      </section>

      <section className="bg-white rounded-xl border border-slate-200 p-6">
        <h2 className="text-lg font-semibold text-slate-900 mb-2 flex items-center gap-2"><Fingerprint className="w-5 h-5 text-blue-600"/>Passkey / Biometric Approval</h2>
        <p className="text-sm text-slate-600 mb-4">Register this device’s platform passkey. Your browser verifies the biometric or device PIN; the server verifies the signed challenge. You can keep the approval PIN as a fallback.</p>
        <button type="button" onClick={() => void addPasskey()} disabled={isRegisteringPasskey || !window.isSecureContext} className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white disabled:opacity-50">{isRegisteringPasskey ? <Loader2 className="w-4 h-4 animate-spin"/> : <Fingerprint className="w-4 h-4"/>}{passkeyCount ? `Register another passkey (${passkeyCount} saved)` : 'Register this device'}</button>
        {!window.isSecureContext && <p className="mt-2 text-xs text-amber-700">Passkeys need a secure origin. On this computer, open the localhost URL printed by Vite instead of the LAN address.</p>}
      </section>

      {/* Funding Sources */}
      <section className="bg-white rounded-xl border border-slate-200 p-6">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-6">
          <h2 className="text-lg font-semibold text-slate-900 flex items-center gap-2">
            <CreditCard className="w-5 h-5 text-blue-600" />
            Funding Sources
          </h2>
          <button
            type="button"
            onClick={handleOpenPlaidSandbox}
            disabled={isPlaidLoading}
            className="inline-flex items-center gap-2 px-3.5 py-2 text-sm font-medium text-blue-700 bg-blue-50 hover:bg-blue-100 border border-blue-200 rounded-lg transition-colors disabled:opacity-50"
          >
            {isPlaidLoading ? (
              <Loader2 className="w-4 h-4 animate-spin" />
            ) : (
              <Landmark className="w-4 h-4" />
            )}
            Connect via Plaid Sandbox
          </button>
          {accounts.some((account) => !account.id.startsWith('manual_')) && (
            <button
              type="button"
              onClick={() => void syncPlaidTransactions()}
              disabled={isPlaidSyncing}
              className="inline-flex items-center gap-2 px-3.5 py-2 text-sm font-medium text-slate-700 bg-white hover:bg-slate-50 border border-slate-300 rounded-lg transition-colors disabled:opacity-50"
            >
              {isPlaidSyncing ? <Loader2 className="w-4 h-4 animate-spin" /> : <RefreshCw className="w-4 h-4" />}
              Sync Transactions
            </button>
          )}
        </div>

        {accounts.length === 0 ? (
          <div className="text-center py-8">
            <CreditCard className="w-16 h-16 text-slate-300 mx-auto mb-4" />
            <p className="text-slate-500 mb-2">No linked accounts yet</p>
            <p className="text-sm text-slate-400">
              Add a bank account manually below or connect via Plaid Sandbox
            </p>
          </div>
        ) : (
          <div className="space-y-3 mb-6">
            {accounts.map((account) => {
              const isDefault = profile.default_account_id === account.id
              return (
                <div
                  key={account.id}
                  className={`flex flex-wrap items-center gap-4 p-4 rounded-lg border-2 transition-colors ${
                    isDefault
                      ? 'border-blue-500 bg-blue-50'
                      : 'border-slate-200 hover:border-slate-300'
                  }`}
                >
                  <div className="w-12 h-12 bg-slate-100 rounded-lg flex items-center justify-center flex-shrink-0">
                    <CreditCard className="w-6 h-6 text-slate-600" />
                  </div>
                  <div className="flex-1 min-w-0">
                    <p className="font-medium text-slate-900 truncate">{account.name}</p>
                    <p className="text-sm text-slate-500">
                      Ending in {account.mask} • {account.type}
                    </p>
                  </div>
                  <div className="text-right">
                    <p className="font-medium text-slate-900">
                      ${parseFloat(account.balance_current || '0').toLocaleString('en-US', { minimumFractionDigits: 2 })}
                    </p>
                    <p className="text-xs text-slate-500">Available</p>
                  </div>
                  <div className="flex items-center gap-2">
                    {isDefault ? (
                      <span className="px-3 py-1.5 text-sm font-medium bg-blue-100 text-blue-700 rounded-lg">
                        Default
                      </span>
                    ) : (
                      <button
                        type="button"
                        onClick={() => void setDefaultAccount(account.id)}
                        className="px-3 py-1.5 text-sm font-medium text-blue-600 hover:bg-blue-50 rounded-lg transition-colors"
                      >
                        Set Default
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => void removeAccount(account.id)}
                      className="p-2 text-slate-400 hover:text-red-600 hover:bg-red-50 rounded-lg transition-colors"
                      aria-label="Remove account"
                    >
                      <Trash2 className="w-5 h-5" />
                    </button>
                  </div>
                </div>
              )
            })}
          </div>
        )}

        {/* Add Account Form */}
        <div className="border-t border-slate-200 pt-6">
          <h3 className="font-medium text-slate-900 mb-4">Add Account Manually</h3>
          <form onSubmit={handleAddAccount} className="grid grid-cols-1 md:grid-cols-4 gap-4">
            <div className="space-y-1">
              <label className="block text-sm font-medium text-slate-700">Bank Name</label>
              <input
                type="text"
                value={newAccount.name}
                onChange={(e) => setNewAccount((prev) => ({ ...prev, name: e.target.value }))}
                placeholder="Chase Checking"
                className="w-full px-3 py-2 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm"
              />
            </div>
            <div className="space-y-1">
              <label className="block text-sm font-medium text-slate-700">Last 4 Digits</label>
              <input
                type="text"
                value={newAccount.mask}
                onChange={(e) => setNewAccount((prev) => ({ ...prev, mask: e.target.value }))}
                placeholder="4892"
                maxLength={4}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm"
              />
            </div>
            <div className="space-y-1">
              <label className="block text-sm font-medium text-slate-700">Account Type</label>
              <select
                value={newAccount.type}
                onChange={(e) => setNewAccount((prev) => ({ ...prev, type: e.target.value }))}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm bg-white"
              >
                <option value="depository">Checking/Savings</option>
                <option value="credit">Credit Card</option>
              </select>
            </div>
            <div className="flex items-end">
              <button
                type="submit"
                disabled={isAddingAccount || !newAccount.name.trim() || !newAccount.mask.trim()}
                className="w-full bg-blue-600 text-white py-2 px-4 rounded-lg font-medium hover:bg-blue-700 transition-colors disabled:opacity-50 flex items-center justify-center gap-2"
              >
                {isAddingAccount ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Plus className="w-4 h-4" />
                )}
                Add
              </button>
            </div>
          </form>
        </div>
      </section>

      {/* Notifications */}
      <section className="bg-white rounded-xl border border-slate-200 p-6">
        <h2 className="text-lg font-semibold text-slate-900 mb-6 flex items-center gap-2">
          <Bell className="w-5 h-5 text-orange-600" />
          Notifications
        </h2>

        <div className="space-y-4">
          <div className="flex items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 bg-slate-100 rounded-lg flex items-center justify-center">
                <Bell className="w-5 h-5 text-slate-600" />
              </div>
              <div>
                <p className="font-medium text-slate-900">Email Digest &amp; Receipts</p>
                <p className="text-sm text-slate-500">
                  Summary of bills due, forms ready, and payment confirmations
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() =>
                setPreferences((prev) => ({ ...prev, notify_email: !prev.notify_email }))
              }
              className={`relative w-11 h-6 rounded-full transition-colors ${
                preferences.notify_email ? 'bg-blue-600' : 'bg-slate-300'
              }`}
              aria-pressed={preferences.notify_email}
              aria-label="Toggle email notifications"
            >
              <span
                className={`absolute top-0.5 transition-transform ${
                  preferences.notify_email ? 'translate-x-5' : 'translate-x-0.5'
                } w-5 h-5 bg-white rounded-full shadow`}
              />
            </button>
          </div>

          <div className="flex items-center justify-between gap-4">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 bg-slate-100 rounded-lg flex items-center justify-center">
                <Shield className="w-5 h-5 text-slate-600" />
              </div>
              <div>
                <p className="font-medium text-slate-900">Push &amp; Safety Alerts</p>
                <p className="text-sm text-slate-500">
                  Instant alerts for approvals, cap blocks, and duplicate detections
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => void togglePushNotifications()}
              className={`relative w-11 h-6 rounded-full transition-colors ${
                preferences.notify_push ? 'bg-blue-600' : 'bg-slate-300'
              }`}
              aria-pressed={preferences.notify_push}
              aria-label="Toggle push notifications"
            >
              <span
                className={`absolute top-0.5 transition-transform ${
                  preferences.notify_push ? 'translate-x-5' : 'translate-x-0.5'
                } w-5 h-5 bg-white rounded-full shadow`}
              />
            </button>
          </div>
        </div>

        <div className="mt-6 pt-4 border-t border-slate-200 flex justify-end">
          <button
            type="button"
            onClick={() => void savePreferences()}
            disabled={isSavingPrefs}
            className="bg-blue-600 text-white px-6 py-2.5 rounded-lg font-medium hover:bg-blue-700 transition-colors disabled:opacity-50 flex items-center gap-2"
          >
            {isSavingPrefs ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                Saving...
              </>
            ) : (
              <>
                <Save className="w-4 h-4" />
                Save Preferences
              </>
            )}
          </button>
        </div>
      </section>

      {/* Personal Profile (User.profile_json) Editor */}
      <section className="bg-white rounded-xl border border-slate-200 p-6">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-6">
          <h2 className="text-lg font-semibold text-slate-900 flex items-center gap-2">
            <User className="w-5 h-5 text-blue-600" />
            Personal Profile (Form Autofill)
          </h2>
          {userId && (
            <span className="text-xs font-mono text-slate-500 bg-slate-100 px-2.5 py-1 rounded">
              User ID: {userId}
            </span>
          )}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="space-y-1">
            <label className="block text-sm font-medium text-slate-700">Full Name</label>
            <input
              type="text"
              value={profile.name ?? ''}
              onChange={(e) => setProfile((prev) => ({ ...prev, name: e.target.value }))}
              placeholder="Sarah Johnson"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent"
            />
          </div>

          <div className="space-y-1">
            <label className="block text-sm font-medium text-slate-700">Email</label>
            <input
              type="email"
              value={profile.email ?? ''}
              onChange={(e) => setProfile((prev) => ({ ...prev, email: e.target.value }))}
              placeholder="sarah@example.com"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent"
            />
          </div>

          <div className="space-y-1 md:col-span-2">
            <label className="block text-sm font-medium text-slate-700">Street Address</label>
            <input
              type="text"
              value={profile.address ?? ''}
              onChange={(e) => setProfile((prev) => ({ ...prev, address: e.target.value }))}
              placeholder="742 Evergreen Terrace, Springfield, IL 62701"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent"
            />
          </div>

          <div className="space-y-1">
            <label className="block text-sm font-medium text-slate-700">Phone</label>
            <input
              type="text"
              value={profile.phone ?? ''}
              onChange={(e) => setProfile((prev) => ({ ...prev, phone: e.target.value }))}
              placeholder="(555) 123-4567"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent"
            />
          </div>

          <div className="space-y-1">
            <label className="block text-sm font-medium text-slate-700">Date of Birth</label>
            <input
              type="text"
              value={profile.dob ?? ''}
              onChange={(e) => setProfile((prev) => ({ ...prev, dob: e.target.value }))}
              placeholder="03/15/1990"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent"
            />
          </div>

          <div className="space-y-1">
            <label className="block text-sm font-medium text-slate-700">SSN Last 4</label>
            <input
              type="text"
              maxLength={4}
              value={profile.ssn_last4 ?? ''}
              onChange={(e) => setProfile((prev) => ({ ...prev, ssn_last4: e.target.value }))}
              placeholder="4821"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent"
            />
          </div>

          <div className="space-y-1">
            <label className="block text-sm font-medium text-slate-700">Driver License #</label>
            <input
              type="text"
              value={profile.license_number ?? ''}
              onChange={(e) => setProfile((prev) => ({ ...prev, license_number: e.target.value }))}
              placeholder="DL-9948271"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent"
            />
          </div>

          <div className="space-y-1 md:col-span-2">
            <label className="block text-sm font-medium text-slate-700">Insurance Policy #</label>
            <input
              type="text"
              value={profile.policy_number ?? ''}
              onChange={(e) => setProfile((prev) => ({ ...prev, policy_number: e.target.value }))}
              placeholder="POL-123456789"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm focus:ring-2 focus:ring-blue-500 focus:border-transparent"
            />
          </div>
        </div>

        <div className="mt-6 pt-4 border-t border-slate-200 flex items-center justify-between gap-4">
          <p className="text-xs text-slate-500">
            Stored in SQLite <code className="bg-slate-100 px-1 rounded">User.profile_json</code> for client-side PDF Form Fill autofill
          </p>
          <button
            type="button"
            onClick={() => void saveProfile()}
            disabled={isSavingProfile}
            className="bg-slate-900 text-white px-5 py-2.5 rounded-lg font-medium hover:bg-slate-800 transition-colors disabled:opacity-50 flex items-center gap-2"
          >
            {isSavingProfile ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                Saving...
              </>
            ) : (
              <>
                <Save className="w-4 h-4" />
                Save Profile
              </>
            )}
          </button>
        </div>
      </section>

      {/* Plaid Sandbox Link Modal */}
      {plaidModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 animate-fadeIn">
          <div className="bg-white rounded-xl p-6 max-w-md w-full mx-4 shadow-xl animate-slideUp">
            <div className="flex items-center justify-between mb-4">
              <div className="flex items-center gap-2">
                <Landmark className="w-5 h-5 text-blue-600" />
                <h3 className="text-lg font-semibold text-slate-900">Plaid Sandbox Link</h3>
              </div>
              <button
                type="button"
                onClick={() => {
                  setPlaidModalOpen(false)
                  setPlaidModalError(null)
                }}
                className="text-slate-400 hover:text-slate-600"
                aria-label="Close Plaid modal"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <form onSubmit={handlePlaidExchange} className="space-y-4">
              {plaidModalError && (
                <div className="bg-red-50 border border-red-200 text-red-700 px-3 py-2.5 rounded-lg text-sm flex items-center gap-2">
                  <AlertTriangle className="w-4 h-4 flex-shrink-0" />
                  <span>{plaidModalError}</span>
                </div>
              )}

              <div className="p-3 bg-slate-50 rounded-lg border border-slate-200 text-xs">
                <p className="text-slate-500">Link Token:</p>
                <p className="font-mono text-slate-800 break-all mt-0.5">{plaidLinkToken}</p>
              </div>

              <button type="button" onClick={handleStartPlaidLink} disabled={isPlaidExchanging || !plaidLinkToken} className="w-full px-4 py-2.5 rounded-lg bg-blue-600 text-white text-sm font-medium hover:bg-blue-700 disabled:opacity-50">
                {isPlaidExchanging ? 'Connecting…' : 'Open Plaid Sandbox Link'}
              </button>

              <div className="space-y-1">
                <label className="block text-sm font-medium text-slate-700">
                  Institution (filled by Plaid Link)
                </label>
                <select
                  value={plaidInstitution}
                  onChange={(e) => setPlaidInstitution(e.target.value)}
                  className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm bg-white"
                >
                  {SANDBOX_INSTITUTIONS.map((inst) => (
                    <option key={inst.id} value={inst.name}>
                      {inst.name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="space-y-1">
                <label className="block text-sm font-medium text-slate-700">
                  Sandbox Public Token
                </label>
                <input
                  type="text"
                  value={plaidPublicToken}
                  onChange={(e) => setPlaidPublicToken(e.target.value)}
                  className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm font-mono"
                />
              </div>

              <div className="flex gap-3 pt-2">
                <button
                  type="button"
                  onClick={() => {
                    setPlaidModalOpen(false)
                    setPlaidModalError(null)
                  }}
                  className="flex-1 py-2.5 px-4 border border-slate-300 text-slate-700 rounded-lg font-medium hover:bg-slate-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={isPlaidExchanging}
                  className="flex-1 py-2.5 px-4 bg-blue-600 text-white rounded-lg font-medium hover:bg-blue-700 disabled:opacity-50 flex items-center justify-center gap-2"
                >
                  {isPlaidExchanging ? (
                    <>
                      <Loader2 className="w-4 h-4 animate-spin" />
                      Linking...
                    </>
                  ) : (
                    'Exchange & Link'
                  )}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}
