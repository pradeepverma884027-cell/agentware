import { Link, useLocation, useNavigate } from 'react-router-dom'
import { useState } from 'react'
import { UserButton } from '@clerk/clerk-react'
import { Home, Shield, Settings, User, Menu, X, FileText, CheckSquare, BellRing } from 'lucide-react'
import { useAppAuth } from '../context/AppAuthContext'
import { API_BASE_URL } from '../config/api'
import { useEffect } from 'react'

const navigation = [
  { name: 'Dashboard', href: '/', icon: Home },
  { name: 'Audit Log', href: '/audit', icon: Shield },
  { name: 'Settings', href: '/settings', icon: Settings },
]

export function Layout({ children }: { children: React.ReactNode }) {
  const location = useLocation()
  const navigate = useNavigate()
  const { isDemoMode, isSignedIn, userName, getToken } = useAppAuth()
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false)
  const [notificationsEnabled, setNotificationsEnabled] = useState(false)
  const [liveNotification, setLiveNotification] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    const loadPreference = async () => {
      try {
        const token = await getToken()
        const response = await fetch(`${API_BASE_URL}/preferences`, { headers: { Authorization: `Bearer ${token}` } })
        if (response.ok && active) setNotificationsEnabled(Boolean((await response.json()).notify_push))
      } catch { /* Offline UI remains usable. */ }
    }
    const onPreferencesChanged = (event: Event) => {
      const custom = event as CustomEvent<{ notify_push?: boolean }>
      if (typeof custom.detail?.notify_push === 'boolean') setNotificationsEnabled(custom.detail.notify_push)
    }
    void loadPreference()
    window.addEventListener('life-admin-preferences-changed', onPreferencesChanged)
    return () => { active = false; window.removeEventListener('life-admin-preferences-changed', onPreferencesChanged) }
  }, [getToken])

  useEffect(() => {
    if (!notificationsEnabled) return
    const controller = new AbortController()
    const stream = async () => {
      try {
        const token = await getToken()
        const response = await fetch(`${API_BASE_URL}/notifications/stream`, { headers: { Authorization: `Bearer ${token}` }, signal: controller.signal })
        if (!response.ok || !response.body) return
        const reader = response.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''
        while (!controller.signal.aborted) {
          const part = await reader.read()
          if (part.done) break
          buffer += decoder.decode(part.value, { stream: true })
          const messages = buffer.split(/\r?\n\r?\n/)
          buffer = messages.pop() || ''
          for (const message of messages) {
            const line = message.split(/\r?\n/).find(value => value.startsWith('data:'))
            if (!line) continue
            try {
              const data = JSON.parse(line.slice(5).trim()) as { action?: string; payload?: Record<string, unknown> }
              const detail = String(data.action || 'An account update').replace(/_/g, ' ').toLowerCase()
              setLiveNotification(detail)
              if ('Notification' in window && Notification.permission === 'granted') new Notification('Life Admin Agent', { body: detail })
            } catch { /* Ignore malformed event frames. */ }
          }
        }
      } catch { /* The stream reconnects after the user enables notifications again. */ }
    }
    void stream()
    return () => controller.abort()
  }, [getToken, notificationsEnabled])

  const handleQuickFormLaunch = () => {
    setMobileMenuOpen(false)
    navigate('/?launch=forms#form-launcher')
  }

  const isReviewActive = location.pathname.startsWith('/review') || location.search.includes('view=review')
  const isFormsActive = location.pathname.startsWith('/forms')

  return (
    <div className="min-h-screen bg-slate-50 flex flex-col">
      {/* Top Navigation */}
      <header className="bg-white border-b border-slate-200 sticky top-0 z-40">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
          <div className="flex items-center justify-between h-16">
            <div className="flex items-center gap-6">
              <Link to="/" className="flex items-center gap-2">
                <div className="w-8 h-8 bg-blue-600 rounded-lg flex items-center justify-center">
                  <span className="text-white font-bold text-sm">LA</span>
                </div>
                <span className="font-semibold text-slate-900 text-lg">Life Admin Agent</span>
              </Link>

              {/* Desktop Navigation */}
              <nav className="hidden md:flex items-center gap-1">
                {navigation.map((item) => {
                  const isActive = item.href === '/'
                    ? location.pathname === '/' && !isReviewActive
                    : location.pathname.startsWith(item.href)
                  return (
                    <Link
                      key={item.name}
                      to={item.href}
                      className={`flex items-center gap-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                        isActive
                          ? 'bg-blue-50 text-blue-700'
                          : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                      }`}
                    >
                      <item.icon className="w-4 h-4" strokeWidth={2.5} />
                      {item.name}
                    </Link>
                  )
                })}

                <Link
                  to="/?view=review#review-queue"
                  className={`flex items-center gap-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                    isReviewActive
                      ? 'bg-blue-50 text-blue-700'
                      : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                  }`}
                >
                  <CheckSquare className="w-4 h-4" strokeWidth={2.5} />
                  Review Queue
                </Link>

                <button
                  type="button"
                  onClick={handleQuickFormLaunch}
                  className={`flex items-center gap-2 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                    isFormsActive
                      ? 'bg-blue-50 text-blue-700'
                      : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                  }`}
                >
                  <FileText className="w-4 h-4" strokeWidth={2.5} />
                  Form Fill
                </button>
              </nav>

              {/* Mobile Menu Button */}
              <button
                type="button"
                className="md:hidden p-2 rounded-lg text-slate-600 hover:bg-slate-100"
                onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
                aria-label="Toggle menu"
              >
                {mobileMenuOpen ? <X className="w-6 h-6" /> : <Menu className="w-6 h-6" />}
              </button>
            </div>

            <div className="flex items-center gap-3">
              {isDemoMode ? (
                <div className="flex items-center gap-2 px-3 py-1.5 bg-blue-50 border border-blue-100 rounded-lg text-sm text-blue-700">
                  <User className="w-4 h-4" />
                  <span className="font-medium">{userName}</span>
                  <span className="px-1.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide bg-blue-100 text-blue-800 rounded">
                    Demo
                  </span>
                </div>
              ) : (
                isSignedIn && (
                  <div className="flex items-center gap-2.5 px-2 py-1 rounded-lg text-sm text-slate-700">
                    <span className="hidden sm:inline font-medium">{userName}</span>
                    <UserButton />
                  </div>
                )
              )}
            </div>
          </div>
        </div>

        {/* Mobile Navigation Dropdown */}
        {mobileMenuOpen && (
          <div className="md:hidden border-t border-slate-200 px-4 py-4">
            <nav className="flex flex-col gap-2">
              {navigation.map((item) => {
                const isActive = item.href === '/'
                  ? location.pathname === '/' && !isReviewActive
                  : location.pathname.startsWith(item.href)
                return (
                  <Link
                    key={item.name}
                    to={item.href}
                    onClick={() => setMobileMenuOpen(false)}
                    className={`flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                      isActive
                        ? 'bg-blue-50 text-blue-700'
                        : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                    }`}
                  >
                    <item.icon className="w-5 h-5" strokeWidth={2.5} />
                    {item.name}
                  </Link>
                )
              })}

              <Link
                to="/?view=review#review-queue"
                onClick={() => setMobileMenuOpen(false)}
                className={`flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
                  isReviewActive
                    ? 'bg-blue-50 text-blue-700'
                    : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                }`}
              >
                <CheckSquare className="w-5 h-5" strokeWidth={2.5} />
                Review Queue
              </Link>

              <button
                type="button"
                onClick={handleQuickFormLaunch}
                className={`flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition-colors text-left ${
                  isFormsActive
                    ? 'bg-blue-50 text-blue-700'
                    : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                }`}
              >
                <FileText className="w-5 h-5" strokeWidth={2.5} />
                Form Fill
              </button>
            </nav>
          </div>
        )}
      </header>

      {/* Main Content */}
      {liveNotification && (
        <div role="status" className="fixed bottom-4 right-4 z-50 flex max-w-sm items-center gap-3 rounded-xl border border-blue-200 bg-white p-4 shadow-lg">
          <BellRing className="h-5 w-5 flex-shrink-0 text-blue-600" />
          <p className="text-sm text-slate-700">{liveNotification}</p>
          <button type="button" onClick={() => setLiveNotification(null)} className="text-slate-400 hover:text-slate-700" aria-label="Dismiss notification"><X className="h-4 w-4" /></button>
        </div>
      )}
      <main className="flex-1 w-full max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8">
        {children}
      </main>

      {/* Footer */}
      <footer className="bg-white border-t border-slate-200 mt-auto">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-4">
          <p className="text-center text-sm text-slate-500">
            Life Admin Agent — Hackathon Demo | Human-in-the-loop approval + Tamper-evident audit trail
          </p>
        </div>
      </footer>
    </div>
  )
}
