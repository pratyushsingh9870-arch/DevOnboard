import { useState, useEffect, useMemo } from 'react'
import { useNavigate } from 'react-router-dom'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {
  FileText,
  BookOpen,
  Layout,
  Terminal,
  Monitor,
  Box,
  Copy,
  Download,
  ArrowLeft,
  Check,
  Clock,
} from 'lucide-react'
import { createZipBlob } from '../utils/zip'

const ALL_TABS = [
  { id: 'readme', label: 'README', file: 'README.md', icon: FileText },
  { id: 'setup_guide', label: 'Setup Guide', file: 'SETUP.md', icon: BookOpen },
  { id: 'architecture', label: 'Architecture', file: 'ARCHITECTURE.md', icon: Layout },
  { id: 'bash', label: 'Bash Script', file: 'setup.sh', icon: Terminal },
  { id: 'powershell', label: 'PowerShell', file: 'setup.ps1', icon: Monitor },
  { id: 'docker_compose', label: 'Docker', file: 'docker-compose.yml', icon: Box },
]

function loadSavedResult() {
  try {
    const saved = localStorage.getItem('devonboard_result')
    if (!saved) return null
    const parsed = JSON.parse(saved)
    if (!parsed || typeof parsed !== 'object' || !parsed.repository) {
      localStorage.removeItem('devonboard_result')
      return null
    }
    return parsed
  } catch {
    localStorage.removeItem('devonboard_result')
    return null
  }
}

