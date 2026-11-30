const toBase64Url = (value: ArrayBuffer): string =>
  btoa(String.fromCharCode(...new Uint8Array(value))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '')

const fromBase64Url = (value: string): Uint8Array<ArrayBuffer> => {
  const base64 = value.replace(/-/g, '+').replace(/_/g, '/')
  const raw = atob(base64 + '='.repeat((4 - base64.length % 4) % 4))
  const bytes = new Uint8Array(new ArrayBuffer(raw.length))
  for (let index = 0; index < raw.length; index += 1) bytes[index] = raw.charCodeAt(index)
  return bytes
}

const apiError = async (response: Response, fallback: string) => {
  const body = await response.json().catch(() => ({}))
  throw new Error(body.detail || fallback)
}

export interface PasskeyAssertion {
  credential_id: string
  client_data_json: string
  authenticator_data: string
  signature: string
}

export async function registerPasskey(api: string, token: string): Promise<void> {
  if (!window.isSecureContext || !navigator.credentials) throw new Error('Passkeys require HTTPS or localhost. Open the app at http://localhost rather than its LAN IP.')
  const optionsResponse = await fetch(`${api}/me/webauthn/registration-options`, { method: 'POST', headers: { Authorization: `Bearer ${token}` } })
  if (!optionsResponse.ok) await apiError(optionsResponse, 'Could not start passkey registration')
  const options = await optionsResponse.json()
  const credential = await navigator.credentials.create({ publicKey: {
    challenge: fromBase64Url(options.challenge),
    rp: options.rp,
    user: { ...options.user, id: fromBase64Url(options.user.id) },
    pubKeyCredParams: options.pubKeyCredParams,
    timeout: options.timeout,
    attestation: options.attestation,
    authenticatorSelection: options.authenticatorSelection,
  } }) as PublicKeyCredential | null
  if (!credential) throw new Error('Passkey registration was cancelled')
  const response = credential.response as AuthenticatorAttestationResponse & {
    getPublicKey?: () => ArrayBuffer | null
    getPublicKeyAlgorithm?: () => number
    getAuthenticatorData?: () => ArrayBuffer
  }
  const publicKey = response.getPublicKey?.()
  const authenticatorData = response.getAuthenticatorData?.()
  if (!publicKey || !authenticatorData || !response.getPublicKeyAlgorithm) {
    throw new Error('This browser cannot export the passkey public key needed for local verification. Try current Chrome or Edge.')
  }
  const verify = await fetch(`${api}/me/webauthn/registration-verify`, {
    method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify({ credential_id: credential.id, client_data_json: toBase64Url(response.clientDataJSON), authenticator_data: toBase64Url(authenticatorData), public_key_der: toBase64Url(publicKey), algorithm: response.getPublicKeyAlgorithm() }),
  })
  if (!verify.ok) await apiError(verify, 'Passkey registration failed')
}

export async function requestPasskeyAssertion(api: string, token: string): Promise<PasskeyAssertion> {
  if (!window.isSecureContext || !navigator.credentials) throw new Error('Passkeys require HTTPS or localhost. Open the app at http://localhost rather than its LAN IP.')
  const optionsResponse = await fetch(`${api}/me/webauthn/authentication-options`, { method: 'POST', headers: { Authorization: `Bearer ${token}` } })
  if (!optionsResponse.ok) await apiError(optionsResponse, 'Could not start passkey authentication')
  const options = await optionsResponse.json()
  const credential = await navigator.credentials.get({ publicKey: {
    challenge: fromBase64Url(options.challenge),
    rpId: options.rpId,
    timeout: options.timeout,
    userVerification: options.userVerification,
    allowCredentials: (options.allowCredentials || []).map((item: { type: string; id: string }) => ({ type: item.type, id: fromBase64Url(item.id) })),
  } }) as PublicKeyCredential | null
  if (!credential) throw new Error('Passkey authentication was cancelled')
  const response = credential.response as AuthenticatorAssertionResponse
  return {
    credential_id: credential.id,
    client_data_json: toBase64Url(response.clientDataJSON),
    authenticator_data: toBase64Url(response.authenticatorData),
    signature: toBase64Url(response.signature),
  }
}

export async function verifyPasskeyAssertion(api: string, token: string, assertion: PasskeyAssertion): Promise<void> {
  const response = await fetch(`${api}/me/webauthn/authentication-verify`, {
    method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify(assertion),
  })
  if (!response.ok) await apiError(response, 'Passkey verification failed')
}
