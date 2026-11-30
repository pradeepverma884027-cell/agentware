import { readFile, mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { PDFDocument, StandardFonts, rgb } from 'pdf-lib'

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const root = path.join(repo, 'dataset', 'prd_v6')
const rawDir = path.join(root, 'raw')
const truthDir = path.join(root, 'ground_truth')
const samples = JSON.parse(await readFile(path.join(root, 'samples.json'), 'utf8'))
await mkdir(rawDir, { recursive: true })
await mkdir(truthDir, { recursive: true })

for (const sample of samples) {
  const extension = sample.source === 'pdf' ? 'pdf' : sample.source === 'jpg' ? 'jpg' : 'eml'
  const filename = `${sample.id}.${extension}`
  if (sample.source === 'pdf') {
    const pdf = await PDFDocument.create()
    const page = pdf.addPage([612, 792])
    const font = await pdf.embedFont(StandardFonts.Helvetica)
    const bold = await pdf.embedFont(StandardFonts.HelveticaBold)
    page.drawText(sample.type.replaceAll('_', ' ').toUpperCase(), { x: 54, y: 738, size: 15, font: bold, color: rgb(0.08, 0.2, 0.43) })
    page.drawLine({ start: { x: 54, y: 722 }, end: { x: 558, y: 722 }, thickness: 1, color: rgb(0.2, 0.4, 0.75) })
    let y = 686
    for (const line of sample.text.split(/\r?\n/)) {
      page.drawText(line, { x: 54, y, size: 12, font, color: rgb(0.13, 0.16, 0.2) })
      y -= 23
    }
    page.drawText('Synthetic sample for Life Admin Agent PRD evaluation.', { x: 54, y: 48, size: 8, font, color: rgb(0.45, 0.48, 0.52) })
    await writeFile(path.join(rawDir, filename), await pdf.save())
  } else if (sample.source !== 'jpg') {
    await writeFile(path.join(rawDir, filename), `${sample.text}\n`)
  }
  await writeFile(path.join(truthDir, `${sample.id}.json`), `${JSON.stringify({
    sample_id: sample.id,
    type: sample.type,
    source_type: sample.source === 'docusign' ? 'docusign_link' : sample.source,
    raw_filename: filename,
    expected_tier: sample.tier,
    expected_detected: sample.tier > 0,
    expected_fields: sample.fields,
    sample_text: sample.text,
  }, null, 2)}\n`)
}
console.log(`Generated ${samples.length} mixed-source PRD sample records (${samples.filter(s => s.source === 'pdf').length} PDFs, ${samples.filter(s => s.source === 'eml' || s.source === 'docusign').length} email/link messages). The photo sample is stored separately as dataset/prd_v6/raw/20.jpg.`)
