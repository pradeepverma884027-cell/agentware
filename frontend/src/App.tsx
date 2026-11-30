import { Routes, Route, Navigate, Outlet } from 'react-router-dom'
import {
  SignedIn,
  SignedOut,
  RedirectToSignIn,
  ClerkLoading,
  ClerkLoaded,
} from '@clerk/clerk-react'
import { Layout } from './components/Layout'
import { LoadingSpinner } from './components/LoadingSpinner'
import { IS_DEMO_MODE } from './context/AppAuthContext'
import { Dashboard } from './pages/Dashboard'
import { Review } from './pages/Review'
import { FormFill } from './pages/FormFill'
import { Audit } from './pages/Audit'
import { Settings } from './pages/Settings'

function PrivateRoute() {
  if (IS_DEMO_MODE) {
    return <Outlet />
  }

  return (
    <>
      <ClerkLoading>
        <div className="min-h-screen flex items-center justify-center">
          <LoadingSpinner size="lg" />
        </div>
      </ClerkLoading>
      <ClerkLoaded>
        <SignedIn>
          <Outlet />
        </SignedIn>
        <SignedOut>
          <RedirectToSignIn />
        </SignedOut>
      </ClerkLoaded>
    </>
  )
}

export default function App() {
  return (
    <div className="min-h-screen bg-slate-50">
      <Routes>
        <Route element={<PrivateRoute />}>
          <Route path="/" element={<Layout><Dashboard /></Layout>} />
          <Route path="/review/:taskId" element={<Layout><Review /></Layout>} />
          <Route path="/forms/:taskId" element={<Layout><FormFill /></Layout>} />
          <Route path="/audit" element={<Layout><Audit /></Layout>} />
          <Route path="/settings" element={<Layout><Settings /></Layout>} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </div>
  )
}