export default function Results() {
  const [result] = useState(loadSavedResult)
  const [activeTab, setActiveTab] = useState('readme')
  const [copied, setCopied] = useState(false)
  const navigate = useNavigate()

  useEffect(() => {
    if (!result) {
      navigate('/', { replace: true })
    }
  }, [result, navigate])

  const visibleTabs = useMemo(() => {
    if (!result) return ALL_TABS
    return ALL_TABS.filter((tab) => {
      if (tab.id === 'docker_compose') {
        return Boolean(result.scripts?.docker_compose)
      }
      return true
    })
  }, [result])

  const safeActiveTab = visibleTabs.some((t) => t.id === activeTab)
    ? activeTab
    : 'readme'

  const getContent = (tabId) => {
    if (!result) return ''
    const docKeys = ['readme', 'setup_guide', 'architecture']
    if (docKeys.includes(tabId)) return result.documentation?.[tabId] || ''
    return result.scripts?.[tabId] || ''
  }

  const copyContent = async () => {
    const content = getContent(safeActiveTab)
    if (!content) return
    try {
      await navigator.clipboard.writeText(content)
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      // Clipboard API unavailable in restricted contexts
    }
  }

  const triggerBlobDownload = (blob, filename) => {
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  const downloadFile = (content, filename) => {
    if (!content) return
    const blob = new Blob([content], { type: 'text/plain;charset=utf-8' })
    triggerBlobDownload(blob, filename)
  }

  const downloadAll = () => {
    const files = visibleTabs
      .map((tab) => ({ name: tab.file, content: getContent(tab.id) }))
      .filter((item) => Boolean(item.content))

    if (files.length === 0) return
    const repoSlug = (result?.repository?.name || 'devonboard').replace(/[^A-Za-z0-9._-]/g, '_')
    const zipBlob = createZipBlob(files)
    triggerBlobDownload(zipBlob, `${repoSlug}-devonboard.zip`)
  }

  const isCode = ['bash', 'powershell', 'docker_compose'].includes(safeActiveTab)
  const activeTabData = visibleTabs.find((t) => t.id === safeActiveTab)
  const hasDuration = typeof result?.generation_time_seconds === 'number'

  if (!result) {
    return (
      <div className="flex items-center justify-center h-64">
        <div className="w-8 h-8 border-2 border-blue-500 border-t-transparent rounded-full animate-spin" />
      </div>
    )
  }

  return (
    <div className="max-w-6xl mx-auto px-4 py-6 sm:py-8">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4 mb-6">
        <div>
          <h1 className="text-xl sm:text-2xl font-bold text-white break-words">
            {result.repository?.full_name || result.repository?.name}
          </h1>
          <div className="flex flex-wrap items-center gap-2 mt-2">
            {result.repository?.languages?.map((lang) => (
              <span
                key={lang}
                className="text-xs bg-slate-700 text-slate-200 px-2.5 py-1 rounded"
              >
                {lang}
              </span>
            ))}
            {result.repository?.frameworks?.map((fw) => (
              <span
                key={fw}
                className="text-xs bg-blue-500/20 text-blue-300 px-2.5 py-1 rounded"
              >
                {fw}
              </span>
            ))}
            {result.repository?.databases?.map((db) => (
              <span
                key={db}
                className="text-xs bg-emerald-500/20 text-emerald-300 px-2.5 py-1 rounded"
              >
                {db}
              </span>
            ))}
            <span className="text-xs text-slate-400">
              {result.repository?.file_count ?? 0} files
            </span>
          </div>
        </div>
        <button
          type="button"
          onClick={() => navigate('/')}
          className="self-start flex items-center gap-2 bg-slate-700 hover:bg-slate-600 text-white text-sm px-4 py-2 rounded-lg transition-colors whitespace-nowrap"
        >
          <ArrowLeft size={14} />
          New Repo
        </button>
      </div>

      {/* Success Banner with Actual Generation Time */}
      <div className="bg-green-500/10 border border-green-500/20 rounded-xl px-4 py-3 mb-6 text-green-300 text-sm flex flex-col sm:flex-row sm:items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Check size={16} className="shrink-0" />
          <span>
            Onboarding package ready — {visibleTabs.length} files available to copy or download
          </span>
        </div>
        {hasDuration && (
          <div className="flex items-center gap-1.5 text-xs font-mono text-green-200 bg-green-500/15 border border-green-500/25 px-2.5 py-1 rounded-md self-start sm:self-auto shrink-0">
            <Clock size={12} />
            <span>
              {result.cached ? 'Cached in' : 'Generated in'}{' '}
              {result.generation_time_seconds.toFixed(1)}s
            </span>
          </div>
        )}
      </div>

      {/* Tabs */}
      <div className="flex flex-wrap gap-2 mb-4" role="tablist">
        {visibleTabs.map((tab) => {
          const Icon = tab.icon
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={safeActiveTab === tab.id}
              onClick={() => setActiveTab(tab.id)}
              className={`flex items-center gap-2 px-3 sm:px-4 py-2 rounded-lg text-xs sm:text-sm font-medium transition-colors ${
                safeActiveTab === tab.id
                  ? 'bg-blue-600 text-white'
                  : 'bg-slate-800 text-slate-300 hover:text-white hover:bg-slate-700'
              }`}
            >
              <Icon size={14} />
              {tab.label}
            </button>
          )
        })}
      </div>

      {/* Content Box */}
      <div className="bg-slate-800/60 border border-slate-700/70 rounded-2xl overflow-hidden shadow-xl">
        {/* Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 sm:px-6 py-3 border-b border-slate-700/70 bg-slate-900/40">
          <span className="text-slate-300 text-sm font-mono">
            {activeTabData?.file}
          </span>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={copyContent}
              className="flex items-center gap-1.5 bg-slate-700 hover:bg-slate-600 text-slate-200 text-xs sm:text-sm px-3 py-1.5 rounded-lg transition-colors"
            >
              {copied ? <Check size={13} /> : <Copy size={13} />}
              {copied ? 'Copied' : 'Copy'}
            </button>
            <button
              type="button"
              onClick={() => downloadFile(getContent(safeActiveTab), activeTabData?.file)}
              className="flex items-center gap-1.5 bg-blue-600 hover:bg-blue-700 text-white text-xs sm:text-sm px-3 py-1.5 rounded-lg transition-colors"
            >
              <Download size={13} />
              Download
            </button>
          </div>
        </div>

        {/* Content */}
        <div className="p-5 sm:p-8 max-h-[65vh] overflow-y-auto">
          {isCode ? (
            <pre className="text-green-400 font-mono text-xs sm:text-sm whitespace-pre-wrap leading-relaxed overflow-x-auto">
              {getContent(safeActiveTab)}
            </pre>
          ) : (
            <div className="markdown-content">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>
                {getContent(safeActiveTab)}
              </ReactMarkdown>
            </div>
          )}
        </div>
      </div>

      {/* Download All */}
      <div className="mt-6 flex justify-center">
        <button
          type="button"
          onClick={downloadAll}
          className="flex items-center gap-2 bg-gradient-to-r from-blue-600 to-blue-500 hover:from-blue-700 hover:to-blue-600 text-white font-semibold px-8 sm:px-10 py-3 rounded-xl transition-all shadow-lg shadow-blue-500/20 text-sm sm:text-base"
        >
          <Download size={16} />
          Download All Files (.zip)
        </button>
      </div>
    </div>
  )
}
