const inflight = new Map()

export class ApiError extends Error {
  constructor(message, status = 0, payload = {}) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.kind = payload.error_kind || (status === 401 ? 'AUTH_ERROR' : 'UNKNOWN_ERROR')
    this.payload = payload
  }
}

export async function api(path, body, { signal, dedupe = false, timeout = 300000 } = {}) {
  const key = `${path}:${body ? JSON.stringify(body) : ''}`
  if (dedupe && inflight.has(key)) return inflight.get(key)
  const job = (async () => {
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), timeout)
    const abort = () => controller.abort()
    if (signal?.aborted) controller.abort()
    signal?.addEventListener('abort', abort, { once: true })
    try {
      const response = await fetch(path, {
        method: body === undefined ? 'GET' : 'POST',
        headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body),
        credentials: 'same-origin',
        signal: controller.signal,
      })
      if (response.status === 401 && response.headers.get("X-App-Session-Expired") === "1") {
        location.href = '/login'
        throw new ApiError('La sesión expiró. Inicia sesión nuevamente.', 401, { error_kind: 'AUTH_ERROR' })
      }
      if (response.status === 404 && path === '/api/preferences') {
        throw new ApiError('El servidor activo no tiene habilitados los temas. Cierra la instancia anterior y abre la versión actual del migrador.', 404, { error_kind: 'INSTALLATION_ERROR' })
      }
      const text = await response.text()
      let data = {}
      try { data = text ? JSON.parse(text) : {} } catch { data = { error: /^\s*</.test(text) ? `El servidor devolvió una página de error (HTTP ${response.status}).` : text || 'Respuesta inválida' } }
      if (!response.ok || data.ok === false) {
        throw new ApiError(data.error || `Error HTTP ${response.status}`, response.status, data)
      }
      return data
    } catch (error) {
      if (error.name === 'AbortError') throw new ApiError(signal?.aborted ? 'Solicitud cancelada.' : 'Se agotó la espera. Comprueba el estado en Tableau antes de repetir una publicación.', 408, { error_kind: 'TIMEOUT_ERROR' })
      throw error
    } finally {
      clearTimeout(timer)
      signal?.removeEventListener('abort', abort)
    }
  })()
  if (dedupe) inflight.set(key, job)
  try { return await job } finally { if (inflight.get(key) === job) inflight.delete(key) }
}
