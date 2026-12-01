import { forwardRef } from 'react'
import { motion, useReducedMotion } from 'framer-motion'

const indiaTime = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  day: '2-digit',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: true,
})

const indiaDateOnly = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  day: '2-digit',
  month: 'short',
  year: 'numeric',
})

function formatPublication(article) {
  if (article.date_basis === 'source_seen_at') {
    const seenAt = article.source_seen_at ? new Date(article.source_seen_at) : null
    const seenDate = seenAt && !isNaN(seenAt.getTime())
      ? indiaTime.format(seenAt)
      : article.published_on
        ? indiaDateOnly.format(new Date(`${article.published_on}T12:00:00+05:30`))
        : ''
    return `First seen ${seenDate} IST`
  }
  if (article.published_at) {
    try {
      const d = new Date(article.published_at)
      if (!isNaN(d.getTime())) {
        return `${indiaTime.format(d)} IST`
      }
    } catch {}
  }
  if (article.published_on) {
    try {
      const d = new Date(`${article.published_on}T12:00:00+05:30`)
      if (!isNaN(d.getTime())) {
        return `${indiaDateOnly.format(d)}`
      }
    } catch {}
    return article.published_on
  }
  return ''
}

function getVideoEmbedUrl(rawUrl) {
  try {
    const url = new URL(rawUrl)
    const host = url.hostname.toLowerCase().replace(/^www\./, '')
    if (host === 'youtu.be') {
      const id = url.pathname.split('/').filter(Boolean)[0]
      return id ? `https://www.youtube-nocookie.com/embed/${encodeURIComponent(id)}` : ''
    }
    if (host === 'youtube.com' || host === 'm.youtube.com' || host === 'youtube-nocookie.com') {
      const id = url.searchParams.get('v') || url.pathname.split('/').filter(Boolean).pop()
      return id ? `https://www.youtube-nocookie.com/embed/${encodeURIComponent(id)}` : ''
    }
    if (host === 'player.vimeo.com' && /^\/video\/\d+/.test(url.pathname)) {
      return `https://player.vimeo.com${url.pathname}`
    }
    if (host === 'vimeo.com' && /^\/\d+/.test(url.pathname)) {
      return `https://player.vimeo.com/video/${url.pathname.slice(1).split('/')[0]}`
    }
  } catch {
    return ''
  }
  return ''
}

function isDirectVideoUrl(rawUrl) {
  try {
    const url = new URL(rawUrl)
    return /\.(?:mp4|webm|ogv|m3u8)$/i.test(url.pathname)
  } catch {
    return false
  }
}

