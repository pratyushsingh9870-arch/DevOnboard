import axios from 'axios'

// Empty baseURL uses same-origin requests (/api/...) in production and via Vite dev proxy.
const BACKEND_URL = (import.meta.env.VITE_API_URL || '').replace(/\/$/, '')

const api = axios.create({
  baseURL: BACKEND_URL,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
  timeout: 300000,
})

export const generateComplete = async (repoUrl) => {
  const response = await api.post('/api/docs/generate-complete', {
    repo_url: repoUrl,
  })
  return response.data
}

export const getRepositories = async () => {
  const response = await api.get('/api/repos/list')
  return response.data
}

export const getRepositoryDocs = async (fullName) => {
  const encodedPath = fullName
    .split('/')
    .map((segment) => encodeURIComponent(segment))
    .join('/')
  const response = await api.get(`/api/docs/repo/${encodedPath}`)
  return response.data
}

export const getApiDocsUrl = () => {
  return BACKEND_URL ? `${BACKEND_URL}/docs` : '/docs'
}

export default api
