const configuredBase = import.meta.env.PROD ? import.meta.env.VITE_API_BASE_URL : ''
const API_BASE_URL = (configuredBase || '/api/news/').replace(/\/?$/, '/')

async function request(path, options = {}) {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers: {
      Accept: 'application/json',
      ...(options.headers || {}),
    },
  })
  if (!response.ok) {
    let message = `News service returned HTTP ${response.status}.`
    try {
      const body = await response.json()
      if (body.detail) message = body.detail
    } catch {
      // Keep the HTTP status message when the response is not JSON.
    }
    throw new Error(message)
  }
  return response.json()
}

export function getNews({ date = 'today', priority = 'all' } = {}) {
  const params = new URLSearchParams({ date, priority, limit: '1000' })
  return request(`?${params.toString()}`)
}

export function getNewsStatus() {
  return request('status/')
}
