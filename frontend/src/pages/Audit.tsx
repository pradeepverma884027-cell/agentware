import { useState, useEffect, useCallback } from 'react'
import {
  Shield,
  CheckCircle,
  XCircle,
  Loader2,
  Download,
  Search,
  Filter,
  Eye,
  EyeOff,
  AlertTriangle,
} from 'lucide-react'
import { LoadingSpinner } from '../components/LoadingSpinner'
import { API_BASE_URL } from '../config/api'
import { useAppAuth } from '../context/AppAuthContext'
import type { AuditEntry, AuditVerifyResult } from '../types/api'

function escapeCsvCell(value: unknown): string {
  let raw = String(value ?? '')
  if (/^[=+\-@\t\r]/.test(raw) && !(typeof value === 'number' && Number.isFinite(value))) {
    raw = `'${raw}`
  }
  const str = raw.replace(/"/g, '""')
  return `"${str}"`
}

function safeIsoTimestamp(ts: string | null | undefined): string {
  if (!ts) return ''
  const parsed = new Date(ts)
  return Number.isNaN(parsed.getTime()) ? String(ts) : parsed.toISOString()
}

export function Audit() {
  const { getToken } = useAppAuth()

  const [entries, setEntries] = useState<AuditEntry[]>([])
  const [isLoading, setIsLoading] = useState(true)
  const [isVerifying, setIsVerifying] = useState(false)
  const [verifyResult, setVerifyResult] = useState<AuditVerifyResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [searchTerm, setSearchTerm] = useState('')
  const [actionFilter, setActionFilter] = useState<string>('all')
  const [expandedId, setExpandedId] = useState<number | null>(null)

  const loadAuditLog = useCallback(async () => {
    try {
      setError(null)
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/audit`, {
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || `Failed to load audit log (${response.status})`)
      }
      const data = await response.json()
      setEntries(data.entries || [])
    } catch (err) {
      console.error('Failed to load audit log:', err)
      setError(err instanceof Error ? err.message : 'Failed to load audit log')
    } finally {
      setIsLoading(false)
    }
  }, [getToken])

  useEffect(() => {
    void loadAuditLog()
  }, [loadAuditLog])

  const verifyChain = async () => {
    setIsVerifying(true)
    setVerifyResult(null)
    setError(null)

    try {
      const token = await getToken()
      const response = await fetch(`${API_BASE_URL}/audit/verify`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
      })
      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        throw new Error(err.detail || `Verification failed (${response.status})`)
      }
      const data: AuditVerifyResult = await response.json()
      setVerifyResult(data)
      await loadAuditLog()
    } catch (err) {
      console.error('Failed to verify chain:', err)
      setError(err instanceof Error ? err.message : 'Failed to verify audit chain')
      setVerifyResult({ valid: false, checked_entries: 0, broken_at: -1 })
    } finally {
      setIsVerifying(false)
    }
  }

  const filteredEntries = entries
    .filter((entry) => {
      const matchesSearch =
        searchTerm === '' ||
        entry.entry_id.toLowerCase().includes(searchTerm.toLowerCase()) ||
        entry.action.toLowerCase().includes(searchTerm.toLowerCase()) ||
        JSON.stringify(entry.payload_json ?? {}).toLowerCase().includes(searchTerm.toLowerCase())

      const matchesAction = actionFilter === 'all' || entry.action === actionFilter

      return matchesSearch && matchesAction
    })
    .slice()
    .sort((a, b) => b.id - a.id)

  const exportCsv = () => {
    const headers = ['ID', 'Entry ID', 'Action', 'Timestamp', 'Prev Hash', 'Curr Hash', 'Payload']
    const rows = filteredEntries.map((entry) => [
      escapeCsvCell(entry.id),
      escapeCsvCell(entry.entry_id),
      escapeCsvCell(entry.action),
      escapeCsvCell(safeIsoTimestamp(entry.timestamp)),
      escapeCsvCell(entry.prev_hash),
      escapeCsvCell(entry.curr_hash),
      escapeCsvCell(JSON.stringify(entry.payload_json ?? {})),
    ])

    const csv = [headers.map(escapeCsvCell).join(','), ...rows.map((r) => r.join(','))].join('\n')
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `audit_log_${new Date().toISOString().split('T')[0]}.csv`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  }

  const formatTimestamp = (ts: string) => {
    if (!ts) return '—'
    try {
      const d = new Date(ts)
      if (Number.isNaN(d.getTime())) return ts
      return d.toLocaleString('en-US', {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      })
    } catch {
      return ts
    }
  }

  const truncateHash = (hash: string, length = 12) => {
    if (!hash) return '—'
    if (hash === '0'.repeat(64)) return 'GENESIS'
    return `${hash.slice(0, length)}...${hash.slice(-4)}`
  }

  const getActionColor = (action: string) => {
    switch (action) {
      case 'INGEST':
        return 'bg-blue-100 text-blue-800'
      case 'CLASSIFY':
        return 'bg-purple-100 text-purple-800'
      case 'REVIEW_PENDING':
      case 'LOW_CONFIDENCE':
        return 'bg-yellow-100 text-yellow-800'
      case 'APPROVE':
        return 'bg-green-100 text-green-800'
      case 'REJECT':
      case 'BLOCK_CAP':
      case 'BLOCK_INJECTION':
        return 'bg-red-100 text-red-800'
      case 'PAYMENT_INTENT':
        return 'bg-indigo-100 text-indigo-800'
      case 'EXECUTE_PAYMENT':
        return 'bg-purple-100 text-purple-800'
      case 'CANCEL_PAYMENT':
        return 'bg-amber-100 text-amber-800'
      case 'COMPLETE_PAYMENT':
      case 'PAYMENT_COMPLETED':
        return 'bg-emerald-100 text-emerald-800'
      case 'BLOCK_DUPLICATE':
        return 'bg-orange-100 text-orange-800'
      case 'FORM_FILL':
        return 'bg-teal-100 text-teal-800'
      case 'PREFERENCES_UPDATE':
      case 'PROFILE_UPDATE':
      case 'ACCOUNT_ADD':
      case 'ACCOUNT_REMOVE':
        return 'bg-sky-100 text-sky-800'
      case 'VERIFY_CHAIN':
        return 'bg-slate-200 text-slate-800'
      case 'STATE_TRANSITION':
        return 'bg-cyan-100 text-cyan-800'
      default:
        return 'bg-slate-100 text-slate-800'
    }
  }

  const actions = [...new Set(entries.map((e) => e.action))].sort()
  const expandedEntry = expandedId !== null ? entries.find((e) => e.id === expandedId) : null

  return (
    <div className="max-w-7xl mx-auto space-y-6 animate-fadeIn">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Audit Log</h1>
          <p className="text-slate-600">
            Tamper-evident SHA256 hash chain — every action cryptographically linked
          </p>
        </div>
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={verifyChain}
            disabled={isVerifying}
            className="bg-green-600 text-white px-4 py-2 rounded-lg font-medium hover:bg-green-700 transition-colors disabled:opacity-50 flex items-center gap-2"
          >
            {isVerifying ? (
              <>
                <Loader2 className="w-4 h-4 animate-spin" />
                Verifying...
              </>
            ) : (
              <>
                <Shield className="w-4 h-4" />
                Verify Chain
              </>
            )}
          </button>
          <button
            type="button"
            onClick={exportCsv}
            className="bg-slate-100 text-slate-700 px-4 py-2 rounded-lg font-medium hover:bg-slate-200 transition-colors flex items-center gap-2"
          >
            <Download className="w-4 h-4" />
            Export CSV
          </button>
        </div>
      </div>

      {/* Error Banner */}
      {error && (
        <div className="bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg flex items-center gap-2 animate-slideUp">
          <AlertTriangle className="w-5 h-5 flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Verification Result */}
      {verifyResult && (
        <div
          className={`p-4 rounded-lg flex items-center gap-4 animate-slideUp ${
            verifyResult.valid
              ? 'bg-green-50 border border-green-200'
              : 'bg-red-50 border border-red-200'
          }`}
        >
          <div
            className={`w-10 h-10 rounded-full flex items-center justify-center ${
              verifyResult.valid ? 'bg-green-100' : 'bg-red-100'
            }`}
          >
            {verifyResult.valid ? (
              <CheckCircle className="w-6 h-6 text-green-600" />
            ) : (
              <XCircle className="w-6 h-6 text-red-600" />
            )}
          </div>
          <div>
            <p className="font-medium text-slate-900">
              {verifyResult.valid ? 'Chain Valid' : 'Chain Broken'}
            </p>
            <p className="text-sm text-slate-600">
              {verifyResult.valid
                ? `Verified ${verifyResult.checked_entries} entries — all hashes match`
                : `Broken at entry ${verifyResult.broken_at}`}
            </p>
          </div>
        </div>
      )}

      {/* Filters */}
      <div className="bg-white rounded-xl border border-slate-200 p-4">
        <div className="flex flex-col sm:flex-row gap-4">
          <div className="relative flex-1">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-5 h-5 text-slate-400" />
            <input
              type="text"
              placeholder="Search entries..."
              value={searchTerm}
              onChange={(e) => setSearchTerm(e.target.value)}
              className="w-full pl-10 pr-4 py-2 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm"
            />
          </div>
          <div className="flex items-center gap-2">
            <Filter className="w-4 h-4 text-slate-400" />
            <select
              value={actionFilter}
              onChange={(e) => setActionFilter(e.target.value)}
              className="px-3 py-2 border border-slate-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent text-sm bg-white"
            >
              <option value="all">All Actions</option>
              {actions.map((action) => (
                <option key={action} value={action}>
                  {action.replace(/_/g, ' ')}
                </option>
              ))}
            </select>
          </div>
        </div>
        <p className="mt-2 text-sm text-slate-500">
          Showing {filteredEntries.length} of {entries.length} entries (newest first)
        </p>
      </div>

      {/* Audit Table */}
      <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
        {isLoading ? (
          <div className="flex items-center justify-center h-64">
            <LoadingSpinner size="lg" />
          </div>
        ) : filteredEntries.length === 0 ? (
          <div className="text-center py-16">
            <Shield className="w-16 h-16 text-slate-300 mx-auto mb-4" />
            <p className="text-slate-500">No audit entries found</p>
            {searchTerm && (
              <p className="text-sm text-slate-400 mt-1">Try clearing your search</p>
            )}
          </div>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead className="bg-slate-50 border-b border-slate-200">
                  <tr>
                    <th className="px-4 py-3 text-left text-xs font-semibold text-slate-600 uppercase tracking-wider">
                      #
                    </th>
                    <th className="px-4 py-3 text-left text-xs font-semibold text-slate-600 uppercase tracking-wider">
                      Action
                    </th>
                    <th className="px-4 py-3 text-left text-xs font-semibold text-slate-600 uppercase tracking-wider">
                      Timestamp
                    </th>
                    <th className="px-4 py-3 text-left text-xs font-semibold text-slate-600 uppercase tracking-wider">
                      Prev Hash
                    </th>
                    <th className="px-4 py-3 text-left text-xs font-semibold text-slate-600 uppercase tracking-wider">
                      Curr Hash
                    </th>
                    <th className="px-4 py-3 text-left text-xs font-semibold text-slate-600 uppercase tracking-wider">
                      Payload
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200">
                  {filteredEntries.map((entry) => (
                    <tr
                      key={entry.id}
                      className="hover:bg-slate-50 transition-colors cursor-pointer"
                      onClick={() => setExpandedId(expandedId === entry.id ? null : entry.id)}
                    >
                      <td className="px-4 py-3 text-sm text-slate-500 font-mono">
                        #{entry.id}
                      </td>
                      <td className="px-4 py-3">
                        <span
                          className={`px-2 py-1 text-xs font-medium rounded-full ${getActionColor(entry.action)}`}
                        >
                          {entry.action.replace(/_/g, ' ')}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-sm text-slate-600 whitespace-nowrap">
                        {formatTimestamp(entry.timestamp)}
                      </td>
                      <td
                        className="px-4 py-3 text-sm font-mono text-slate-500 max-w-[150px] truncate"
                        title={entry.prev_hash === '0'.repeat(64) ? 'GENESIS' : entry.prev_hash}
                      >
                        {truncateHash(entry.prev_hash)}
                      </td>
                      <td
                        className="px-4 py-3 text-sm font-mono text-slate-500 max-w-[150px] truncate"
                        title={entry.curr_hash}
                      >
                        {truncateHash(entry.curr_hash)}
                      </td>
                      <td className="px-4 py-3">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation()
                            setExpandedId(expandedId === entry.id ? null : entry.id)
                          }}
                          className="text-blue-600 hover:text-blue-700 text-sm font-medium flex items-center gap-1"
                        >
                          {expandedId === entry.id ? (
                            <EyeOff className="w-4 h-4" />
                          ) : (
                            <Eye className="w-4 h-4" />
                          )}
                          View
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* Expanded Payload */}
            {expandedEntry && (
              <div className="bg-slate-50 border-t border-slate-200 p-4 animate-slideUp">
                <div className="flex items-center justify-between mb-3">
                  <h4 className="font-medium text-slate-900">Entry #{expandedEntry.id} Details</h4>
                  <button
                    type="button"
                    onClick={() => setExpandedId(null)}
                    className="text-slate-500 hover:text-slate-700"
                    aria-label="Close entry details"
                  >
                    <XCircle className="w-5 h-5" />
                  </button>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
                  <div>
                    <p className="text-slate-500">Entry ID</p>
                    <p className="font-mono text-slate-900 break-all">{expandedEntry.entry_id}</p>
                  </div>
                  <div>
                    <p className="text-slate-500">Action</p>
                    <p className="font-medium text-slate-900">{expandedEntry.action}</p>
                  </div>
                  <div>
                    <p className="text-slate-500">Timestamp</p>
                    <p className="font-mono text-slate-900">
                      {formatTimestamp(expandedEntry.timestamp)}
                    </p>
                  </div>
                  <div>
                    <p className="text-slate-500">Prev Hash</p>
                    <p className="font-mono text-slate-900 break-all">{expandedEntry.prev_hash}</p>
                  </div>
                  <div className="sm:col-span-2">
                    <p className="text-slate-500">Curr Hash</p>
                    <p className="font-mono text-slate-900 break-all">{expandedEntry.curr_hash}</p>
                  </div>
                  <div className="sm:col-span-2">
                    <p className="text-slate-500">Payload</p>
                    <pre className="bg-white p-3 rounded border border-slate-200 text-xs overflow-x-auto max-h-64">
                      {JSON.stringify(expandedEntry.payload_json, null, 2)}
                    </pre>
                  </div>
                </div>
              </div>
            )}
          </>
        )}
      </div>

      {/* How It Works */}
      <div className="bg-blue-50 border border-blue-200 rounded-xl p-6">
        <h3 className="font-semibold text-blue-900 mb-3 flex items-center gap-2">
          <Shield className="w-5 h-5" />
          How the Hash Chain Works
        </h3>
        <ul className="space-y-2 text-sm text-blue-800">
          <li className="flex items-center gap-2">
            <code className="bg-blue-100 px-1.5 py-0.5 rounded text-xs">
              curr_hash = SHA256(prev_hash + action + payload + timestamp)
            </code>
          </li>
          <li className="flex items-center gap-2">
            • Genesis hash (first entry):{' '}
            <code className="bg-blue-100 px-1.5 py-0.5 rounded text-xs">&quot;0&quot;.repeat(64)</code>
          </li>
          <li className="flex items-center gap-2">
            • Each entry links to previous — tampering any entry breaks the chain
          </li>
          <li className="flex items-center gap-2">
            • Verification recomputes from genesis → O(n) time, cryptographically secure
          </li>
          <li className="flex items-center gap-2">
            • Payload stored as JSON — full audit trail for compliance
          </li>
        </ul>
      </div>
    </div>
  )
}
