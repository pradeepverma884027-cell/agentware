import { createContext, useContext, useCallback, useMemo, ReactNode } from 'react'
import { ClerkProvider, useAuth as useClerkAuth, useUser as useClerkUser } from '@clerk/clerk-react'

const rawKey = (import.meta.env.VITE_CLERK_PUBLISHABLE_KEY || '').trim()
export const CLERK_PUBLISHABLE_KEY = rawKey
export const IS_DEMO_MODE = !rawKey || rawKey === 'pk_test_demo'

export interface AppAuthContextValue {
  isDemoMode: boolean
  isLoaded: boolean
  isSignedIn: boolean
  userId: string | null
  userName: string
  userEmail: string | null
  getToken: () => Promise<string>
  signOut: () => Promise<void>
}

const AppAuthContext = createContext<AppAuthContextValue | null>(null)

function DemoAuthBridge({ children }: { children: ReactNode }) {
  const getToken = useCallback(async () => 'demo-token', [])
  const signOut = useCallback(async () => {}, [])

  const value = useMemo<AppAuthContextValue>(
    () => ({
      isDemoMode: true,
      isLoaded: true,
      isSignedIn: true,
      userId: 'demo_user_123',
      userName: 'Demo User',
      userEmail: 'demo@example.com',
      getToken,
      signOut,
    }),
    [getToken, signOut],
  )

  return (
    <AppAuthContext.Provider value={value}>
      {children}
    </AppAuthContext.Provider>
  )
}

function ClerkAuthBridge({ children }: { children: ReactNode }) {
  const { isLoaded, isSignedIn, userId, getToken: clerkGetToken, signOut: clerkSignOut } = useClerkAuth()
  const { user } = useClerkUser()

  const userEmail = user?.primaryEmailAddress?.emailAddress ?? null
  const userName = user?.fullName || user?.firstName || userEmail || 'User'

  const getToken = useCallback(async () => (await clerkGetToken()) ?? '', [clerkGetToken])
  const signOut = useCallback(async () => {
    await clerkSignOut()
  }, [clerkSignOut])

  const value = useMemo<AppAuthContextValue>(
    () => ({
      isDemoMode: false,
      isLoaded,
      isSignedIn: Boolean(isSignedIn),
      userId: userId ?? null,
      userName,
      userEmail,
      getToken,
      signOut,
    }),
    [isLoaded, isSignedIn, userId, userName, userEmail, getToken, signOut],
  )

  return (
    <AppAuthContext.Provider value={value}>
      {children}
    </AppAuthContext.Provider>
  )
}

export function AppAuthProvider({ children }: { children: ReactNode }) {
  if (IS_DEMO_MODE) {
    return <DemoAuthBridge>{children}</DemoAuthBridge>
  }

  return (
    <ClerkProvider publishableKey={CLERK_PUBLISHABLE_KEY}>
      <ClerkAuthBridge>{children}</ClerkAuthBridge>
    </ClerkProvider>
  )
}

export function useAppAuth(): AppAuthContextValue {
  const context = useContext(AppAuthContext)
  if (!context) {
    throw new Error('useAppAuth must be used within an AppAuthProvider')
  }
  return context
}
