import { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { getRepositories, getRepositoryDocs } from '../services/api'

export default function Dashboard() {
  const [repos, setRepos] = useState([])
  const [loading, setLoading] = useState(true)
  const [openingRepo, setOpeningRepo] = useState(null)
  const [error, setError] = useState('')
  const navigate = useNavigate()

  useEffect(() => {
    const fetchRepos = async () => {
      try {
        const data = await getRepositories()
        setRepos(data.repositories || [])
      } catch (err) {
        console.error('Failed to fetch repos:', err)
        setError('Unable to load your session history right now.')
      } finally {
        setLoading(false)
      }
    }
    fetchRepos()
  }, [])

  const handleOpenRepo = async (fullName) => {
    setOpeningRepo(fullName)
    setError('')
    try {
      const data = await getRepositoryDocs(fullName)
      if (data?.success && data?.documentation) {
        localStorage.setItem('devonboard_result', JSON.stringify(data))
        localStorage.setItem('devonboard_repo_url', `https://github.com/${fullName}`)
        navigate('/results')
      } else {
        setError(`Saved documentation for ${fullName} is unavailable.`)
      }
    } catch (err) {
      setError(
        err.response?.data?.detail || `Could not open saved documentation for ${fullName}.`
      )
    } finally {
      setOpeningRepo(null)
    }
  }

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="w-8 h-8 border-2 border-blue-500 border-t-transparent rounded-full animate-spin"></div>
      </div>
    )
  }

  return (
    <div className="max-w-7xl mx-auto px-4 py-8">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-8">
        <div>
          <h1 className="text-2xl font-bold text-white">Repository Dashboard</h1>
          <p className="text-slate-400 text-sm mt-1">
            Repositories analyzed in your current browser session
          </p>
        </div>
        <button
          type="button"
          onClick={() => navigate('/')}
          className="self-start sm:self-auto bg-blue-500 hover:bg-blue-600 text-white px-4 py-2 rounded-lg transition-colors text-sm"
        >
          + Analyze New Repo
        </button>
      </div>

      {error && (
        <div
          role="alert"
          className="mb-6 bg-red-500/10 border border-red-500/20 rounded-lg px-4 py-3 text-red-400 text-sm"
        >
          {error}
        </div>
      )}

      {repos.length === 0 ? (
        <div className="text-center py-20">
          <div className="text-5xl mb-4">📭</div>
          <h3 className="text-xl font-semibold text-white mb-2">No repositories yet</h3>
          <p className="text-slate-400 mb-6">
            Analyze your first public repository to see it saved here
          </p>
          <button
            type="button"
            onClick={() => navigate('/')}
            className="bg-blue-500 hover:bg-blue-600 text-white px-6 py-3 rounded-xl transition-colors"
          >
            Analyze Repository
          </button>
        </div>
      ) : (
        <div className="grid md:grid-cols-2 lg:grid-cols-3 gap-4">
          {repos.map((repo) => {
            const isOpening = openingRepo === repo.full_name
            return (
              <button
                key={repo.id}
                type="button"
                disabled={Boolean(openingRepo)}
                onClick={() => handleOpenRepo(repo.full_name)}
                className="text-left bg-slate-800/50 border border-slate-700/50 rounded-2xl p-5 hover:border-blue-500/40 transition-all cursor-pointer disabled:opacity-60"
              >
                <div className="flex items-start justify-between gap-2 mb-3">
                  <h3 className="text-white font-semibold break-words">
                    {repo.full_name || repo.name}
                  </h3>
                  <span className="text-xs bg-blue-500/20 text-blue-300 px-2 py-1 rounded-full shrink-0">
                    {repo.primary_language || 'Unknown'}
                  </span>
                </div>
                <p className="text-slate-400 text-sm mb-4 line-clamp-2">
                  {repo.description || 'No description'}
                </p>
                <div className="flex items-center justify-between text-xs text-slate-400">
                  <span>⭐ {repo.stars ?? 0}</span>
                  <span>📁 {repo.file_count ?? 0} files</span>
                  <span>
                    {isOpening
                      ? 'Opening...'
                      : repo.last_analyzed
                      ? `🕒 ${new Date(repo.last_analyzed).toLocaleDateString()}`
                      : 'Saved'}
                  </span>
                </div>
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}
