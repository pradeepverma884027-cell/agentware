export interface UserProfile {
  name?: string
  email?: string
  address?: string
  phone?: string
  dob?: string
  ssn_last4?: string
  license_number?: string
  policy_number?: string
  default_account_id?: string | null
  [key: string]: string | null | undefined
}

export interface UserPreferences {
  per_transaction_cap: number
  daily_cap: number
  monthly_cap: number
  notify_email: boolean
  notify_push: boolean
}

export interface MeResponse {
  user_id: string
  email: string | null
  name: string | null
  profile: UserProfile
  preferences?: UserPreferences
}

export interface PlaidAccount {
  id: string
  name: string
  mask: string
  type: string
  balance_current: string
  balance_available?: string
}

export interface SafetyChecks {
  within_per_tx_cap: boolean
  within_daily_cap: boolean
  is_odd_amount: boolean
  is_new_payee_probation: boolean
  payee_payment_count: number
  injection_detected: boolean
  low_confidence?: boolean
  reasons?: string[]
}

export interface IngestDetectionResponse {
  detection_id?: string
  id?: string
  ingestion_id?: string
  merchant?: string
  category?: string
  amount_cents?: number
  due_date?: string | null
  account_hint?: string | null
  confidence?: number
  tier?: number
  status?: string
  review_reason?: string | null
  injection_detected?: boolean
  is_admin?: boolean
  message?: string
}

export interface TaskItem {
  id: string
  type: 'bill_pay' | 'form_fill'
  title?: string
  merchant: string
  category?: string
  amount_cents: number
  due_date: string | null
  status: string
  tier?: number
  review_reason?: string | null
  confidence: number
  created_at?: string | null
}

export interface PaymentIntent {
  id: string
  detection_id: string
  account_id: string
  amount_cents: number
  idempotency_key: string
  status: string
  billpay_link: string | null
  tier?: number
  hold_until?: string | null
  undo_expires_at?: string | null
  undo_seconds_remaining?: number
  safety_flags?: string[]
}

export interface DetectionDetail {
  id?: string
  detection_id?: string
  merchant: string
  category?: string
  amount_cents: number
  due_date: string | null
  account_hint: string | null
  account_id?: string | null
  confidence: number
  tier?: number
  status: string
  review_reason?: string | null
  hold_until?: string | null
  safety_checks?: SafetyChecks
  payment_intent?: PaymentIntent | null
}

export interface FormField {
  field_name: string
  value: string
  confidence: number
  source: string
  page: number
  x: number
  y: number
}

export interface FormFillSession {
  id: string
  form_type?: string
  fields?: Array<{
    field_name: string
    value?: string
    confidence?: number
    source?: string
    page?: number
    x?: number
    y?: number
  }>
  field_map?: Record<string, { page?: number; x?: number; y?: number }>
  status?: string
  created_at?: string | null
}

export interface AuditEntry {
  id: number
  entry_id: string
  prev_hash: string
  curr_hash: string
  action: string
  payload_json: Record<string, unknown>
  timestamp: string
}

export interface AuditVerifyResult {
  valid: boolean
  checked_entries: number
  broken_at: number | null
}

export interface DemoMetrics {
  detection_recall: number
  field_extraction_accuracy: number
  approval_flow_success: number | null
  false_positive_rate: number | null
  injection_block_rate?: number | null
  total_samples: number
  non_admin_samples?: number | null
  updated_at?: string | null
  categories?: Record<string, unknown>
}

export interface GmailStatus {
  configured: boolean
  connected: boolean
  email?: string | null
  message?: string
}
