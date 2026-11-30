import { useState, useEffect, useRef, useCallback } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import {
  ChevronLeft,
  FileText,
  CheckCircle,
  Loader2,
  Download,
  AlertTriangle,
  Edit2,
  Search,
  Sparkles,
  Upload,
  Wand2,
  RotateCcw,
  FileCheck,
} from 'lucide-react'
import {
  PDFDocument,
  PDFFont,
  PDFTextField,
  PDFCheckBox,
  PDFDropdown,
  rgb,
  StandardFonts,
} from 'pdf-lib'
import { LoadingSpinner } from '../components/LoadingSpinner'
import { API_BASE_URL } from '../config/api'
import { useAppAuth } from '../context/AppAuthContext'
import type { FormField, FormFillSession, MeResponse, UserProfile } from '../types/api'

const WINANSI_EXTRA_CODEPOINTS = new Set([
  338, 339, 352, 353, 376, 381, 382, 402, 710, 732, 8211, 8212, 8216, 8217, 8218,
  8220, 8221, 8222, 8224, 8225, 8226, 8230, 8240, 8249, 8250, 8364, 8482,
])

const UNICODE_TO_WINANSI_REPLACEMENTS: Array<[RegExp, string]> = [
  [/\r\n?/g, '\n'],
  [/\t/g, ' '],
  [/\u00a0/g, ' '],
  [/\u2192/g, '->'],
  [/\u2190/g, '<-'],
  [/\u2194/g, '<->'],
  [/\u03c3/g, 'sigma'],
  [/\u03a3/g, 'Sigma'],
  [/\u20b9/g, 'INR '],
  [/\u20bf/g, 'BTC '],
  [/[\u2018\u2019]/g, "'"],
  [/[\u201c\u201d]/g, '"'],
  [/[\u2013\u2014\u2212]/g, '-'],
  [/\u2026/g, '...'],
  [/\u2264/g, '<='],
  [/\u2265/g, '>='],
  [/\u2260/g, '!='],
  [/\u00d7/g, 'x'],
  [/\u00f7/g, '/'],
  [/[\u2713\u2714]/g, 'OK'],
  [/[\u2717\u2718]/g, 'X'],
]

export function sanitizeWinAnsi(text: string): string {
  let normalized = text
  for (const [pattern, replacement] of UNICODE_TO_WINANSI_REPLACEMENTS) {
    normalized = normalized.replace(pattern, replacement)
  }

  let out = ''
  for (const ch of normalized) {
    const cp = ch.codePointAt(0)
    if (cp === undefined) continue
    if (
      cp === 10 ||
      (cp >= 32 && cp <= 126) ||
      (cp >= 160 && cp <= 255) ||
      WINANSI_EXTRA_CODEPOINTS.has(cp)
    ) {
      out += ch
    }
  }
  return out
}

function wrapWinAnsiLines(
  text: string,
  font: PDFFont,
  fontSize: number,
  maxWidth: number,
): string[] {
  const sanitized = sanitizeWinAnsi(text)
  const paragraphs = sanitized.split('\n')
  const lines: string[] = []

  for (const paragraph of paragraphs) {
    if (!paragraph) {
      lines.push('')
      continue
    }

    const words = paragraph.split(/(\s+)/)
    let currentLine = ''

    for (const token of words) {
      if (!token) continue
      const candidate = currentLine + token
      if (font.widthOfTextAtSize(candidate, fontSize) <= maxWidth) {
        currentLine = candidate
        continue
      }

      if (currentLine.trimEnd()) {
        lines.push(currentLine.trimEnd())
        currentLine = ''
      }

      const trimmedToken = token.trimStart()
      if (!trimmedToken) continue

      if (font.widthOfTextAtSize(trimmedToken, fontSize) <= maxWidth) {
        currentLine = trimmedToken
      } else {
        // Hard-wrap single overly long token character by character
        let chunk = ''
        for (const ch of trimmedToken) {
          const nextChunk = chunk + ch
          if (chunk && font.widthOfTextAtSize(nextChunk, fontSize) > maxWidth) {
            lines.push(chunk)
            chunk = ch
          } else {
            chunk = nextChunk
          }
        }
        currentLine = chunk
      }
    }

    if (currentLine) {
      lines.push(currentLine.trimEnd())
    }
  }

  return lines.length > 0 ? lines : ['-']
}

