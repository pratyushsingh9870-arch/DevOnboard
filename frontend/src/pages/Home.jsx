import { useState, useRef, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { generateComplete } from '../services/api'

const OWNER_RE = /^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$/
const REPO_RE = /^[A-Za-z0-9._-]{1,100}$/

function validateGitHubInput(rawInput) {
  const value = rawInput.trim()
  if (!value) {
    return 'Please enter a GitHub repository URL.'
  }

  if (value.startsWith('http://') || value.startsWith('https://')) {
    try {
      const parsed = new URL(value)
      const host = parsed.hostname.toLowerCase().replace(/^www\./, '')
      if (host !== 'github.com') {
        return 'Only public github.com repository URLs are supported.'
      }
      const parts = parsed.pathname.split('/').filter(Boolean)
      if (parts.length < 2) {
        return 'Please enter a full GitHub repository URL (e.g., https://github.com/owner/repo).'
      }
      const owner = parts[0]
      const repo = parts[1].replace(/\.git$/, '')
      if (!OWNER_RE.test(owner) || !REPO_RE.test(repo) || repo === '.' || repo === '..') {
        return 'Invalid GitHub owner or repository name.'
      }
      return ''
    } catch {
      return 'Please enter a valid GitHub URL (e.g., https://github.com/owner/repo).'
    }
  }

  const cleaned = value.replace(/^\/+|\/+$/g, '')
  const parts = cleaned.split('/')
  if (parts.length !== 2) {
    return 'Please enter a valid GitHub URL (https://github.com/owner/repo) or owner/repo.'
  }
  const [owner, rawRepo] = parts
  const repo = rawRepo.replace(/\.git$/, '')
  if (!OWNER_RE.test(owner) || !REPO_RE.test(repo) || repo === '.' || repo === '..') {
    return 'Invalid GitHub owner or repository name.'
  }
  return ''
}

export default function Home() {
  const [repoUrl, setRepoUrl] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [elapsedSeconds, setElapsedSeconds] = useState(0)
  const navigate = useNavigate()
  const intervalRef = useRef(null)

  const stopTimer = () => {
    if (intervalRef.current) {
      clearInterval(intervalRef.current)
      intervalRef.current = null
    }
  }

  useEffect(() => stopTimer, [])

  const handleGenerate = async (e) => {
    e.preventDefault()

    const validationError = validateGitHubInput(repoUrl)
    if (validationError) {
      setError(validationError)
      return
    }

    setLoading(true)
    setError('')
    setElapsedSeconds(0)
    stopTimer()

    const startedAt = Date.now()
    intervalRef.current = setInterval(() => {
      setElapsedSeconds(Math.floor((Date.now() - startedAt) / 1000))
    }, 500)

    try {
      const result = await generateComplete(repoUrl.trim())

      if (result?.success && result?.documentation?.readme) {
        stopTimer()
        localStorage.setItem('devonboard_result', JSON.stringify(result))
        localStorage.setItem('devonboard_repo_url', repoUrl.trim())
        navigate('/results')
      } else {
        setError(result?.error || 'Failed to generate documentation. Please try again.')
      }
    } catch (err) {
      if (err.code === 'ECONNABORTED' || err.message?.includes('timeout')) {
        setError('Generation timed out. Please try again or test with a smaller repository.')
      } else if (err.response) {
        const status = err.response.status
        const detail = err.response.data?.detail || err.response.data?.error
        if (status === 429) {
          setError(detail || 'Rate limit reached. Please wait a moment before trying again.')
        } else {
          setError(detail || `Server error (${status}). Please try again.`)
        }
      } else {
        setError('Unable to connect to the DevOnboard API. Please try again in a moment.')
      }
    } finally {
      stopTimer()
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen">
      {/* Hero Section */}
      <section className="max-w-7xl mx-auto px-4 pt-12 sm:pt-20 pb-12 sm:pb-16 text-center">
        {/* Badge */}
        <div className="inline-flex items-center gap-2 bg-blue-500/10 border border-blue-500/20 rounded-full px-4 py-2 mb-6 sm:mb-8">
          <div className="w-2 h-2 bg-blue-500 rounded-full animate-pulse"></div>
          <span className="text-blue-400 text-xs sm:text-sm font-medium">
            AI-Powered Developer Onboarding (Public GitHub Repos)
          </span>
        </div>

        {/* Headline */}
        <h1 className="text-4xl sm:text-5xl md:text-6xl font-bold text-white mb-6 leading-tight max-w-4xl mx-auto">
          Turn GitHub repositories into
          <span className="block text-transparent bg-clip-text bg-gradient-to-r from-blue-400 to-cyan-400">
            onboarding guides
          </span>
        </h1>

        {/* Subheadline */}
        <p className="text-lg sm:text-xl text-slate-400 mb-10 sm:mb-12 max-w-2xl mx-auto leading-relaxed">
          Paste a public GitHub repository URL to generate documentation,
          architecture guides and cross-platform setup scripts.
        </p>

        {/* Input Form */}
        <form onSubmit={handleGenerate} className="max-w-2xl mx-auto mb-8">
          <div className="flex flex-col sm:flex-row gap-3">
            <input
              type="text"
              value={repoUrl}
              onChange={(e) => {
                setRepoUrl(e.target.value)
                if (error) setError('')
              }}
              placeholder="https://github.com/username/repository"
              className="flex-1 bg-slate-800 border border-slate-700 rounded-xl px-5 py-4 text-white placeholder-slate-500 focus:outline-none focus:border-blue-500 transition-colors text-base sm:text-lg"
              disabled={loading}
              aria-label="GitHub repository URL"
            />
            <button
              type="submit"
              disabled={loading}
              className="bg-blue-500 hover:bg-blue-600 disabled:bg-blue-500/50 text-white font-semibold px-8 py-4 rounded-xl transition-colors text-base sm:text-lg whitespace-nowrap"
            >
              {loading ? `Generating (${elapsedSeconds}s)` : 'Generate Docs →'}
            </button>
          </div>

          {/* Honest Loading State with Real Elapsed Time */}
          {loading && (
            <div
              role="status"
              aria-live="polite"
              className="mt-5 bg-slate-800/70 border border-blue-500/30 rounded-xl px-4 py-3.5 text-left flex flex-col sm:flex-row sm:items-center justify-between gap-2"
            >
              <div className="flex items-center gap-3">
                <div className="w-4 h-4 border-2 border-blue-400 border-t-transparent rounded-full animate-spin shrink-0"></div>
                <span className="text-slate-200 text-sm sm:text-base">
                  Generating your onboarding package. This may take about a minute.
                </span>
              </div>
              <span className="text-blue-300 font-mono text-xs sm:text-sm shrink-0 bg-blue-500/10 border border-blue-500/20 px-2.5 py-1 rounded-md self-start sm:self-auto">
                Elapsed: {elapsedSeconds}s
              </span>
            </div>
          )}

          {/* Error Message */}
          {error && (
            <div
              role="alert"
              className="mt-4 bg-red-500/10 border border-red-500/20 rounded-lg px-4 py-3 text-red-400 text-sm sm:text-base"
            >
              {error}
            </div>
          )}
        </form>

        {/* Example repos */}
        <div className="flex flex-wrap justify-center gap-2 text-sm">
          <span className="text-slate-500">Try with:</span>
          {['facebook/react', 'pallets/flask', 'vuejs/vue'].map((repo) => (
            <button
              key={repo}
              type="button"
              disabled={loading}
              onClick={() => {
                setRepoUrl(`https://github.com/${repo}`)
                setError('')
              }}
              className="text-blue-400 hover:text-blue-300 disabled:opacity-50 transition-colors"
            >
              {repo}
            </button>
          ))}
        </div>
      </section>

      {/* Features Section */}
      <section className="max-w-7xl mx-auto px-4 py-12 sm:py-16">
        <div className="grid md:grid-cols-3 gap-6">
          {[
            {
              icon: '📄',
              title: 'AI Documentation',
              desc: 'Auto-generates professional README files with features, installation steps, and usage examples.',
            },
            {
              icon: '⚡',
              title: 'Setup Scripts',
              desc: 'Creates platform-specific scripts for macOS, Linux, and Windows. Docker support included when detected.',
            },
            {
              icon: '🔍',
              title: 'Tech Detection',
              desc: 'Automatically detects programming languages, frameworks, and databases across monorepos.',
            },
          ].map((feature, i) => (
            <div
              key={i}
              className="bg-slate-800/50 border border-slate-700/50 rounded-2xl p-6 hover:border-blue-500/30 transition-colors"
            >
              <div className="text-3xl mb-4">{feature.icon}</div>
              <h3 className="text-white font-semibold text-lg mb-2">{feature.title}</h3>
              <p className="text-slate-400 leading-relaxed">{feature.desc}</p>
            </div>
          ))}
        </div>
      </section>

      {/* Capabilities Section */}
      <section className="max-w-7xl mx-auto px-4 pb-16">
        <div className="bg-slate-800/30 border border-slate-700/50 rounded-2xl p-6 sm:p-8">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-6 text-center">
            {[
              { value: '3 Documents', label: 'README, Setup & Architecture' },
              { value: '2 Setup Scripts', label: 'Bash & PowerShell' },
              { value: 'Commit-Based Cache', label: 'Reuse generated documentation' },
              { value: 'ZIP Export', label: 'Download your onboarding package' },
            ].map((item, i) => (
              <div key={i}>
                <div className="text-xl sm:text-2xl font-bold text-blue-400 mb-1">
                  {item.value}
                </div>
                <div className="text-slate-400 text-xs sm:text-sm">{item.label}</div>
              </div>
            ))}
          </div>
        </div>
      </section>
    </div>
  )
}
