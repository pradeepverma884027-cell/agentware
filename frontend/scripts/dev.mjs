import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

const frontendDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const projectDir = path.resolve(frontendDir, '..')
const backendDir = path.join(projectDir, 'backend')
const pythonVenv = path.join(backendDir, '.venv', 'Scripts', 'python.exe')
const python = existsSync(pythonVenv) ? pythonVenv : 'python'
const apiUrl = 'http://127.0.0.1:8001/health'
const children = new Set()
let shuttingDown = false

function start(command, args, options = {}) {
  const child = spawn(command, args, {
    cwd: options.cwd ?? frontendDir,
    stdio: 'inherit',
    env: process.env,
    shell: process.platform === 'win32' && command === 'python',
  })
  children.add(child)
  child.once('exit', () => children.delete(child))
  return child
}

async function apiIsReady() {
  try {
    const response = await fetch(apiUrl, { signal: AbortSignal.timeout(900) })
    return response.ok
  } catch {
    return false
  }
}

function stopAll() {
  if (shuttingDown) return
  shuttingDown = true
  for (const child of children) {
    if (process.platform === 'win32' && child.pid) {
      spawn('taskkill', ['/pid', String(child.pid), '/t', '/f'], { stdio: 'ignore' })
    } else {
      child.kill('SIGTERM')
    }
  }
}

process.once('SIGINT', () => { stopAll(); process.exitCode = 130 })
process.once('SIGTERM', () => { stopAll(); process.exitCode = 143 })

try {
  let apiProcess = null
  if (await apiIsReady()) {
    console.log('[dev] API already healthy at http://127.0.0.1:8001')
  } else {
    console.log('[dev] Starting API at http://127.0.0.1:8001')
    apiProcess = start(python, ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8001'], { cwd: backendDir })
    let ready = false
    for (let i = 0; i < 40; i += 1) {
      if (apiProcess.exitCode !== null) throw new Error('API process exited during startup. Check the backend error above.')
      if (await apiIsReady()) { ready = true; break }
      await new Promise((resolve) => setTimeout(resolve, 500))
    }
    if (!ready) throw new Error('API did not become healthy within 20 seconds. Check backend dependencies and port 8001.')
  }

  console.log('[dev] Starting Vite; API requests use the /api proxy')
  const vite = start(process.execPath, [path.join(frontendDir, 'node_modules', 'vite', 'bin', 'vite.js'), '--host', '0.0.0.0', '--bypass-lock'])
  vite.once('exit', (code) => {
    if (!shuttingDown) {
      stopAll()
      process.exitCode = code ?? 1
    }
  })
  if (apiProcess) apiProcess.once('exit', (code) => {
    if (!shuttingDown) {
      console.error(`[dev] API stopped unexpectedly (exit ${code ?? 'unknown'})`)
      stopAll()
      process.exitCode = 1
    }
  })
} catch (error) {
  console.error(`[dev] ${error instanceof Error ? error.message : String(error)}`)
  stopAll()
  process.exitCode = 1
}