function normalizeKey(key: string): string {
  return key.toLowerCase().replace(/[^a-z0-9]/g, '')
}

function autofillFromProfile(
  fieldName: string,
  profile: UserProfile,
  meData: MeResponse | null,
): { value: string; source: string; confidence: number } | null {
  const norm = normalizeKey(fieldName)
  const fullName = profile.name || meData?.name || ''
  const email = profile.email || meData?.email || ''

  const mapping: Array<[string[], string | null | undefined]> = [
    [['patientname', 'applicantname', 'fullname', 'name', 'signature', 'patientsignature', 'applicantsignature'], fullName],
    [['dateofbirth', 'dob', 'birthdate'], profile.dob],
    [['policynumber', 'insuranceid', 'policyno', 'memberid'], profile.policy_number],
    [['licensenumber', 'driverlicense', 'driverslicense', 'licenseno'], profile.license_number],
    [['address', 'streetaddress', 'homeaddress'], profile.address],
    [['phone', 'phonenumber', 'telephone', 'mobile'], profile.phone],
    [['email', 'emailaddress'], email],
    [['ssnlast4', 'ssn'], profile.ssn_last4],
  ]

  for (const [aliases, val] of mapping) {
    if (aliases.includes(norm) && val && String(val).trim()) {
      return { value: String(val), source: 'profile', confidence: 0.95 }
    }
  }

  for (const [k, v] of Object.entries(profile)) {
    if (v && normalizeKey(k) === norm) {
      return { value: String(v), source: 'profile', confidence: 0.92 }
    }
  }

  return null
}

function uint8ArrayToBase64(bytes: Uint8Array): string {
  const chunkSize = 0x8000
  let binary = ''
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const chunk = bytes.subarray(i, i + chunkSize)
    binary += String.fromCharCode(...chunk)
  }
  return btoa(binary)
}

