import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'framer-motion'
import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import FilterBar from './components/FilterBar.jsx'
import NewsCard from './components/NewsCard.jsx'
import { getNews, getNewsStatus } from './services/newsApi.js'

gsap.registerPlugin(ScrollTrigger)

export default function App() {
  const [date, setDate] = useState('today')
  const [priority, setPriority] = useState('all')
  const [payload, setPayload] = useState(null)
  const [statusInfo, setStatusInfo] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [retryNumber, setRetryNumber] = useState(0)
  const [showDiagnostics, setShowDiagnostics] = useState(false)
  const [mediaEvents, setMediaEvents] = useState({})
  const reduceMotion = useReducedMotion()

  const mastheadRef = useRef(null)
  const gridRef = useRef(null)

  useEffect(() => {
    let active = true
    setMediaEvents({})
    setLoading(true)
    setError('')
    Promise.all([getNews({ date, priority }), getNewsStatus()])
      .then(([news, currentStatus]) => {
        if (!active) return
        setPayload(news)
        setStatusInfo(currentStatus)
      })
      .catch((requestError) => {
        if (active) setError(requestError.message || 'News service could not be reached.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [date, priority, retryNumber])

  useLayoutEffect(() => {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return undefined
    const context = gsap.context(() => {
      gsap.fromTo(
        '.masthead-reveal',
        { y: 12, opacity: 0 },
        {
          y: 0,
          opacity: 1,
          duration: 0.5,
          stagger: 0.08,
          ease: 'power2.out',
        }
      )
    }, mastheadRef)
    return () => context.revert()
  }, [])

  const freshness = payload?.freshness
  const isStale = freshness?.cache_age_seconds != null && freshness.cache_age_seconds > 900
  const sources = statusInfo?.sources || []
  const discoveredPublishers = statusInfo?.discovered_publishers || []
  const cachedPublishers = statusInfo?.cached_publishers || []
  const lastRefreshDiagnostics = statusInfo?.last_refresh_diagnostics || {}
  const totalSourcesCount = sources.length
  const operationalSourcesCount = sources.filter((s) =>
    [
      'operational_with_articles',
      'operational_no_eligible_articles',
      'partially_operational_with_articles',
    ].includes(s.status)
  ).length
  const resultCount = payload?.count ?? 0
  const returnedBySource = payload?.returned_by_source || {}
  const eligibleBySource = payload?.eligible_by_source || {}
  const renderedBySource = (payload?.results || []).reduce((counts, article) => {
    const sourceName = article.feed_source || article.source || 'Unknown'
    counts[sourceName] = (counts[sourceName] || 0) + 1
    return counts
  }, {})
  const mediaBySource = Object.values(mediaEvents).reduce((counts, event) => {
    counts[event.source] ||= {}
    const metric = `${event.kind}${event.outcome === 'loaded' ? 'Loaded' : 'Failed'}`
    counts[event.source][metric] = (counts[event.source][metric] || 0) + 1
    return counts
  }, {})
  const recordMediaEvent = (source, url, kind, outcome) => {
    const key = `${source}\u0000${url}\u0000${kind}`
    setMediaEvents((current) => ({
      ...current,
      [key]: { source, kind, outcome },
    }))
  }

  const todayDisplay = new Intl.DateTimeFormat('en-IN', {
    timeZone: 'Asia/Kolkata',
    weekday: 'short',
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  }).format(new Date())

  return (
    <div className="editorial-shell">
      {/* Top utility bar */}
      <header className="site-header" ref={mastheadRef}>
        <div className="topline">
          <div className="brand-group">
            <a href="/" className="brand-logo" aria-label="NLETA VT News Home">
              <span className="brand-icon" aria-hidden="true">
                <span className="shaft-line" />
                <span className="cab-box" />
              </span>
              <div className="brand-text">
                <span className="brand-title">NLETA</span>
                <span className="brand-tagline">VT NEWS</span>
              </div>
            </a>
            <span className="vertical-divider" aria-hidden="true" />
            <span className="edition-badge">
              <span className="edition-dot" /> India · Global Desk
            </span>
          </div>

          <div className="header-meta">
            <span className="current-date">{todayDisplay} IST</span>
            <span className="vertical-divider" aria-hidden="true" />
            <button
              type="button"
              className="status-pill"
              onClick={() => setShowDiagnostics((prev) => !prev)}
              aria-expanded={showDiagnostics}
              title="Click to view source verification and pipeline status"
            >
              <span
                className={`status-dot ${freshness?.scheduler_running ? 'dot-active' : 'dot-operational'}`}
              />
              <span>
                {freshness?.scheduler_running
                  ? 'Scheduler Active'
                  : operationalSourcesCount > 0
                  ? `${operationalSourcesCount} Sources Operational`
                  : 'Feed Standby'}
              </span>
              <svg
                className={`chevron-icon ${showDiagnostics ? 'chevron-open' : ''}`}
                width="10"
                height="10"
                viewBox="0 0 10 10"
                fill="none"
              >
                <path d="M2 3.5L5 6.5L8 3.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
            </button>
          </div>
        </div>

        {/* Compact editorial masthead */}
        <div className="masthead-container">
          <div className="masthead-eyebrow masthead-reveal">
            <span className="eyebrow-line" />
            <span>VERTICAL MOBILITY INTELLIGENCE & SAFETY MONITOR</span>
          </div>

          <div className="masthead-content masthead-reveal">
            <h1 className="masthead-heading">
              Vertical <em>Mobility</em> Dispatch
            </h1>
            <p className="masthead-description">
              Verified reporting on passenger and freight lifts, escalators, moving walks, statutory
              inspections, safety recalls and regulatory standards. All cards link directly to original
              publishers.
            </p>
          </div>
        </div>
      </header>

      {/* Main content body */}
      <main className="site-main">
        {/* Diagnostics & Source Health Drawer */}
        <AnimatePresence>
          {showDiagnostics && (
            <motion.section
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: 'auto', opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              transition={{ duration: 0.25, ease: 'easeInOut' }}
              className="diagnostics-panel"
              aria-label="Source Verification & Diagnostics"
            >
              <div className="diagnostics-inner">
                <div className="diagnostics-header">
                  <div>
                    <h3 className="diagnostics-title">Source Verification & Ingestion Diagnostics</h3>
                    <p className="diagnostics-subtitle">
                      {totalSourcesCount} cataloged candidates across industry publications, manufacturers,
                      safety regulators, transit systems, news agencies and global full-text discovery.
                    </p>
                  </div>
                  <button
                    type="button"
                    className="close-button"
                    onClick={() => setShowDiagnostics(false)}
                    aria-label="Close diagnostics"
                  >
                    ✕
                  </button>
                </div>

                <div className="stats-strip">
                  <div className="stat-card">
                    <span className="stat-value">{totalSourcesCount}</span>
                    <span className="stat-label">Candidate Sources</span>
                  </div>
                  <div className="stat-card">
                    <span className="stat-value">{operationalSourcesCount}</span>
                    <span className="stat-label">Operational Endpoints</span>
                  </div>
                  <div className="stat-card">
                    <span className="stat-value">{resultCount}</span>
                    <span className="stat-label">Current Filter Results</span>
                  </div>
                  <div className="stat-card">
                    <span className="stat-value">{statusInfo?.cache_eligible_article_count ?? '—'}</span>
                    <span className="stat-label">Eligible Cache Archive</span>
                  </div>
                  <div className="stat-card">
                    <span className="stat-value">{cachedPublishers.length}</span>
                    <span className="stat-label">Cached Article Domains</span>
                  </div>
                  <div className="stat-card">
                    <span className="stat-value">
                      {freshness?.cache_age_seconds != null
                        ? `${Math.round(freshness.cache_age_seconds)}s`
                        : 'Fresh'}
                    </span>
                    <span className="stat-label">Cache Age</span>
                  </div>
                  <div className="stat-card">
                    <span className="stat-value">
                      {freshness?.scheduler_running ? 'Running' : 'Ready'}
                    </span>
                    <span className="stat-label">Scheduler</span>
                  </div>
                </div>

                {cachedPublishers.length > 0 && (
                  <div className="sources-table-container">
                    <table className="sources-table">
                      <thead>
                        <tr>
                          <th>Cached Article Domain</th>
                          <th>Eligible Articles</th>
                          <th>Observed Source Labels</th>
                        </tr>
                      </thead>
                      <tbody>
                        {cachedPublishers.map((publisher) => (
                          <tr key={publisher.domain}>
                            <td><code>{publisher.domain}</code></td>
                            <td className="count-cell">{publisher.article_count}</td>
                            <td>{publisher.sources.join(', ')}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <p className="diagnostics-subtitle">
                      Derived from currently eligible cached records; this is not a claim that each publisher feed was independently verified.
                    </p>
                  </div>
                )}

                {discoveredPublishers.length > 0 && (
                  <div className="sources-table-container">
                    <table className="sources-table">
                      <thead>
                        <tr>
                          <th>Publisher Domain</th>
                          <th>Cached Articles</th>
                          <th>Country Metadata</th>
                          <th>Language Metadata</th>
                          <th>Verification</th>
                        </tr>
                      </thead>
                      <tbody>
                        {discoveredPublishers.map((publisher) => (
                          <tr key={publisher.domain}>
                            <td><code>{publisher.domain}</code></td>
                            <td className="count-cell">{publisher.article_count}</td>
                            <td>{publisher.countries.join(', ') || 'Not supplied'}</td>
                            <td>{publisher.languages.join(', ') || 'Not supplied'}</td>
                            <td>{publisher.verification_status}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <p className="diagnostics-subtitle">
                      Domains observed through GDELT are discovery records, not independently verified publisher feeds.
                    </p>
                  </div>
                )}

                {Object.keys(lastRefreshDiagnostics).length > 0 && (
                  <div className="refresh-pipeline-summary">
                    <b>Latest completed refresh pipeline:</b>{' '}
                    discovered {lastRefreshDiagnostics.received_from_source ?? 0} · parsed {lastRefreshDiagnostics.parsed ?? 0} ·
                    relevant {lastRefreshDiagnostics.relevant ?? 0} · date-valid {lastRefreshDiagnostics.date_valid ?? 0} ·
                    duplicates removed {lastRefreshDiagnostics.duplicates_removed ?? 0} · accepted into cache {lastRefreshDiagnostics.accepted_into_cache ?? 0} ·
                    newly saved {lastRefreshDiagnostics.newly_added_to_cache ?? 0} · cache records {lastRefreshDiagnostics.cache_records_after_refresh ?? '—'}
                  </div>
                )}

                <div className="sources-table-container">
                  <table className="sources-table">
                    <thead>
                      <tr>
                        <th>Source Candidate</th>
                        <th>Endpoint</th>
                        <th>Enabled</th>
                        <th>Method</th>
                        <th>Status</th>
                        <th>Eligible</th>
                        <th>Latest Diagnostics</th>
                        <th>Pipeline & Dashboard</th>
                        <th>Request Evidence & Samples</th>
                        <th>Notes & Verification Outcome</th>
                      </tr>
                    </thead>
                    <tbody>
                      {sources.map((src) => (
                        <tr key={src.name}>
                          <td className="source-name-cell">
                            <b>{src.name}</b>
                            {src.domain && <span className="source-domain">{src.domain}</span>}
                          </td>
                          <td className="source-endpoint-cell">
                            {src.endpoint ? (
                              <a href={src.endpoint} target="_blank" rel="noopener noreferrer" title={src.endpoint}>
                                Open endpoint
                              </a>
                            ) : '—'}
                          </td>
                          <td>{src.enabled ? 'Yes' : 'No'}</td>
                          <td className="method-cell"><code>{src.method}</code></td>
                          <td>
                            <span className={`status-tag status-${src.status}`}>
                              {src.status.replace(/_/g, ' ')}
                            </span>
                          </td>
                          <td className="count-cell">{src.eligible_count ?? 0}</td>
                          <td className="source-diagnostics-cell">
                            <span>HTTP {src.last_http_status ?? '—'}</span>
                            <span>Fetched {src.diagnostics?.received_from_source ?? src.discovered_count ?? 0}</span>
                            <span>Parsed {src.diagnostics?.parsed ?? 0}</span>
                            <span>Relevant {src.diagnostics?.relevant ?? 0}</span>
                            <span>Date-valid {src.diagnostics?.date_valid ?? 0}</span>
                            <span>Accepted {src.diagnostics?.accepted_into_cache ?? 0}</span>
                            <span>Newly saved {src.diagnostics?.newly_added_to_cache ?? 0}</span>
                            <span>Out of window {src.diagnostics?.rejected_outside_retention_window ?? 0}</span>
                            {src.diagnostics_scope && <small>{src.diagnostics_scope}</small>}
                          </td>
                          <td className="source-diagnostics-cell">
                            <span>API eligible ({date}): {eligibleBySource[src.name] ?? 0}</span>
                            <span>API returned: {returnedBySource[src.name] ?? 0}</span>
                            <span>Dashboard cards: {renderedBySource[src.name] ?? 0}</span>
                            <span>Images loaded / failed: {mediaBySource[src.name]?.imageLoaded ?? 0} / {mediaBySource[src.name]?.imageFailed ?? 0}</span>
                            <span>Video embeds loaded / failed: {mediaBySource[src.name]?.embedLoaded ?? 0} / {mediaBySource[src.name]?.embedFailed ?? 0}</span>
                            <span>Direct videos loaded / failed: {mediaBySource[src.name]?.videoLoaded ?? 0} / {mediaBySource[src.name]?.videoFailed ?? 0}</span>
                            <span>Image URLs found: {src.diagnostics?.image_urls_found ?? 0}</span>
                            <span>Video URLs found: {src.diagnostics?.video_urls_found ?? 0}</span>
                            <small>{src.diagnostics?.media_rendering || 'Browser media has not been observed yet'}</small>
                          </td>
                          <td className="source-diagnostics-cell">
                            {src.diagnostics?.request ? (
                              <>
                                <span>Requested: {src.diagnostics.request.requested_url || src.endpoint || '—'}</span>
                                <span>Final: {src.diagnostics.request.final_url || '—'}</span>
                                <span>Last attempt: {src.last_attempt_at || '—'}</span>
                                <span>Last successful request: {src.last_success_at || '—'}</span>
                                <span>At: {src.diagnostics.request.response_observed_at || src.last_attempt_at || '—'}</span>
                                <span>Redirects: {(src.diagnostics.request.redirects || []).length}</span>
                                {(src.diagnostics.request.redirects || []).map((redirect, redirectIndex) => (
                                  <a
                                    key={`${redirect.url}-${redirectIndex}`}
                                    href={redirect.url}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                  >
                                    HTTP {redirect.http_status ?? '—'} → {redirect.url}
                                  </a>
                                ))}
                                <span>Type: {src.diagnostics.request.content_type || '—'} · bytes: {src.diagnostics.request.response_bytes ?? '—'}</span>
                                {src.diagnostics.request.error && <small>Error: {src.diagnostics.request.error}</small>}
                              </>
                            ) : <span>No request evidence recorded</span>}
                            {(src.diagnostics?.candidate_samples || []).map((sample, sampleIndex) => (
                              <details key={`${sample.url}-${sampleIndex}`}>
                                <summary>{sample.decision}: {sample.title}</summary>
                                <span>{sample.published_at || 'Publication date unavailable'}</span>
                                <a href={sample.url} target="_blank" rel="noopener noreferrer">Original item</a>
                                <small>Reason: {sample.reason}</small>
                                {sample.article_page_extraction && (
                                  <small>Article extraction: {sample.article_page_extraction.outcome}; HTTP {sample.article_page_extraction.http_status ?? '—'}; {sample.article_page_extraction.extracted_characters ?? 0} chars</small>
                                )}
                              </details>
                            ))}
                            {(src.diagnostics?.article_page_extractions || []).map((sample, sampleIndex) => (
                              <details key={`${sample.url || 'article-page'}-${sampleIndex}`}>
                                <summary>Article page: {sample.title}</summary>
                                <span>{sample.published_at || 'Publication date unavailable'}</span>
                                <a href={sample.url} target="_blank" rel="noopener noreferrer">Original item</a>
                                <small>{sample.outcome}; HTTP {sample.http_status ?? '—'}; {sample.extracted_characters ?? 0} chars</small>
                              </details>
                            ))}
                          </td>
                          <td className="limitation-cell">
                            {src.limitation || src.error || 'No limitation recorded; see latest request evidence.'}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </motion.section>
          )}
        </AnimatePresence>

        {/* Feed Toolbar with Single Compact Row Filters */}
        <section className="feed-controls" aria-label="News Feed Controls">
          <div className="controls-row">
            <FilterBar
              date={date}
              onDateChange={setDate}
              priority={priority}
              onPriorityChange={setPriority}
            />

            <div className="feed-status-meta">
              <span className="story-count-display">
                {loading ? 'Checking feed…' : `${resultCount} ${resultCount === 1 ? 'story' : 'stories'}`}
                {payload?.truncated && ' · latest 1000'}
              </span>
              {(date !== 'all' || priority !== 'all') && (
                <button
                  type="button"
                  className="reset-filters-btn"
                  onClick={() => {
                    setDate('all')
                    setPriority('all')
                  }}
                  title="Reset news filters"
                >
                  Reset ✕
                </button>
              )}
            </div>
          </div>
        </section>

        {/* Error State */}
        {error ? (
          <div className="feed-banner feed-banner-error" role="alert">
            <div className="banner-icon">!</div>
            <div>
              <h3>The live news feed could not be reached.</h3>
              <p>{error} No fabricated or placeholder articles are ever displayed.</p>
              <button
                type="button"
                className="action-button"
                onClick={() => setRetryNumber((v) => v + 1)}
              >
                Retry Connection
              </button>
            </div>
          </div>
        ) : loading && !payload ? (
          <div className="feed-banner feed-banner-loading" role="status">
            <span className="spinner" aria-hidden="true" />
            <p>Querying verified publisher endpoints and updating news cache…</p>
          </div>
        ) : payload?.results?.length ? (
          /* Editorial Asymmetric Grid */
          <div className="editorial-grid" ref={gridRef}>
            {payload.results.map((article, index) => (
              <NewsCard
                key={article.url}
                article={article}
                index={index}
                onMediaEvent={recordMediaEvent}
              />
            ))}
          </div>
        ) : (
          /* Empty State */
          <motion.div
            className="empty-state"
            initial={reduceMotion ? false : { opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.3 }}
          >
            <div className="empty-mark">—</div>
            <div className="empty-copy">
              <h3>No verified articles match these active filters</h3>
              <p>
                No eligible story is currently in the verified live cache for the selected date range,
                <b> {date === 'all' ? 'all dates' : date === 'previous' ? 'previous 2 months' : date}</b> and priority,
                <b> {priority.replace(/_/g, ' ')}</b>.
              </p>
              <p className="empty-subtext">
                Try switching to another date range to view more recent or historical verified stories.
              </p>
              <button
                type="button"
                className="action-button"
                onClick={() => {
                  setDate('all')
                  setPriority('all')
                }}
              >
                Show All Dates
              </button>
            </div>
          </motion.div>
        )}
      </main>

      {/* Footer */}
      <footer className="site-footer">
        <div className="footer-top">
          <div className="footer-brand">
            <span className="brand-title">NLETA</span>
            <span className="brand-tagline">VT NEWS</span>
          </div>
          <p className="footer-motto">
            Dedicated vertical transportation intelligence. Uncompromising verification.
          </p>
        </div>

        <div className="footer-bottom">
          <p>© {new Date().getFullYear()} NLETA VT News Portal. Publication timestamps rendered in Asia/Kolkata.</p>
          <p className="footer-disclaimer">
            Original articles remain copyright of their respective publishers. Links connect directly to canonical sources.
          </p>
        </div>
      </footer>
    </div>
  )
}
