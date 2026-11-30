/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_CLERK_PUBLISHABLE_KEY: string
  readonly VITE_API_URL: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

interface Window {
  Plaid?: {
    create: (options: {
      token: string
      onSuccess: (publicToken: string, metadata: { institution?: { name?: string } | null }) => void
      onExit?: (error: { display_message?: string } | null) => void
    }) => { open: () => void; exit: () => void }
  }
}
