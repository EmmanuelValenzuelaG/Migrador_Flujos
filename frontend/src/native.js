import { api } from './api.js'

export async function downloadText(name, content, type) {
  const bridge = window.pywebview?.api
  if (bridge?.save_file) {
    const result = await api('/api/desktop/downloads', { name, content })
    return bridge.save_file(result.path)
  }
  const url = URL.createObjectURL(new Blob([content], { type }))
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