export function FormFill() {
  const { taskId } = useParams<{ taskId: string }>()
  const { getToken } = useAppAuth()
  const navigate = useNavigate()
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const [task, setTask] = useState<FormFillSession | null>(null)
  const [userProfile, setUserProfile] = useState<UserProfile>({})
  const [meData, setMeData] = useState<MeResponse | null>(null)
  const [fields, setFields] = useState<FormField[]>([])
  const [editedFields, setEditedFields] = useState<Record<string, string>>({})

  const [uploadedPdfBytes, setUploadedPdfBytes] = useState<Uint8Array | null>(null)
  const [uploadedFileName, setUploadedFileName] = useState<string | null>(null)
  const [acroFormFieldNames, setAcroFormFieldNames] = useState<string[]>([])
  const [isDragging, setIsDragging] = useState(false)

  const [isLoading, setIsLoading] = useState(true)
  const [isFilling, setIsFilling] = useState(false)
  const [isExtractingVision, setIsExtractingVision] = useState(false)
  const [visionNotice, setVisionNotice] = useState<string | null>(null)
  const [filledPdfBlob, setFilledPdfBlob] = useState<Blob | null>(null)
  const [isCompleted, setIsCompleted] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [activeField, setActiveField] = useState<string | null>(null)

  const loadTask = useCallback(async () => {
    if (!taskId) return
    setIsLoading(true)
    setError(null)

    try {
      const token = await getToken()
      const headers = { Authorization: `Bearer ${token}` }

      const [formsRes, meRes] = await Promise.all([
        fetch(`${API_BASE_URL}/forms/${taskId}`, { headers }),
        fetch(`${API_BASE_URL}/me`, { headers }).catch(() => null),
      ])

      let fetchedMe: MeResponse | null = null
      let profile: UserProfile = {}
      if (meRes && meRes.ok) {
        fetchedMe = await meRes.json()
        profile = fetchedMe?.profile || {}
        setMeData(fetchedMe)
        setUserProfile(profile)
      }

      if (!formsRes.ok) {
        const err = await formsRes.json().catch(() => ({}))
        throw new Error(err.detail || `Form session not found (${formsRes.status})`)
      }

      const data: FormFillSession = await formsRes.json()
      setTask(data)

      const rawFields = Array.isArray(data.fields) ? data.fields : []
      const hydratedFields: FormField[] = rawFields.map((raw, idx) => {
        const coord = data.field_map?.[raw.field_name]
        const profileMatch = autofillFromProfile(raw.field_name, profile, fetchedMe)
        const value = raw.value && raw.value.trim() ? raw.value : (profileMatch?.value ?? '')
        const source = raw.source || (profileMatch ? 'profile' : 'template')
        const confidence =
          typeof raw.confidence === 'number'
            ? raw.confidence
            : profileMatch
              ? profileMatch.confidence
              : value
                ? 0.85
                : 0.7

        return {
          field_name: raw.field_name,
          value,
          confidence,
          source,
          page: raw.page ?? coord?.page ?? 0,
          x: raw.x ?? coord?.x ?? 100,
          y: raw.y ?? coord?.y ?? 150 + idx * 35,
        }
      })

      setFields(hydratedFields)
      setEditedFields({})
      setFilledPdfBlob(null)
      setIsCompleted(data.status?.toLowerCase() === 'completed')
    } catch (err) {
      console.error('Failed to load form task:', err)
      setError(err instanceof Error ? err.message : 'Failed to load form task')
    } finally {
      setIsLoading(false)
    }
  }, [taskId, getToken])

  useEffect(() => {
    void loadTask()
  }, [loadTask])

  const handlePdfFile = async (file: File) => {
    const isPdf =
      file.type === 'application/pdf' || file.name.toLowerCase().endsWith('.pdf')
    if (!isPdf) {
      setError('Please upload a valid .pdf file.')
      return
    }

    setError(null)
    setVisionNotice(null)

    try {
      const bytes = new Uint8Array(await file.arrayBuffer())
      const pdfDoc = await PDFDocument.load(bytes, { ignoreEncryption: true })
      const form = pdfDoc.getForm()
      const detectedAcroFields = form.getFields()
      const acroNames = detectedAcroFields.map((f) => f.getName())

      setUploadedPdfBytes(bytes)
      setUploadedFileName(file.name)
      setAcroFormFieldNames(acroNames)
      setFilledPdfBlob(null)

      if (acroNames.length > 0) {
        setFields((prev) => {
          const byName = new Map<string, FormField>()
          prev.forEach((f) => byName.set(f.field_name, f))

          acroNames.forEach((name, idx) => {
            if (!byName.has(name)) {
              const profileMatch = autofillFromProfile(name, userProfile, meData)
              byName.set(name, {
                field_name: name,
                value: profileMatch?.value ?? '',
                confidence: profileMatch?.confidence ?? 0.85,
                source: profileMatch ? 'profile' : 'acroform',
                page: 0,
                x: 100,
                y: 150 + idx * 30,
              })
            }
          })

          return Array.from(byName.values())
        })
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not parse uploaded PDF')
    }
  }

  const handleFileInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (file) {
      void handlePdfFile(file)
    }
  }

  const handleDrop = (e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    setIsDragging(false)
    const file = e.dataTransfer.files?.[0]
    if (file) {
      void handlePdfFile(file)
    }
  }

  const handleExtractVision = async () => {
    setIsExtractingVision(true)
    setVisionNotice(null)
    setError(null)

    try {
      const token = await getToken()
      const payload: Record<string, unknown> = {
        session_id: taskId,
        form_type: task?.form_type || 'insurance_claim',
        file_name: uploadedFileName,
      }
      if (uploadedPdfBytes) {
        payload.pdf_base64 = uint8ArrayToBase64(uploadedPdfBytes)
      }

      const response = await fetch(`${API_BASE_URL}/forms/extract-vision`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify(payload),
      })

      if (!response.ok) {
        const err = await response.json().catch(() => ({}))
        setVisionNotice(
          err.detail ||
            'GPT-4o Vision extraction is not configured (set OPENAI_API_KEY) — continue with manual / AcroForm editing.',
        )
        return
      }

      const data = await response.json()
      const extractedList: Array<{ field_name: string; value?: string; confidence?: number }> =
        Array.isArray(data.fields)
          ? data.fields
          : data.extracted_fields && typeof data.extracted_fields === 'object'
            ? Object.entries(data.extracted_fields).map(([k, v]) => ({
                field_name: k,
                value: String(v ?? ''),
                confidence: 0.88,
              }))
            : []

      if (extractedList.length > 0) {
        setFields((prev) => {
          const map = new Map(prev.map((f) => [f.field_name, f]))
          extractedList.forEach((ext, idx) => {
            const existing = map.get(ext.field_name)
            if (existing) {
              map.set(ext.field_name, {
                ...existing,
                value: ext.value ?? existing.value,
                confidence: ext.confidence ?? existing.confidence,
                source: 'vision',
              })
            } else {
              map.set(ext.field_name, {
                field_name: ext.field_name,
                value: ext.value ?? '',
                confidence: ext.confidence ?? 0.85,
                source: 'vision',
                page: 0,
                x: 100,
                y: 150 + idx * 30,
              })
            }
          })
          return Array.from(map.values())
        })
        setVisionNotice(
          data.message || `Extracted ${extractedList.length} fields via GPT-4o Vision.`,
        )
      } else {
        setVisionNotice(
          data.message ||
            'Vision endpoint responded with fallback template — review and edit fields below.',
        )
      }
    } catch (err) {
      setVisionNotice(
        err instanceof Error
          ? err.message
          : 'Vision extraction unavailable — continue with manual / AcroForm editing.',
      )
    } finally {
      setIsExtractingVision(false)
    }
  }

  const handleFillPdf = async () => {
    setIsFilling(true)
    setError(null)

    try {
      const mergedFields = fields.map((f) => ({
        ...f,
        value: editedFields[f.field_name] ?? f.value,
      }))

      let pdfDoc: PDFDocument
      let appendSummaryPage = true

      if (uploadedPdfBytes) {
        pdfDoc = await PDFDocument.load(uploadedPdfBytes, { ignoreEncryption: true })

        if (acroFormFieldNames.length > 0) {
          const form = pdfDoc.getForm()
          const normalizedLookup = new Map<string, FormField>()
          mergedFields.forEach((f) => {
            normalizedLookup.set(f.field_name, f)
            normalizedLookup.set(normalizeKey(f.field_name), f)
          })

          let filledAcroCount = 0
          for (const pdfField of form.getFields()) {
            const name = pdfField.getName()
            const matched =
              normalizedLookup.get(name) || normalizedLookup.get(normalizeKey(name))
            if (!matched) continue

            if (pdfField instanceof PDFTextField) {
              pdfField.setText(sanitizeWinAnsi(matched.value || ''))
              filledAcroCount += 1
            } else if (pdfField instanceof PDFCheckBox) {
              if (['true', 'yes', '1', 'x', 'checked'].includes((matched.value || '').toLowerCase())) {
                pdfField.check()
              } else {
                pdfField.uncheck()
              }
              filledAcroCount += 1
            } else if (pdfField instanceof PDFDropdown) {
              const options = pdfField.getOptions()
              if (options.includes(matched.value)) {
                pdfField.select(matched.value)
                filledAcroCount += 1
              }
            }
          }
          // Append summary page only if there are extra unmapped fields
          appendSummaryPage = filledAcroCount < mergedFields.length
        }
      } else {
        pdfDoc = await PDFDocument.create()
      }

      if (appendSummaryPage) {
        const font = await pdfDoc.embedFont(StandardFonts.Helvetica)
        const fontBold = await pdfDoc.embedFont(StandardFonts.HelveticaBold)
        const footerText = sanitizeWinAnsi('Generated by Life Admin Agent - Client-side pdf-lib fill')

        const drawFooter = (targetPage: typeof page) => {
          targetPage.drawText(footerText, {
            x: 50,
            y: 40,
            size: 8,
            font,
            color: rgb(0.5, 0.5, 0.5),
          })
        }

        let page = pdfDoc.addPage([612, 792]) // US Letter
        const formTitle = sanitizeWinAnsi(
          `${(task?.form_type || 'insurance_claim').replace(/_/g, ' ').toUpperCase()} - Filled Form`,
        )

        page.drawText(formTitle, {
          x: 50,
          y: 730,
          size: 16,
          font: fontBold,
          color: rgb(0.1, 0.1, 0.1),
        })

        if (uploadedFileName) {
          page.drawText(sanitizeWinAnsi(`Source PDF: ${uploadedFileName}`), {
            x: 50,
            y: 710,
            size: 9,
            font,
            color: rgb(0.4, 0.4, 0.4),
          })
        }

        let yPos = 670

        for (const field of mergedFields) {
          if (yPos < 100) {
            drawFooter(page)
            page = pdfDoc.addPage([612, 792])
            yPos = 730
          }

          page.drawText(sanitizeWinAnsi(field.field_name.replace(/_/g, ' ').toUpperCase() + ':'), {
            x: 50,
            y: yPos,
            size: 10,
            font: fontBold,
            color: rgb(0.3, 0.3, 0.3),
          })

          const confidenceColor =
            field.confidence >= 0.9
              ? rgb(0.1, 0.6, 0.1)
              : field.confidence >= 0.8
                ? rgb(0.8, 0.6, 0)
                : rgb(0.7, 0.1, 0.1)

          const rawDisplayValue = sanitizeWinAnsi(field.value || '-') || '-'
          const valueLines = wrapWinAnsiLines(rawDisplayValue, font, 12, 355)

          let valueY = yPos - 18
          for (let i = 0; i < valueLines.length; i += 1) {
            if (valueY < 70) {
              drawFooter(page)
              page = pdfDoc.addPage([612, 792])
              valueY = 730
            }

            if (valueLines[i]) {
              page.drawText(valueLines[i], {
                x: 50,
                y: valueY,
                size: 12,
                font,
                color: rgb(0.1, 0.1, 0.1),
              })
            }

            if (i === 0) {
              page.drawText(sanitizeWinAnsi(`${Math.round(field.confidence * 100)}%`), {
                x: 420,
                y: valueY,
                size: 8,
                font,
                color: confidenceColor,
              })

              page.drawText(sanitizeWinAnsi(field.source), {
                x: 470,
                y: valueY,
                size: 8,
                font,
                color: rgb(0.5, 0.5, 0.5),
              })
            }

            valueY -= 15
          }

          yPos = valueY - 13
        }

        drawFooter(page)
      }

      const pdfBytes = await pdfDoc.save()
      const blob = new Blob([new Uint8Array(pdfBytes)], { type: 'application/pdf' })

      // Persist completion to backend audit trail
      if (taskId) {
        const token = await getToken()
        const fieldValues = Object.fromEntries(
          mergedFields.map((f) => [f.field_name, f.value]),
        )
        const completeRes = await fetch(`${API_BASE_URL}/forms/${taskId}/complete`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({ field_values: fieldValues }),
        })
        if (!completeRes.ok) {
          const err = await completeRes.json().catch(() => ({}))
          throw new Error(err.detail || 'Failed to record form completion')
        }
        setIsCompleted(true)
      }

      setFilledPdfBlob(blob)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to fill PDF')
    } finally {
      setIsFilling(false)
    }
  }

  const handleDownload = () => {
    if (!filledPdfBlob) return

    const url = URL.createObjectURL(filledPdfBlob)
    const a = document.createElement('a')
    a.href = url
    a.download = `filled_${task?.form_type || 'form'}_${taskId?.slice(0, 8) || 'doc'}.pdf`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  }

  const handleFieldChange = (fieldName: string, value: string) => {
    setEditedFields((prev) => ({ ...prev, [fieldName]: value }))
  }

  const getConfidenceColor = (confidence: number) => {
    if (confidence >= 0.9) return 'bg-green-100 text-green-800'
    if (confidence >= 0.8) return 'bg-yellow-100 text-yellow-800'
    return 'bg-red-100 text-red-800'
  }

  const getSourceLabel = (source: string) => {
    const labels: Record<string, string> = {
      profile: 'Profile',
      document: 'Document',
      user_input: 'Manual',
      inferred: 'Inferred',
      acroform: 'AcroForm',
      vision: 'GPT-4o Vision',
      template: 'Template',
    }
    return labels[source] || source
  }

  if (isLoading) {
    return (
      <div className="flex items-center justify-center h-64">
        <LoadingSpinner size="lg" />
      </div>
    )
  }

  const formattedFormType = (task?.form_type || 'insurance_claim')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase())

  return (
    <div className="max-w-4xl mx-auto space-y-6 animate-fadeIn">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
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
            <div className="flex items-center gap-2">
              <h1 className="text-2xl font-bold text-slate-900">Form Fill — {formattedFormType}</h1>
              {isCompleted && (
                <span className="px-2.5 py-0.5 text-xs font-medium bg-green-100 text-green-800 rounded-full">
                  Completed
                </span>
              )}
            </div>
            <p className="text-slate-600">
              Upload a PDF (AcroForm or flat), review profile-filled fields, download completed PDF
            </p>
          </div>
        </div>
      </div>

      {/* Upload / Preview Area */}
      <div className="bg-white rounded-xl border border-slate-200 p-6">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <h2 className="text-lg font-semibold text-slate-900 flex items-center gap-2">
            <FileText className="w-5 h-5 text-blue-600" />
            PDF Upload &amp; Preview
          </h2>
          {uploadedFileName && (
            <span className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-medium bg-blue-50 text-blue-800 border border-blue-200">
              <FileCheck className="w-3.5 h-3.5" />
              {uploadedFileName} •{' '}
              {acroFormFieldNames.length > 0
                ? `${acroFormFieldNames.length} AcroForm fields detected`
                : 'Flat PDF — Summary Page Fill'}
            </span>
          )}
        </div>

        {!filledPdfBlob ? (
          <div
            onDragOver={(e) => {
              e.preventDefault()
              setIsDragging(true)
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={handleDrop}
            className={`border-2 border-dashed rounded-lg p-10 text-center transition-colors ${
              isDragging
                ? 'border-blue-500 bg-blue-50'
                : 'border-slate-300 hover:border-slate-400'
            }`}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept="application/pdf,.pdf"
              onChange={handleFileInputChange}
              className="hidden"
              aria-label="Upload PDF form"
            />
            <Upload className="w-12 h-12 text-slate-400 mx-auto mb-3" />
            <h3 className="text-lg font-medium text-slate-900 mb-1">
              {uploadedFileName ? `Loaded: ${uploadedFileName}` : 'Upload a PDF Form (Optional)'}
            </h3>
            <p className="text-sm text-slate-500 mb-5">
              Drag &amp; drop a PDF here, or choose a file to detect AcroForm fields client-side.
            </p>

            <div className="flex flex-wrap items-center justify-center gap-3">
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="inline-flex items-center gap-2 px-4 py-2.5 bg-white border border-slate-300 text-slate-700 rounded-lg font-medium hover:bg-slate-50 transition-colors"
              >
                <Upload className="w-4 h-4" />
                {uploadedFileName ? 'Replace PDF' : 'Choose PDF File'}
              </button>

              <button
                type="button"
                onClick={handleExtractVision}
                disabled={isExtractingVision}
                className="inline-flex items-center gap-2 px-4 py-2.5 bg-indigo-50 border border-indigo-200 text-indigo-700 rounded-lg font-medium hover:bg-indigo-100 transition-colors disabled:opacity-50"
              >
                {isExtractingVision ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" />
                    Extracting...
                  </>
                ) : (
                  <>
                    <Wand2 className="w-4 h-4" />
                    Extract Fields with GPT-4o Vision
                  </>
                )}
              </button>
            </div>

            {visionNotice && (
              <div className="mt-4 p-3 bg-indigo-50 border border-indigo-200 rounded-lg text-xs text-indigo-900 text-left max-w-xl mx-auto">
                {visionNotice}
              </div>
            )}

            <div className="mt-6 pt-6 border-t border-slate-200">
              <button
                type="button"
                onClick={handleFillPdf}
                disabled={isFilling || fields.length === 0}
                className="bg-blue-600 text-white px-6 py-3 rounded-lg font-medium hover:bg-blue-700 transition-colors disabled:opacity-50 flex items-center justify-center gap-2 mx-auto"
              >
                {isFilling ? (
                  <>
                    <Loader2 className="w-5 h-5 animate-spin" />
                    Generating PDF...
                  </>
                ) : (
                  <>
                    <Search className="w-5 h-5" />
                    Auto-Fill {fields.length} Fields &amp; Generate PDF
                  </>
                )}
              </button>
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-4">
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 bg-green-100 rounded-lg flex items-center justify-center">
                  <CheckCircle className="w-5 h-5 text-green-600" />
                </div>
                <div>
                  <h3 className="font-semibold text-slate-900">Form Filled Successfully</h3>
                  <p className="text-sm text-slate-500">
                    {fields.length} fields filled from profile &amp; user input
                    {isCompleted ? ' • Recorded in audit trail' : ''}
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setFilledPdfBlob(null)}
                  className="px-3 py-2 border border-slate-300 text-slate-700 rounded-lg font-medium hover:bg-slate-50 transition-colors flex items-center gap-1.5 text-sm"
                >
                  <RotateCcw className="w-4 h-4" />
                  Edit / Fill Another
                </button>
                <button
                  type="button"
                  onClick={handleDownload}
                  className="bg-blue-600 text-white px-4 py-2 rounded-lg font-medium hover:bg-blue-700 transition-colors flex items-center gap-2 text-sm"
                >
                  <Download className="w-4 h-4" />
                  Download PDF
                </button>
              </div>
            </div>

            {/* Field list with confidence badges */}
            <div className="border-t border-slate-200 pt-4">
              <h4 className="font-medium text-slate-900 mb-3">Filled Fields</h4>
              <div className="space-y-2 max-h-96 overflow-y-auto">
                {fields.map((field, index) => {
                  const displayValue = editedFields[field.field_name] ?? field.value
                  const isEdited = editedFields[field.field_name] !== undefined

                  return (
                    <div
                      key={field.field_name}
                      className="bg-slate-50 rounded-lg p-3 flex items-center gap-3 hover:bg-slate-100 transition-colors"
                    >
                      <div className="w-8 h-8 bg-blue-100 rounded flex items-center justify-center text-blue-600 font-medium text-sm">
                        {index + 1}
                      </div>
                      <div className="flex-1 min-w-0">
                        <p className="font-medium text-slate-900 truncate">
                          {field.field_name.replace(/_/g, ' ')}
                        </p>
                        <p className="text-sm text-slate-600 truncate">{displayValue || '—'}</p>
                      </div>
                      <span
                        className={`px-2 py-1 text-xs font-medium rounded-full ${getConfidenceColor(field.confidence)}`}
                      >
                        {Math.round(field.confidence * 100)}%
                      </span>
                      <span className="px-2 py-1 text-xs text-slate-500 bg-white border border-slate-200 rounded">
                        {getSourceLabel(field.source)}
                      </span>
                      {isEdited && (
                        <span className="px-2 py-1 text-xs text-blue-600 bg-blue-50 rounded font-medium">
                          Edited
                        </span>
                      )}
                    </div>
                  )
                })}
              </div>
            </div>
          </div>
        )}

        {error && (
          <div className="mt-4 bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg flex items-center gap-2">
            <AlertTriangle className="w-5 h-5 flex-shrink-0" />
            <span>{error}</span>
          </div>
        )}
      </div>

      {/* Editable Fields Panel */}
      {!filledPdfBlob && fields.length > 0 && (
        <div className="bg-white rounded-xl border border-slate-200 p-6">
          <h2 className="text-lg font-semibold text-slate-900 mb-4 flex items-center gap-2">
            <Edit2 className="w-5 h-5 text-blue-600" />
            Review &amp; Edit {fields.length} Fields Before Filling
          </h2>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {fields.map((field) => (
              <div key={field.field_name} className="space-y-1">
                <label className="block text-sm font-medium text-slate-700">
                  {field.field_name.replace(/_/g, ' ')}
                  <span
                    className={`ml-2 px-1.5 py-0.5 text-xs font-medium rounded ${getConfidenceColor(field.confidence)}`}
                  >
                    {Math.round(field.confidence * 100)}%
                  </span>
                  <span className="ml-2 text-xs text-slate-500">
                    ({getSourceLabel(field.source)})
                  </span>
                </label>
                <input
                  type="text"
                  value={editedFields[field.field_name] ?? field.value}
                  onChange={(e) => handleFieldChange(field.field_name, e.target.value)}
                  onFocus={() => setActiveField(field.field_name)}
                  onBlur={() => setActiveField(null)}
                  className={`w-full px-3 py-2 border rounded-lg text-sm transition-colors ${
                    activeField === field.field_name
                      ? 'border-blue-500 ring-2 ring-blue-500/20'
                      : 'border-slate-300 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20'
                  }`}
                />
              </div>
            ))}
          </div>

          <div className="mt-6 pt-6 border-t border-slate-200">
            <button
              type="button"
              onClick={handleFillPdf}
              disabled={isFilling}
              className="w-full bg-blue-600 text-white py-3 px-6 rounded-lg font-medium hover:bg-blue-700 transition-colors disabled:opacity-50 flex items-center justify-center gap-2"
            >
              {isFilling ? (
                <>
                  <Loader2 className="w-5 h-5 animate-spin" />
                  Filling PDF...
                </>
              ) : (
                <>
                  <Search className="w-5 h-5" />
                  Fill &amp; Generate PDF
                </>
              )}
            </button>
          </div>
        </div>
      )}

      {/* Info Panel */}
      <div className="bg-blue-50 border border-blue-200 rounded-xl p-6">
        <h3 className="font-semibold text-blue-900 mb-3 flex items-center gap-2">
          <Sparkles className="w-5 h-5" />
          How It Works
        </h3>
        <ul className="space-y-2 text-sm text-blue-800">
          <li className="flex items-center gap-2">
            • <strong>Client-side PDF fill:</strong> AcroForm &amp; PDF generation runs in your browser (<code className="text-xs bg-blue-100 px-1 rounded">pdf-lib</code>)
          </li>
          <li className="flex items-center gap-2">
            • <strong>Profile autofill:</strong> Fields automatically hydrate from your Settings profile (<code className="text-xs bg-blue-100 px-1 rounded">/api/v1/me</code>)
          </li>
          <li className="flex items-center gap-2">
            • <strong>GPT-4o Vision (optional):</strong> Extracts fields from uploaded PDFs when OpenAI Vision is configured
          </li>
          <li className="flex items-center gap-2">
            • <strong>Download only:</strong> You review and submit the completed PDF yourself
          </li>
        </ul>
      </div>
    </div>
  )
}