const NewsCard = forwardRef(function NewsCard({ article, index = 0, onMediaEvent }, ref) {
  const reduceMotion = useReducedMotion()
  const incident = article.incident || {}
  const isFatal = Boolean(incident.fatal)
  const isInjuries = Boolean(incident.injuries)
  const category = incident.primary_category || incident.classification || 'industry_news'
  const isAutomatedIncident = isFatal || isInjuries
    || ['fatal', 'trapped_rescue', 'injuries', 'other_accident'].includes(category)
  const isRecall = article.source?.toLowerCase().includes('recall') || article.title?.toLowerCase().includes('recall')
  const isFeatured = index === 0
  const isSecondary = index === 1
  const videoEmbedUrl = article.video_url ? getVideoEmbedUrl(article.video_url) : ''
  const isDirectVideo = article.video_type?.startsWith('video/') || isDirectVideoUrl(article.video_url || '')
  const hasEnglishTranslation = Boolean(
    article.translated_title
      && article.translated_title.trim().toLocaleLowerCase()
        !== article.title.trim().toLocaleLowerCase()
  )
  const incidentEvidence = [
    ...(incident.fatal_evidence || []),
    ...(incident.trapped_evidence || []),
    ...(incident.injury_evidence || []),
    ...(incident.other_accident_evidence || []),
  ]
  const incidentSubtypes = (incident.subtypes || []).filter(Boolean)
  const otherReports = (article.related_sources || []).filter(
    (report) => report.url && report.url !== article.url
  )
  const mediaSource = article.feed_source || article.source || 'Unknown'
  const reportMedia = (kind, outcome) => {
    onMediaEvent?.(mediaSource, article.url, kind, outcome)
  }

  const categoryLabel = isFatal || category === 'fatal'
    ? 'Fatal'
    : category === 'trapped_rescue'
    ? 'Trapped / Rescue'
    : isInjuries || category === 'injuries'
    ? 'Injuries'
    : category === 'other_accident'
    ? 'Other Accident'
    : isRecall
    ? 'Safety Recall'
    : 'Industry News'

  const categoryClass = isFatal || category === 'fatal'
    ? 'badge-fatal'
    : category === 'trapped_rescue'
    ? 'badge-trapped'
    : isInjuries || category === 'injuries'
    ? 'badge-injuries'
    : category === 'other_accident'
    ? 'badge-other-accident'
    : isRecall
    ? 'badge-recall'
    : 'badge-industry'

  return (
    <motion.article
      ref={ref}
      layout
      initial={reduceMotion ? false : { opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      exit={reduceMotion ? { opacity: 1 } : { opacity: 0, scale: 0.98 }}
      transition={{
        duration: reduceMotion ? 0 : 0.35,
        delay: reduceMotion ? 0 : Math.min(index * 0.035, 0.35),
        ease: [0.16, 1, 0.3, 1],
      }}
      className={`editorial-card ${
        isFeatured ? 'card-featured' : isSecondary ? 'card-secondary' : 'card-standard'
      }`}
    >
      <div className="card-topline">
        <span className={`category-badge ${categoryClass}`}>
          <span className="badge-dot" aria-hidden="true" />
          {categoryLabel}
          {isAutomatedIncident && (
            <span
              className="badge-auto-label"
              title={incidentEvidence.length
                ? `Automated classification evidence: ${incidentEvidence.join(' | ')}`
                : 'Automated classification; verify the incident against the original report.'}
            >
              Auto
            </span>
          )}
        </span>
        {formatPublication(article) && (
          <time dateTime={article.published_at || article.published_on} className="card-timestamp">
            {formatPublication(article)}
          </time>
        )}
      </div>

      {article.image_url && !videoEmbedUrl && !isDirectVideo && (
        <a
          href={article.url}
          target="_blank"
          rel="noopener noreferrer"
          className="card-media"
          aria-label={`Open image for ${article.title}`}
        >
          <img
            className="card-image"
            src={article.image_url}
            alt={article.title}
            loading="lazy"
            onLoad={() => reportMedia('image', 'loaded')}
            onError={(event) => {
              reportMedia('image', 'failed')
              const mediaLink = event.currentTarget.closest('.card-media')
              if (mediaLink) mediaLink.style.display = 'none'
            }}
          />
        </a>
      )}

      {article.video_url && (
        <div className="card-video">
          {videoEmbedUrl ? (
            <iframe
              src={videoEmbedUrl}
              title={`Video: ${article.title}`}
              loading="lazy"
              onLoad={() => reportMedia('embed', 'loaded')}
              onError={() => reportMedia('embed', 'failed')}
              allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
              allowFullScreen
            />
          ) : isDirectVideo ? (
            <video
              controls
              preload="metadata"
              aria-label={`Video: ${article.title}`}
              onLoadedData={() => reportMedia('video', 'loaded')}
              onError={() => reportMedia('video', 'failed')}
            >
              <source src={article.video_url} type={article.video_type} />
            </video>
          ) : (
            <span className="card-video-link">Video available from original publisher</span>
          )}
          <a
            href={article.url}
            target="_blank"
            rel="noopener noreferrer"
            className="card-video-link"
          >
            Open original video/article
          </a>
        </div>
      )}

      <div className="card-body">
        {(article.source || article.language || article.country) && (
          <p className="card-source">
            {article.source}
            {article.language && <span className="card-language"> · {article.language}</span>}
            {article.country && <span className="card-language"> · {article.country}</span>}
          </p>
        )}
        <h3 className="card-headline">
          <a
            href={article.url}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={`Read article: ${hasEnglishTranslation ? article.translated_title : article.title} on ${article.source}`}
          >
            {hasEnglishTranslation ? article.translated_title : article.title}
          </a>
        </h3>

        {article.summary && (
          <p className="card-summary">
            {article.summary}
          </p>
        )}
        {incidentSubtypes.length > 0 && (
          <p className="card-summary">
            <b>Incident signals:</b>{' '}
            {incidentSubtypes.map((subtype) => subtype.replace(/_/g, ' ')).join(', ')}
          </p>
        )}
        {hasEnglishTranslation && (
          <div className="card-translation">
            <p className="card-translation-label">Original Headline</p>
            <p className="card-translation-headline">
              {article.title}
            </p>
          </div>
        )}
        {otherReports.length > 0 && (
          <details className="card-related-reports">
            <summary>Other reporting sources ({otherReports.length})</summary>
            {otherReports.map((report) => (
              <p key={`${report.url}-${report.source || ''}`}>
                <a href={report.url} target="_blank" rel="noopener noreferrer">
                  {report.title || report.source || report.url}
                </a>
                {report.source && report.title && <span> · {report.source}</span>}
              </p>
            ))}
          </details>
        )}
      </div>

      <div className="card-footer">
        <span className="card-number" aria-hidden="true">
          {String(index + 1).padStart(2, '0')}
        </span>
        <a
          className="article-link"
          href={article.url}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`Open original report from ${article.source}`}
        >
          <span>Original Report</span>
          <svg
            className="link-arrow"
            width="12"
            height="12"
            viewBox="0 0 12 12"
            fill="none"
            aria-hidden="true"
          >
            <path
              d="M2.5 9.5L9.5 2.5M9.5 2.5H4.5M9.5 2.5V7.5"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </a>
      </div>
    </motion.article>
  )
})

export default NewsCard
