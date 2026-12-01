# NLETA VT News - Project Audit Report

**Audit date:** 18 October 2026 (Asia/Kolkata)  
**Scope:** Read-only review of the current project. No application code, settings, dependencies, or source data were changed for this audit. This report is the only file created.

## Executive summary

The application is a React/Vite frontend backed by a Django REST Framework API. The API fetches public RSS/Atom, HTML, and JSON endpoints, validates and filters candidate articles, and keeps accepted stories in a process-local in-memory cache. A separate Django management command periodically requests refreshes. There is no database-backed article history, no image pipeline, and no static/demo article fallback in the production UI.

The repeated number **50** has a definite API-level explanation but does not, by itself, explain a current 50-card display:

- `GET /api/news/` defaults to `limit=50` in `backend/news/views.py`.
- The current frontend explicitly requests `limit=100` in `frontend/src/services/newsApi.js`.
- The cache has no 50-item capacity. It is built from the currently retained source results and deduplicated.
- The API reports the unpaginated filtered `count`, the returned page, and a `truncated` flag.
- The backend was not running at audit time, so no live cache size or current 50-card UI result could be observed. The README documents a previous run with 50 accepted articles, but that is not a current runtime measurement and has no retained refresh log in the project.

The current source registry contains **60 candidates**, of which **10 have configured fetch endpoints**. This differs from the source registry comment (52 candidates) and README sections saying 27/28 candidates and five feeds. The API and its in-memory source status were unavailable at audit time; therefore current fetch outcomes, last-success timestamps, live article counts, and scheduler state are unknown rather than assumed.

## Evidence and confidence labels

- **Verified in code:** directly read from the current files.
- **Verified by command:** observed during this audit by an executed command.
- **Documented historical claim:** stated in `README.md`, but not independently reproduced from retained logs or a running service.
- **Unknown at audit time:** cannot be established from code alone and was unavailable from the live API.

## 1. Architecture and project structure

```text
nleta-vt-news/
  backend/
    manage.py
    config/
      settings.py
      urls.py
      asgi.py
      wsgi.py
    news/
      views.py
      serializers.py
      urls.py
      management/commands/run_news_scheduler.py
      services/
        source_registry.py
        fetcher.py
        article_validator.py
        relevance.py
        incident_classifier.py
        deduplicator.py
        scheduler.py
      tests/
  frontend/
    index.html
    package.json
    vite.config.js
    tailwind.config.js
    postcss.config.js
    src/
      main.jsx
      App.jsx
      style.css
      services/newsApi.js
      components/FilterBar.jsx
      components/NewsCard.jsx
    dist/                 # existing production build output
  README.md
  PROJECT_AUDIT_REPORT.md
  package-lock.json       # root-level lockfile, with no root package.json
```

### Technologies actually present

- **Frontend:** React 18, JavaScript JSX, Vite 5, Framer Motion, GSAP, Tailwind CSS and authored CSS.
- **Backend:** Python 3.13.2 in the existing backend virtual environment, Django 5.2, Django REST Framework, `requests`, Beautiful Soup and `python-dateutil`.
- **Storage:** Django is configured with the dummy database backend; the article cache and source/scheduler status live only in Python process memory.
- **No Node/Express backend, TypeScript, persistent article database, API pagination framework, or user authentication flow** was found.
- Tailwind is configured and imported through PostCSS, but the UI primarily uses semantic CSS classes in `style.css`.
- Framer Motion is used by the rendered app and article cards. GSAP animates the masthead. `ScrollTrigger` is imported and registered, but no actual `scrollTrigger` animation is configured in `App.jsx`; ScrollTrigger itself is not meaningfully used.

Key files: [backend/config/settings.py](./backend/config/settings.py), [backend/config/urls.py](./backend/config/urls.py), [frontend/src/main.jsx](./frontend/src/main.jsx), [frontend/src/App.jsx](./frontend/src/App.jsx), [frontend/src/services/newsApi.js](./frontend/src/services/newsApi.js).

## 2. Frontend-to-backend data flow

1. `frontend/src/main.jsx` mounts `App` under `React.StrictMode`.
2. `App.jsx` initializes date filter `all` and incident filter `null`.
3. On mount and after either filter changes, `App.jsx` calls `getNews({ date, incident })` and `getNewsStatus()` concurrently with `Promise.all`.
4. `frontend/src/services/newsApi.js` uses `VITE_API_BASE_URL` when set, otherwise `/api/news/`. It sends `GET /api/news/?date=<...>&limit=100[&incident=<...>]`, plus `GET /api/news/status/`.
5. During Vite development, `frontend/vite.config.js` proxies `/api` to `http://127.0.0.1:8000` by default; `VITE_API_PROXY_TARGET` can override that target.
6. The Django API filters its process-local cache, serializes the page, and sends the stories and freshness fields back as JSON.
7. `App.jsx` renders the returned `results` in the editorial grid. `NewsCard.jsx` renders the source, headline, date, optional summary, and the exact URL supplied by the backend.

The frontend does not call publisher endpoints directly, does not synthesize article cards, and does not supply a mock response when the API is unavailable. It shows an error or empty state instead.

### Request overlap and stale results

`App.jsx` uses an `active` boolean in the effect cleanup, so responses from a superseded filter request are prevented from updating state. Requests are not aborted with `AbortController`, so overlapping requests may continue in the background. `Promise.all` also requests status again for every filter change even though status is not filter-dependent. `React.StrictMode` may issue a development-only second mount effect. These behaviors can create duplicate network work, but the active guard prevents stale successful responses from replacing the newest selection.

## 3. News fetch, cache, and scheduler flow

### Fetch path

- `source_registry.py` defines source records. A source is treated as enabled by `refresh_sources()` exactly when `feed_url` is non-empty.
- `refresh_sources()` submits due endpoints to a `ThreadPoolExecutor` with at most four concurrent requests. Per-source minimum intervals can skip a source even when the recurring scheduler calls refresh.
- `_request_source()` performs an HTTP GET with a timeout and redirects enabled, then selects an adapter by `method`.
- Implemented adapters are RSS/Atom (`rss`), Elevator World HTML (`elevatorworld_html`), generic article-card HTML (`permitted_public_html`), and CPSC JSON (`cpsc_json`).
- Parsed candidates are passed through relevance checks, source-domain URL validation, date validation, incident classification, and URL deduplication.
- A successful source response replaces that source's prior accepted cache entries; a source failure retains its previous entries. A `304 Not Modified` response preserves the source's previous cache entries.
- Global cache entries are deduplicated across sources. No explicit item-count capacity, age cutoff, disk persistence, or retention policy appears in the cache code.

### Stage counts and their limitations

`fetcher.py` records discovered/received, parsed, relevance, URL, date, duplicate, accepted, and error information under source diagnostics. However:

- `parsed` is the number of entries converted into parser dictionaries, not the number that have a valid title, date, and original article URL.
- Aggregate diagnostics in a refresh response are summed from every active source's stored status, including a source skipped on this run or a source with old diagnostics after a failure. Therefore those aggregates can mix current and prior run results.
- A source in `304 Not Modified` updates status but keeps the prior counts.
- Counts displayed in an old refresh response or status snapshot should not be interpreted as a clean per-run funnel unless all source timestamps and outcomes are checked.

### Scheduler

- `backend/news/management/commands/run_news_scheduler.py` is a separate, recurring command. It requests an API refresh immediately, then sleeps for `NEWS_REFRESH_INTERVAL_SECONDS` (default 300 seconds).
- `backend/news/services/scheduler.py` posts to `NEWS_API_REFRESH_URL`, defaulting to `http://127.0.0.1:8000/api/news/refresh/`.
- The scheduler communicates with the Django API; the API process owns the source fetching and cache. The scheduler is not launched by `runserver`.
- The refresh endpoint is loopback-restricted outside Django debug mode and supports a scheduler token. Refresh requests are cooldown-limited (default 60 seconds).
- The scheduler-active status is an in-memory heartbeat lease, not an operating-system process check. Its validity window is 1.5 refresh intervals (450 seconds at the default five-minute interval).
- Restarting the API clears cached articles, source status, conditional request headers, and the heartbeat. Running several API workers would create separate process-local caches and status.

### Current API endpoints

- `GET /api/news/`: filtered stories (default `date=all`, default `limit=50`).
- `GET /api/news/status/`: scheduler/cache freshness and all 60 source records.
- `POST /api/news/refresh/`: asks the API to fetch configured sources; restricted/cooldown-limited as described above.

## 4. Source-by-source status

### Audit-time runtime availability

**Verified by command:** requests to both `http://127.0.0.1:8000/api/news/` and `http://127.0.0.1:8000/api/news/status/` failed with “Unable to connect to the remote server.” Consequently, for all 10 enabled sources, latest HTTP result, `last_success_at`, current parsed counts, current relevant counts, and current cache contribution are **unknown at audit time**. No network refresh was initiated for this audit.

The following table is the source configuration as currently present in `source_registry.py`. “Enabled” means only that an endpoint is configured and included in the scheduler's fetch list. It is not proof of current reachability, successful parsing, publisher reuse permission, or relevant article discovery.

#### Enabled endpoints (10)

| # | Source | Method | Endpoint | Enabled | Latest fetch / last success at audit |
|---:|---|---|---|---|---|
| 1 | Elevator World - Global News | `elevatorworld_html` | `https://elevatorworld.com/news/` | Yes | Unknown; API unavailable |
| 2 | Elevator World India | `elevatorworld_html` | `https://elevatorworld.com/india/` | Yes | Unknown; API unavailable |
| 3 | U.S. CPSC Recalls | `cpsc_json` | `https://www.saferproducts.gov/RestWebServices/Recall?format=json&RecallTitle=elevator` | Yes | Unknown; API unavailable |
| 4 | LEIA | `rss` | `https://www.leia.co.uk/feed/` | Yes | Unknown; API unavailable |
| 5 | UK HSE Press | `rss` | `https://press.hse.gov.uk/feed/` | Yes | Unknown; API unavailable |
| 6 | The Indian Express | `rss` | `https://indianexpress.com/feed/` | Yes | Unknown; API unavailable |
| 7 | The Hindu | `rss` | `https://www.thehindu.com/feeder/default.rss` | Yes | Unknown; API unavailable |
| 8 | The Hindu - Chennai | `rss` | `https://www.thehindu.com/news/cities/chennai/feeder/default.rss` | Yes | Unknown; API unavailable |
| 9 | Hindustan Times | `rss` | `https://www.hindustantimes.com/feeds/rss/india-news/rssfeed.xml` | Yes | Unknown; API unavailable |
| 10 | NDTV | `rss` | `https://feeds.feedburner.com/ndtvnews-india-news` | Yes | Unknown; API unavailable |

Every enabled source currently has `initial_status="not_yet_verified"` in the registry. Its runtime status should only become operational after a successful API refresh. Some registry notes assert endpoint behavior, but these notes are not current runtime results.

#### Candidates without a configured fetch endpoint (50)

All rows below have an empty `feed_url`; they are **not fetched by the application's scheduler**. `unverified` is their configured adapter method. Except where shown, their registry initial status is `not_yet_verified`. Their domain column is the registry's domain value, not a verified feed endpoint.

| # | Candidate | Registry domain | Initial status | Endpoint / latest fetch |
|---:|---|---|---|---|
| 11 | Elevator World India News | `elevatorworld.com` | `access_restricted` | No endpoint configured; not fetched |
| 12 | BIS | `bis.gov.in` | `not_yet_verified` | No endpoint configured; not fetched |
| 13 | BIS Standards Portal | `standards.bis.gov.in` | `not_yet_verified` | No endpoint configured; not fetched |
| 14 | NLETA | none | `not_yet_verified` | No endpoint/domain configured; not fetched |
| 15 | UP Lift Inspection Portal | none | `not_yet_verified` | No endpoint/domain configured; not fetched |
| 16 | Times of India | `timesofindia.indiatimes.com` | `unsupported` | No endpoint configured; not fetched |
| 17 | Otis | `otis.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 18 | KONE India | `kone.in` | `not_yet_verified` | No endpoint configured; not fetched |
| 19 | Schindler India | `schindler.in` | `not_yet_verified` | No endpoint configured; not fetched |
| 20 | TK Elevator India | `tkelevator.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 21 | Delhi Metro Rail Corporation | `delhimetrorail.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 22 | Chennai Metro Rail Limited | `chennaimetrorail.org` | `not_yet_verified` | No endpoint configured; not fetched |
| 23 | Mumbai Metro Rail Corporation Limited | `mmrcl.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 24 | Bengaluru Metro Rail Corporation | `english.bmrc.co.in` | `not_yet_verified` | No endpoint configured; not fetched |
| 25 | Maha Metro | `mahametro.org` | `not_yet_verified` | No endpoint configured; not fetched |
| 26 | Kochi Metro Rail Limited | `kochimetro.org` | `not_yet_verified` | No endpoint configured; not fetched |
| 27 | MTA Elevator & Escalator Status | `mta.info` | `not_yet_verified` | No endpoint configured; not fetched |
| 28 | Transport for London | `tfl.gov.uk` | `not_yet_verified` | No endpoint configured; not fetched |
| 29 | Singapore SMRT | `smrt.com.sg` | `not_yet_verified` | No endpoint configured; not fetched |
| 30 | Airports Authority of India | `aai.aero` | `not_yet_verified` | No endpoint configured; not fetched |
| 31 | BLR Airport | `bengaluruairport.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 32 | GMR Group | `gmrgroup.in` | `not_yet_verified` | No endpoint configured; not fetched |
| 33 | U.S. OSHA | `osha.gov` | `not_yet_verified` | No endpoint configured; not fetched |
| 34 | Safe Work Australia | `safeworkaustralia.gov.au` | `not_yet_verified` | No endpoint configured; not fetched |
| 35 | EMSD Hong Kong | `emsd.gov.hk` | `not_yet_verified` | No endpoint configured; not fetched |
| 36 | BCA Singapore | `bca.gov.sg` | `not_yet_verified` | No endpoint configured; not fetched |
| 37 | NYC Department of Buildings | `nyc.gov` | `not_yet_verified` | No endpoint configured; not fetched |
| 38 | Chicago Department of Buildings | `chicago.gov` | `not_yet_verified` | No endpoint configured; not fetched |
| 39 | California DOSH Elevator Unit | `dir.ca.gov` | `not_yet_verified` | No endpoint configured; not fetched |
| 40 | Transport Canada | `tc.canada.ca` | `not_yet_verified` | No endpoint configured; not fetched |
| 41 | KONE Global | `kone.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 42 | Schindler Global | `schindler.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 43 | Mitsubishi Electric Building Solutions | `mitsubishielectric.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 44 | Hitachi Building Systems | `hitachi.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 45 | Fujitec | `fujitec.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 46 | Hyundai Elevator | `hyundaielevator.co.kr` | `not_yet_verified` | No endpoint configured; not fetched |
| 47 | Wittur Group | `wittur.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 48 | NAEC | `naec.org` | `not_yet_verified` | No endpoint configured; not fetched |
| 49 | European Lift Association | `ela-eeig.eu` | `not_yet_verified` | No endpoint configured; not fetched |
| 50 | VDMA Lifts and Escalators | `vdma.org` | `not_yet_verified` | No endpoint configured; not fetched |
| 51 | IAEC | `iaec.org` | `not_yet_verified` | No endpoint configured; not fetched |
| 52 | ASME Standards | `asme.org` | `not_yet_verified` | No endpoint configured; not fetched |
| 53 | ISO TC 178 | `iso.org` | `not_yet_verified` | No endpoint configured; not fetched |
| 54 | Lift Journal | `lift-journal.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 55 | Elevatori Magazine | `elevatori-magazine.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 56 | Subir & Bajar | `subirybajar.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 57 | Lift and Hoist International | `liftandhoist.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 58 | ET Infra | `infra.economictimes.indiatimes.com` | `not_yet_verified` | No endpoint configured; not fetched |
| 59 | Construction World | `constructionworld.in` | `not_yet_verified` | No endpoint configured; not fetched |
| 60 | Business Standard | `business-standard.com` | `not_yet_verified` | No endpoint configured; not fetched |

### Historical source evidence retained in the README

These figures describe earlier checks recorded in documentation, not the live state during this audit:

- A detailed earlier run claims **5 requests, 5 HTTP successes, 440 records received/parsed, 0 relevant, and 0 accepted**. The listed feeds were The Indian Express (200), The Hindu (60), The Hindu Chennai (60), Hindustan Times (100), and NDTV (20).
- A later README verification section claims **10 endpoints, 526 parsed items, and 50 accepted stories**, but provides no captured endpoint-by-endpoint response/status table or refresh log for that run.
- The earlier detailed run and the later summary are inconsistent. Neither can be treated as the current API result.
- Older README sections also refer to 27 or 28 candidates, whereas the current source registry contains 60. Its own comment says 52, which is also not the actual count.
- The README lists earlier archived-story investigations and indicates that they were not inserted into production cache. Historical README descriptions are not proof that an article remains in a currently reachable feed or cache.

Documented examples of stories previously found outside the then-current feed windows include:

- Elevator World, “Interview Discusses New Metro/Railway Project”, listed as 2 October 2026: https://elevatorworld.com/article/interview-discusses-new-metro-railway-project/
- The Indian Express, “Delhi: Escalator at Metro station goes in reverse, 4 injured”, dated 5 December 2016: https://indianexpress.com/article/cities/delhi/delhi-escalator-at-metro-station-goes-in-reverse-4-injured-4410613/
- The Hindu, “Chennai Metro Rail’s Phase II stations plagued by minor leakages”, dated 15 October 2026 at 23:49:34 IST: https://www.thehindu.com/news/cities/chennai/metro-rails-phase-ii-stations-plagued-by-minor-leakages/article71589070.ece

These are documented prior research leads, not articles observed in the current live API response. The README reports that Google News RSS was excluded because its terms limited use to personal/non-commercial feed readers; no application integration should be inferred from the research discovery path.

## 5. The repeated 50-article count

### What the current code proves

1. `backend/news/views.py` parses `limit` with default `"50"` and enforces a range of 1-100.
2. It calls `filter_articles()` for the entire current in-memory cache, then selects `page = filtered[:limit]`.
3. The API's `count` is `len(filtered)` before slicing; `truncated` is true only when that value exceeds `limit`.
4. `frontend/src/services/newsApi.js` always adds `limit=100`, so the current frontend does not use the API's default 50.
5. There is no `MAX_CACHE_SIZE`, `[:50]` cache truncation, eviction-by-count, or 50-item limit in `fetcher.py`.
6. `App.jsx` renders the array returned by the API. It labels a truncated result “latest 100” when the backend says `truncated`.

### Finding

- A direct API client that omits `limit` will receive at most 50 stories even if the cache has more.
- Under the current frontend code, a display of exactly 50 stories means the current filtered cache/API result likely contains 50, or the running frontend/backend differs from the files inspected. It is **not** explained by the current frontend's request limit.
- The README's unverified previous claim of 50 accepted stories is consistent with a cache containing 50, but cannot establish the cause of a current UI observation.
- Because the live API is not running and there are no committed logs or Git history, the precise runtime cause of the user's repeated 50-card observation remains **unverified**.
- The source windows, relevance/date/URL rejection, duplicate removal, and successful-source replacement can all affect how many stories enter the cache. No current counter evidence is available to identify which affected the reported count.

### How to reproduce the limit distinction

Once the API is running and has refreshed:

- `GET /api/news/` tests the API default page limit of 50.
- `GET /api/news/?limit=100` tests the frontend's maximum page size.
- Compare `count`, `limit`, `truncated`, and `len(results)`. If `count` is 50, the cache has 50 matching records; if `count` is greater than 50 but the first response has 50 results and `truncated=true`, the API default page limit explains that direct client's 50.
- Compare with the browser's `/api/news/?date=all&limit=100` request and displayed `results`.

## 6. Filter and timezone audit
### Filter implementation

- `FilterBar.jsx` provides exactly the five controls: `Today`, `Previous`, `All`, `Fatal`, and `Injuries`.
- Date and incident filters are independent state values in `App.jsx`. Changing the date does not clear incident selection, and changing incident does not clear date selection. The API intersects the conditions.
- Selecting the active date option toggles back to `All`; selecting `All` does not change the incident filter. Fatal/Injuries each toggle independently to/from no incident filter.
- A separate Reset filters action sets date to `all` and incident to `null`.
- The API accepts `date=today|previous|all` and `incident=fatal|injuries` (or omission); invalid values return HTTP 400.

### Date behavior

- Django settings set `TIME_ZONE = "Asia/Kolkata"` and `USE_TZ = True`.
- Timed articles are parsed only when the publisher date includes a timezone/offset. The API's `today` boundary and timed article day use Django's default timezone.
- The frontend formats timestamped articles and its header date with `Asia/Kolkata`.
- Date-only source records are preserved separately as `published_on`; they are not given a fabricated `published_at`. `NewsCard.jsx` displays those as a date without a time.
- `Previous` includes dates strictly before the current India calendar day. `All` means all articles currently cached, not an unlimited publisher archive.
- A story absent from the in-memory cache cannot be found by `Previous` or `All`; those filters do not initiate historical search.

### Risks

- No `AbortController` is used, so obsolete network traffic continues, although its response is guarded from updating state.
- Both news and status endpoints are re-requested after every filter change.
- Date-only article sorting uses a synthetic midnight string only as an ordering key in `filter_articles`; the serializer and card preserve date-only precision. This is not exposed as a publication timestamp.
- No runtime filter interaction could be checked against the currently unavailable API during this audit. Unit tests exercise combined filters and an Asia/Kolkata UTC-boundary case.

## 7. Article cards, metadata, and images
- Headline and URL originate from each parsed publisher record; accepted URLs are normalized and checked to remain on the source's registered domain.
- Publisher name comes from the source registry entry, not from a publisher page's parsed byline.
- Publication time/date comes from RSS/Atom metadata, HTML `<time>` or date text, or CPSC `RecallDate`. Invalid/missing timezone-aware timestamps are rejected unless a valid date-only field is provided.
- Summary comes from the source record's RSS/Atom description/content, HTML excerpt/paragraph, or CPSC description. It may be blank; there is no generated summary.
- Retrieval timestamp is assigned by the API when it reads the source.
- Incident flags and evidence are derived by `incident_classifier.py` from the title and summary, using regular-expression evidence and guards for denial, hypotheticals, allegations, and historical wording.
- No parser extracts image URLs or image metadata. `ArticleSerializer` has no image field, and `NewsCard.jsx` has no image element. Cards are therefore text-only; they do not omit an available image field because no such field is produced or rendered.
- Cards link both the headline and “Original Report” action to the backend-provided article URL using a new tab and `rel="noopener noreferrer"`.

## 8. Implemented feature status

| Feature | Status | Evidence / responsible files |
|---|---|---|
| Editorial responsive React UI | Implemented in source; not visually re-verified in this audit | `frontend/src/App.jsx`, `frontend/src/style.css`, `NewsCard.jsx` |
| Five compact independent filters | Implemented; combined-filter behavior covered by backend tests | `FilterBar.jsx`, `App.jsx`, `views.py`, `test_api.py` |
| Original publisher links | Implemented when an article passes URL validation | `article_validator.py`, `NewsCard.jsx` |
| Source/status diagnostics UI | Implemented; current runtime data unavailable | `App.jsx`, `/api/news/status/`, `SourceStatusSerializer` |
| RSS/Atom ingestion | Implemented for configured RSS sources | `fetcher.py::parse_rss` |
| Elevator World HTML ingestion | Adapter implemented and used by two configured entries; current operational behavior unknown | `fetcher.py::parse_elevatorworld_html` |
| Generic permitted HTML ingestion | Adapter exists but no current registry entry uses it | `fetcher.py::_parse_html_articles` |
| CPSC JSON ingestion | Adapter implemented; current retrieval/acceptance unknown | `fetcher.py::parse_cpsc_recalls` |
| Relevance and incident classification | Implemented as regex rules; accuracy depends on metadata text | `relevance.py`, `incident_classifier.py` |
| URL/date validation and dedupe | Implemented; publisher date metadata can be incomplete | `article_validator.py`, `deduplicator.py` |
| Recurring refresh scheduler | Command implemented; no live heartbeat observed at audit | `run_news_scheduler.py`, `scheduler.py`, `views.py` |
| Process-local article cache | Implemented; cleared on API restart | `fetcher.py` |
| Scroll animations | Framer Motion and GSAP masthead animation are used; actual GSAP ScrollTrigger animation is absent | `App.jsx`, `NewsCard.jsx` |
| Images | Not implemented in parser, API, or card | `fetcher.py`, `serializers.py`, `NewsCard.jsx` |
| Persistent historical archive | Not implemented | No database models; dummy database backend |
| Production demo/fallback news | None found | UI error/empty states; source-driven API data |

Synthetic article objects do appear in unit tests such as `backend/news/tests/test_api.py`; they are test fixtures, not production fallback or demo news.

## 9. Git history, project state, and configuration

### Git

- `git status`, `git log`, and `git rev-parse --show-toplevel` failed because the workspace and project folder have no `.git` repository.
- A read-only search under the workspace parent found no `.git` directory.
- No commit history, authorship, staged/unstaged diff, branch, or assistant attribution can be established. Changes cannot be classified as originating from Copilot, Antigravity, or another assistant from available project evidence.

### Current project files and dependency state

- `backend/.venv` and `frontend/node_modules` exist.
- The backend audit test command ran using the existing virtual environment; no missing package was reported.
- There is a root `package-lock.json` and a separate `frontend/package-lock.json`, but no root `package.json`. Frontend npm commands should be run from `frontend`.
- No `.env` file was found. Environment variable names below are configured as optional/defaulted in `settings.py` and `vite.config.js`.
- Existing `frontend/dist/` output was present. A production build was not run during this audit to avoid writing generated artifacts.
- Tailwind's config maps display font to Manrope, but `frontend/index.html` imports DM Sans and Oswald. This is a minor font configuration inconsistency; the custom CSS sets DM Sans globally.

### Environment variables

Backend:

- `DJANGO_SECRET_KEY` (default is an explicitly development-only value; must be overridden outside development).
- `DJANGO_DEBUG` (defaults to `true`).
- `DJANGO_ALLOWED_HOSTS` (defaults to local/test hosts).
- `CORS_ALLOWED_ORIGINS` (defaults to localhost/127.0.0.1 port 5173).
- `NEWS_REFRESH_INTERVAL_SECONDS` (default `300`).
- `NEWS_REFRESH_COOLDOWN_SECONDS` (default `60`).
- `NEWS_SCHEDULER_TOKEN` (default empty; scheduler uses the fallback header value `1` when empty).
- `NEWS_API_REFRESH_URL` (scheduler-only override; default `http://127.0.0.1:8000/api/news/refresh/`).

Frontend:

- `VITE_API_BASE_URL` (optional direct API base; default `/api/news/`).
- `VITE_API_PROXY_TARGET` (optional Vite development proxy target; default `http://127.0.0.1:8000`).

No secret values are included in this report.

## 10. Validation and observations made for this audit

- **Backend tests:** `python manage.py test news.tests` completed successfully: **44 tests passed**. Django reported no system-check issues. The test suite uses mocked/fake feed responses for pipeline cases; it does not prove current publisher reachability.
- **Django check:** `python manage.py check` completed successfully: **no issues**.
- **Python runtime:** existing backend virtual environment reports Python 3.13.2.
- **API probe:** current requests to `/api/news/` and `/api/news/status/` on `127.0.0.1:8000` failed to connect.
- **Frontend production build:** not run in this audit; no new build result is claimed.
- **Browser/responsive validation:** not run in this audit.
- **Current source refresh/scheduler:** not run in this audit; no current source success or scheduler-running claim is made.

## 11. Risks, bugs, and missing evidence

1. **High - source and documentation inventory diverged.** The executable registry has 60 records and 10 enabled endpoints, but its comment says 52 and README passages refer to 27/28 candidates and five feeds. This makes operators unsure which source set is actually polled.
2. **High - no observable current runtime.** The API is down, and all fetch timestamps, source outcomes, current cache size, scheduler status, and current article links are unavailable. The README's later “50 stories” claim is not backed by a committed log.
3. **High - process-local cache is volatile.** API restarts erase all stories and source evidence; `All`/`Previous` are not a durable history.
4. **Medium - the common API default is 50.** Clients that omit `limit` are silently returned at most 50 records, although the response exposes `truncated`. The current frontend explicitly requests 100.
5. **Medium - diagnostics can be stale/mixed across refreshes.** Aggregate refresh counts include stored per-source diagnostics for skipped or failed endpoints. They are not guaranteed to describe only the refresh response's `sources_attempted`.
6. **Medium - enabled is not verified/live.** All 10 active registry records begin as `not_yet_verified`; current source states could not be read. Registry notes that sound affirmative are not a substitute for a recent HTTP result and parsed content.
7. **Medium - endpoint access and content-use terms are not uniformly verified.** The README says access/reuse permission remained unconfirmed for several feeds. A technically successful request or robots allowance does not establish content reuse permission.
8. **Medium - filters only search cached feed windows.** The current code does not search historical publisher archives or a persistent store; previous research leads will not appear unless a configured source returns them.
9. **Medium - untrusted source metadata can fail validation.** Missing/naive dates, generic URLs, cross-domain links, and unrelated titles are rejected. This is intentional validation but source-level rejection metrics are required to distinguish a real coverage gap from a parser/filter issue.
10. **Low - redundant status requests and un-aborted stale traffic.** Every filter change reloads status and does not cancel old HTTP work, though stale response state updates are guarded.
11. **Low - ScrollTrigger is registered but unused.** GSAP's masthead animation works independently of ScrollTrigger; the dependency/import is misleading if an actual scroll-linked animation was intended.
12. **Low - no article images.** There is no image metadata path or card rendering, so article imagery is unavailable by design in current implementation.
13. **Configuration risk - production defaults are development-oriented.** `DEBUG` defaults true and a development-only secret key is supplied if unset. The README correctly instructs setting secure production variables, but those safeguards are not enforced by default.
14. **Low - build/dependency metadata duplication.** Root lockfile exists without a root package manifest; frontend has its own manifest and lockfile.

## 12. Recommended follow-up, prioritized

1. **P1 - Reconcile source inventory and documentation.** Make registry counts, enabled endpoint count, source status terminology, and README describe the same actual configuration; identify owners and permitted use for every enabled feed.
2. **P1 - Capture verifiable live refresh evidence.** Start API and scheduler, capture `/api/news/status/` before and after a real refresh, and persist an operator-visible diagnostic log with timestamps, source HTTP status, parser counts, rejections, deduplications, and accepted totals.
3. **P1 - Establish historical storage requirements.** Decide whether `All` and `Previous` should mean only the current source feed windows or a durable archive; current process-local cache does not retain history across restarts.
4. **P2 - Clarify API pagination/default.** Consider aligning direct API default and frontend page size, and make truncated results/pagination explicit so 50 is not mistaken for cache capacity.
5. **P2 - Make diagnostics per-run.** Return separate counters for this refresh and last-known source totals; explicitly mark skipped, 304, failed, and never-attempted sources.
6. **P2 - Verify source endpoints and permissions.** Confirm each enabled endpoint's current response format, allowed polling cadence, canonical article URLs, date precision, and reuse/linking terms before treating it as operational.
7. **P2 - Add tests for current source contracts.** Keep integration tests mocked for repeatability, but separately run a controlled live-source smoke check and record that it is time-specific. Include an end-to-end assertion that the CPSC source's returned URL host passes the configured domain validation.
8. **P3 - Reduce duplicate frontend traffic.** Fetch status independently from filter-dependent news, and consider aborting superseded news requests.
9. **P3 - Resolve incomplete UI/config items.** Either implement a real ScrollTrigger animation or remove its unused registration; decide whether image cards are in scope; align configured/imported display fonts.
10. **P1 - Enforce production settings.** Fail startup when `DEBUG=false` and the secret key/allowed hosts are not explicitly configured; use a private scheduler token for non-development deployment.

## 13. Startup and reproduction commands

Run from separate PowerShell terminals from the project folders shown.

### Backend API

```powershell
Set-Location "C:\Users\ajays\OneDrive\Desktop\Nelta_VT_News\nleta-vt-news\backend"
.\.venv\Scripts\Activate.ps1
python manage.py check
python manage.py runserver 127.0.0.1:8000
```

### Scheduler

```powershell
Set-Location "C:\Users\ajays\OneDrive\Desktop\Nelta_VT_News\nleta-vt-news\backend"
.\.venv\Scripts\Activate.ps1
python manage.py run_news_scheduler
```

### Frontend

```powershell
Set-Location "C:\Users\ajays\OneDrive\Desktop\Nelta_VT_News\nleta-vt-news\frontend"
npm run dev
```

Open `http://127.0.0.1:5173/`. In a separate PowerShell window, inspect live status and page-limit behavior:

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/api/news/status/"
Invoke-RestMethod "http://127.0.0.1:8000/api/news/?date=all"
Invoke-RestMethod "http://127.0.0.1:8000/api/news/?date=all&limit=100"
Invoke-RestMethod "http://127.0.0.1:8000/api/news/?date=today&incident=fatal&limit=100"
Invoke-RestMethod "http://127.0.0.1:8000/api/news/?date=previous&incident=injuries&limit=100"
```

Run tests from `backend`:

```powershell
python manage.py test news.tests
```

Run a frontend production build from `frontend` when a build check is desired:

```powershell
npm run build
```

## YouTube Data API v3 integration preparation

This addendum records the YouTube setup implementation after the read-only audit above. It supersedes any earlier statements in this report about the YouTube request limit or pagination behavior; it does not revise the historical audit observations about other project areas.

### Implemented and connected

- Django loads `backend/.env` before reading application environment settings. `backend/.env` and `backend/.env.example` contain only the blank `YOUTUBE_DATA_API_KEY=` placeholder. The root `.gitignore` ignores `.env` and explicitly ignores `backend/.env`. This workspace has no Git repository, so ignore behavior was inspected in the ignore file but could not be verified with `git check-ignore`.
- The existing YouTube adapter uses YouTube Data API v3 `search.list`, with 25 rotating query combinations covering the five equipment groups, accident categories and industry news, including Hindi and selected other languages.
- Each source run issues one billable `search.list` call for up to 50 results. A continuation page token is persisted and resumed by a later run. A persistent UTC-day counter stops requests at 80 calls / 8,000 quota units, leaving headroom below the default daily quota. A failed network attempt conservatively counts against the local safety cap.
- Parsed video ID, channel name, title, description, upload date, thumbnail, language when supplied, and canonical watch URL flow through relevance validation, incident classification, deduplication, the persistent article cache and API serialization. Existing `NewsCard` support displays the genuine YouTube thumbnail/embed and links to the original video.
- Source diagnostics expose configuration state, latest successful-request metadata, errors, search query, discovered/relevant/unrelated counts, pagination and remaining daily safety budget. API-key values are not included in status responses; mocked regression coverage checks this.
- Setup, quota behavior, restart commands, diagnostic checks and the live-verification gate are documented in [README.md](./README.md).

### Current verification and next action

Validation complete: `python manage.py test news.tests --verbosity 1` passed all 93 backend tests; `python manage.py check` passed; `npm.cmd run build` passed. No real YouTube request has been made, and the source must not be described as live-verified. After the operator enters their own restricted key in `backend/.env`, restart the backend and scheduler using the README commands and inspect `/api/news/status/` after the scheduler's next YouTube run. Verify one genuine result through the existing pipeline and confirm diagnostics and logs contain no key.

Files changed for this setup: `.gitignore`, `README.md`, `PROJECT_AUDIT_REPORT.md`, `backend/.env`, `backend/.env.example`, `backend/config/settings.py`, `backend/requirements.txt`, `backend/news/services/discovery.py`, `backend/news/services/fetcher.py`, `backend/news/services/source_registry.py`, `backend/news/services/article_validator.py`, `backend/news/serializers.py`, `backend/news/tests/test_discovery.py`, and `backend/news/tests/test_api.py`.

## Relevance, duplicate, cache, and language correction — 31 October 2026

This addendum records the targeted dashboard correction. It supersedes the older YouTube relevance/display behavior and validation counts above; it does not claim that public source discovery or a live YouTube request succeeded.

### Changes made

- Relevance now requires evidence for one of the five approved equipment groups plus relevant incident/industry context. Explicit entertainment, fiction, prank, fitness/educational and non-vertical “lift” uses are rejected. YouTube incident videos additionally require a channel identifiable as news/official and a report-specific factual detail. Shorts are not rejected solely for being Shorts.
- Classification requires explicit evidence: electrocution without an explicit death is not Fatal. The Auto classification retains its evidence. Provider query terms alone are not treated as article evidence.
- The cache is reprocessed on backend startup. Rejected existing records remain in the cache with their rejection reason, but do not appear in the API feed. Successful source refreshes preserve those rejected cache records.
- Duplicate grouping now uses canonical URLs/video IDs or conservative agreement on publication date, equipment/category, location and distinctive incident details. The consolidated entry retains its original source links under “Other reporting sources.”
- Translations are title-only; original titles and descriptions remain unchanged. The frontend shows a distinct translation as “English Translation” and hides missing fields.

### Verification results

- Backend: `python manage.py test --verbosity 1` passed **102 tests**. `python manage.py check` passed with no issues.
- Frontend: `npm run build` passed using Vite 5.4.21; 395 modules transformed.
- The persisted cache contained 48 records when loaded by a fresh process. Reprocessing retained 11 visible articles and hid 37 rejected records, including **all 34 cached YouTube videos**. YouTube rejection reasons: 19 lacked an identifiable news/official channel; 1 lacked verifiable report detail; 11 matched entertainment/fiction; 3 used “lift” in a non-vertical sense. The other three rejected records lacked incident context (1) or approved-equipment evidence (2). Rejected source records were retained, not deleted.
- A fresh backend on a temporary local port, with no source refresh, returned Today **0**, Yesterday **0**, Previous **11**, and **0 YouTube videos**. The pre-existing port-8000 server initially still served its old in-memory snapshot (Today 24, Yesterday 15, Previous 14; 24 YouTube videos in Today), so its identified Django worker was restarted. Port 8000 was then rechecked against the updated code/cache and returned Today **0**, Yesterday **0**, Previous **11**, and **0 YouTube videos**.
- The independently running scheduler made a real YouTube `search.list` request after the backend restart. The API returned valid JSON with HTTP 200 and 50 parsed videos; all 50 were rejected before URL validation, so none entered the feed. Recorded reasons were: 34 channels not identifiable as news/official, 11 entertainment/fiction, 4 generic educational/fitness, and 1 without incident/industry context. The source now reports `operational_no_eligible_articles`, not a quota or permission error. Diagnostics showed 7 of the local daily 80-request safety budget used and 73 remaining. This was the scheduler's request; no credential value was read or displayed. No additional manual refresh was made.
- The scheduler was already running and remains active; it was not started for this change. Its concurrent GDELT request timed out, so this run does not establish a successful global news backfill. No live original Goa publisher report was verified.

### Regression examples and limits

- Rejected regression examples include “Trapped in an Elevator for 24 Hours” from an unidentified channel, a fictional businessman/elevator drama, a heavy-lift drone result, and a stair-climbing health video. The previously observed live cache also contained multiple story/drama/POV-style videos; those fail the new strict gates.
- Test fixtures retain a Japanese ANNnewsCH worker-death report as Fatal and a reported escalator rescue as Trapped / Rescue. The Goa lift-installation electrocution fixture is accepted as Other Accident, not Fatal, because its tested title/description do not themselves confirm a death. These are mocked classification regressions only, **not discovered or inserted live articles**. No live original Goa publisher report or current live YouTube result was verified in this run.
- The duplicate regression consolidates the two distinct Canacona report URLs into one entry with two source links while keeping the Delhi incident separate. This proves the unit-level merge behavior; no live-cache duplicate merge is claimed.

### Files changed for this correction

`README.md`, `PROJECT_AUDIT_REPORT.md`, `backend/news/services/relevance.py`, `backend/news/services/incident_classifier.py`, `backend/news/services/deduplicator.py`, `backend/news/services/fetcher.py`, `backend/news/services/article_validator.py`, `backend/news/services/discovery.py`, `backend/news/serializers.py`, `backend/news/services/translation.py`, `backend/news/tests/test_relevance.py`, `backend/news/tests/test_cache_store.py`, `backend/news/tests/test_discovery.py`, `backend/news/tests/test_translation.py`, `backend/news/tests/test_api.py`, and `frontend/src/components/NewsCard.jsx`.

## Historical YouTube discovery and live verification - 2 November 2026

This addendum supersedes the earlier YouTube setup and 31 October runtime claims where they conflict. It records the actual historical API run, final cache reprocessing, and the dashboard state verified after the relevance corrections.

### Implementation and corrections

- The YouTube plan contains 325 search combinations: five equipment groups, five incident/industry priorities, and 13 region/language settings. The first 50 plan entries were 25 global and 25 India-English searches. Remaining settings include India-Hindi, US-English, UK-English, French, German, Spanish, Portuguese, Japanese, Korean, Arabic, and Indonesian.
- Search requests use the full two-month Previous window in Asia/Kolkata, converted to `2026-09-01T18:30:00Z` through `2026-10-31T18:29:59Z` for this run. Region and relevance-language parameters are applied where configured. Per-query page tokens and the search cursor are persisted, each `search.list` call counts against the 80-request daily safety limit, and later runs accumulate results in the existing cache.
- YouTube incident acceptance now requires both a recognizable reporting/official channel and report-specific evidence. Specific-sounding descriptions alone no longer qualify generic history/story channels. Forklift incidents and general steel-beam lifting injuries are explicitly rejected as non-vertical-transportation content.
- Cached articles are reprocessed without deleting rejected YouTube records. The API Previous window, incoming-source retention check, and cache pruning now use a rolling two-calendar-month limit. A verified Gujarati death term is recognized for Fatal classification; the live News18 Gujarati lift report now classifies as Fatal.

### Live YouTube search and quota evidence

- The initial historical batch executed 50 real `search.list` requests. All 50 returned HTTP 200 and yielded 777 video records; 12 responses had continuation tokens still pending. The batch covered all five equipment groups and all five priorities across the first global and India-English blocks.
- At the latest observed scheduler request, the API returned HTTP 200 for an India-Hindi lift entrapment/rescue query. It returned 24 candidates; all 24 were rejected as unrelated, and none was accepted from that request. Diagnostics showed 58 daily search requests out of the configured 80-call safety budget (22 remaining), no YouTube API error, and the source status `operational_with_articles`. The recurring scheduler heartbeat was active. A separate GDELT request timed out; that is not a YouTube quota or permission error.
- The full 325-query plan and all pagination are **not complete**. The first 50 requests and 12 pending continuation tokens are evidence of progress, not evidence that no other videos exist. The scheduler must continue the persisted rotation under the daily cap.

### Reprocessed cache and dashboard evidence

- The persisted cache contains 75 records, including 65 YouTube records. Reprocessing retained 6 YouTube records and hid 59 rejected records without deleting them. Rejection reasons were: 38 unverified reporting channels, 2 reports without sufficient detail, 14 entertainment/fiction results, and 5 non-vertical uses of “lift”.
- The running Previous dashboard returned HTTP 200 and displayed 12 stories, including 6 YouTube cards. The retained live videos were:
  - Prudent Media Goa (`klWUwhx_lCo`), Canacona lift-installation electrocution report, Fatal.
  - ANNnewsCH (`gIjyKOrkNPo`), Japanese elevator-worker death report, Fatal; the original Japanese title and description are preserved.
  - News18 Gujarati (`ZUAdcMfU77E`), Ahmedabad/Narol lift report, Fatal.
  - SHAKHA9 NEWS (`l19wskeihHg`), Nalasopara lift report, Injuries.
  - India Express Live (`NIWtHyahksI`), Sultanpur school lift report, Injuries; the original Hindi title is preserved.
  - Zee 24 Kalak (`b0S2-nRkxHo`), Surat lift-collapse report, Injuries.
- The actual dashboard showed the original YouTube links, thumbnails/video previews, and automated-classification evidence. It did not show the `Whenabouts`, `The Failure Record`, or `DeepWake` history/explainer uploads after reprocessing. No live trapped/rescue video passed the final evidence gate in this run; the latest rescue query's 24 candidates were rejected.
- Cross-source consolidation was visible in the cache/API: the Canacona incident retained 3 reporting links and the Nalasopara incident retained 5, while each incident appeared as one feed card. The Canacona video description names Sharan Basav; the identity/original-publisher discrepancy noted in the prior checkpoint has not been independently resolved.
- Previously displayed UK HSE false positives were rejected and retained in cache: a forklift warehouse collision, a steel-beam/molten-zinc burn incident, and a manufacturing injury unrelated to approved equipment. Their rejection reasons are preserved; they are absent from the live feed.
- The earlier dashboard HTTP 500 was not reproduced after restarting the project virtualenv API. The final direct Previous API request and browser dashboard both loaded successfully. Historical browser errors during service restarts were not captured with a definitive root cause.

### Validation and next action

- `python manage.py test`: **108 tests passed**; Django system checks reported no issues.
- Frontend production build via the installed Vite executable: **395 modules transformed; build succeeded**.
- Next action: allow the active scheduler to continue the persisted YouTube query and page-token rotation, then review the next `/api/news/status/` diagnostics and Previous dashboard. Do not report the entire 325-query plan or all pagination as complete until that work actually finishes.

Files changed for this discovery and verification work: `backend/news/services/discovery.py`, `backend/news/services/fetcher.py`, `backend/news/services/relevance.py`, `backend/news/services/incident_classifier.py`, `backend/news/services/deduplicator.py`, `backend/news/services/source_registry.py`, `backend/news/tests/test_discovery.py`, `backend/news/tests/test_relevance.py`, `backend/news/tests/test_api.py`, `backend/news/tests/test_cache_store.py`, and `PROJECT_AUDIT_REPORT.md`.

## Facebook news adapter and access verification - 2 November 2026, 13:21 IST

This continuation is additive and does not supersede or modify the YouTube query plan, quota handling, relevance rules, date filters, or cache contents. The requested `project audit report` directory does not exist in this workspace; the existing root `PROJECT_AUDIT_REPORT.md` is the project audit. The latest YouTube continuation checkpoints 013, 012, and 011 were reviewed before implementation.

### Existing integration and changes

- The Django backend already had Facebook source registry entries and Meta environment settings, but Facebook collection was embedded in `fetcher.py`; requests sent a placeholder authorization value, the managed-Page endpoint read only one connection, and the public-Page adapter paginated posts but not videos.
- Added `backend/news/services/facebook.py` as the Facebook-specific Graph API adapter. It uses a bearer authorization header (never an access-token query parameter), a two-month publication lower bound, post and video Page edges, cursor pagination with a 20-page-per-edge safety bound, retry/backoff for network errors, Graph rate limits and transient 5xx responses, and sanitized token-expiry/permission diagnostics. If the safety bound is reached, diagnostics report incomplete pagination rather than claiming completion.
- Connected the adapter to the existing Django fetcher/source registry and preserved the existing article relevance, incident classification, date organization, cache persistence, and duplicate-consolidation path. Facebook videos retain API-provided titles/descriptions, timestamps, thumbnails, and original permalinks where returned; no video URL or publisher name is fabricated when absent.
- Added `backend/news/management/commands/check_facebook_access.py`. With a configured token it checks `/me`, `/me/permissions`, paginated `/me/accounts`, and each accessible Page's posts/videos, returning HTTP statuses, permission results, counts, pagination state, and up to three actual permalinks. Page access tokens returned by Meta are used only in memory and are never printed.
- Backend configuration follows the existing `META_*` convention: `META_GRAPH_API_VERSION`, `META_ACCESS_TOKEN`, `META_FACEBOOK_PAGE_ID`, `META_FACEBOOK_PUBLIC_CONTENT_ACCESS`, and `META_FACEBOOK_PUBLIC_PAGE_IDS`. The local `.env` has `v26.0` and blank token/Page-ID/public-Page-ID placeholders; public-content access is false. `.env.example` contains placeholders only. `.gitignore` already includes `.env` and `backend/.env`; this workspace has no `.git` directory, so `git check-ignore` could not be run.
- No Instagram implementation, frontend design, date section, API route, or YouTube search/relevance behavior was changed. No cache clear or manual news refresh was initiated. The existing Django test command imports `fetcher`, whose module initialization restores, reprocesses, prunes, and persists the configured cache; therefore the test run did rewrite the persisted cache. The total count remains 75 (65 YouTube, 0 Facebook), but no before/after record-level snapshot was captured, so individual-record identity/content preservation cannot be independently confirmed.

### Live Meta access and public Page limits

- The safe access-check command was executed. Its actual result was `configured: false`, `missing_environment_variables: ["META_ACCESS_TOKEN"]`, and `api_requests_made: 0`. The process environment and local `.env` have no Facebook token; the Page ID is also blank.
- Therefore **no live Graph API endpoint was called**: `/me?fields=id,name`, `/me/permissions`, `/me/accounts?fields=id,name,access_token`, Page `/posts`, and Page `/videos` all remain unverified. No actual HTTP response, account identity, managed Page ID, granted permission, post/video, pagination cursor, or Facebook permalink is available to report. The permissions listed in the operator's request are not independently confirmed by `/me/permissions`.
- Live Facebook collection totals are zero fetched, zero accepted, and zero rejected because there was no authorized request. This is a credentials blocker, not evidence that Facebook has no relevant news. No Facebook duplicate merge occurred.
- Meta's official [Page Public Content Access documentation](https://developers.facebook.com/docs/features-reference/page-public-content-access/) states that the feature enables Page Search and reading public Page content, requires business verification and App Review, and during testing only exposes Pages whose admins also have an app role. The [Page Feed reference](https://developers.facebook.com/docs/graph-api/reference/page/posts/) recommends a system-user token to reduce public-content rate limiting and notes that video posts may require the requester to be a Page admin. The adapter records per-connection permission errors and preserves successfully fetched posts if video access is denied. A managed-Page token does not grant universal third-party Page access. The implemented public adapter consequently requires approval plus explicit Page IDs and does not scrape or search private profiles/groups. Global public-Page coverage is not claimed.

### Regression and live project verification

- Mocked adapter tests verify bearer-header use, rate-limit retry, token-error redaction, post/video parsing, original permalink preservation, and continuation through a post cursor into the video edge. These are unit tests, **not live Meta evidence**.
- The complete backend suite passed: **114 tests**, with clean Django system checks. `python manage.py check_facebook_access` safely made zero network requests because the token was absent.
- `node .\node_modules\vite\bin\vite.js build` succeeded: **395 modules transformed**. `npm run build` exited with code 1 after printing only the script header; the direct installed Vite build is the verified production build.
- Existing live API date sections returned HTTP 200: Today **1** story, Previous Day **0**, Previous 2 Months **12** (including **6 YouTube** cards). The browser dashboard was observed in Today, Previous Day, and Previous 2 Months; it showed the same 1/0/12 counts. The active scheduler heartbeat remained valid.
- The persisted cache currently contains **75** records, including **65 YouTube** records and **0 Facebook** records. No Facebook API fetch or Facebook record write occurred. The Django test run did restore/reprocess/persist the existing cache as noted above; its count matches the pre-task count, but there is no record-level before/after comparison. The running backend process was not restarted because its startup path also reprocesses and persists cache records and its active scheduler could trigger existing source refreshes; it is still running the pre-change process code. Facebook source rows currently report `credentials_required`. The new adapter will be loaded after a controlled backend/scheduler restart once access is configured.

### Exact changed files and next action

Changed files: `backend/.env` (blank Meta placeholders only), `backend/.env.example`, `backend/news/services/facebook.py`, `backend/news/services/fetcher.py`, `backend/news/services/source_registry.py`, `backend/news/management/commands/check_facebook_access.py`, `backend/news/tests/test_discovery.py`, `backend/news/tests/test_facebook.py`, `backend/news/tests/test_api.py`, `README.md`, and `PROJECT_AUDIT_REPORT.md`.

Next action: add the user token locally to `backend/.env` as `META_ACCESS_TOKEN=...` (do not send it in chat), then run `.\.venv\Scripts\python.exe manage.py check_facebook_access` from `backend/`. Confirm that `/me` identifies the login account separately from Page IDs, inspect `/me/accounts` and granted permissions, and verify that the intended NLETA Page is listed before setting `META_FACEBOOK_PAGE_ID`. Only set `META_FACEBOOK_PUBLIC_CONTENT_ACCESS=true` after Meta confirms business verification and Page Public Content Access App Review; then provide the authorized third-party Page IDs. After those checks, restart the backend/scheduler and run a real Facebook refresh, record the returned posts/videos, rejections, original URLs and pagination, and recheck all three dashboard date sections plus the preserved YouTube/cache counts. No live Facebook integration success is claimed yet.

## Live application verification - 2 November 2026

### Startup and automated validation

- The project is under `nleta-vt-news/`. The backend was already listening on `127.0.0.1:8000` and the Vite app on `127.0.0.1:5173`; both were responding. A second Vite server was started on `127.0.0.1:5174` and verified through its `/api` proxy to the backend.
- `python manage.py check` passed with no issues. `python manage.py test news.tests` passed all **114 tests**.
- `npm.cmd run build` passed: **395 modules transformed**, production bundle emitted successfully.

### Live API, dashboard, scheduler, and cache

- `/api/news/status/` returned HTTP 200 with **69** catalogued sources and the scheduler running. The scheduler completed a live refresh at `2026-11-02T09:55:31Z`. The persistent cache currently contains **74** article records.
- Three live publisher feeds reported successful HTTP 200 responses and eligible articles: Elevator World - Global News (**2**), Elevator World India (**2**), and LEIA (**3**). The refreshed cache and dashboard contain real publisher and YouTube URLs; no demonstration or placeholder articles were added.
- The three date filters returned HTTP 200: Today **0**, Yesterday **0**, Previous **12**. The browser displayed those same counts; the Previous/Fatal filter returned **4** stories, and Previous included **6** YouTube stories. The zero-count states displayed the existing honest empty state.
- Invalid date, limit, priority, and legacy `incident` query inputs each returned HTTP 400. The manual refresh endpoint returned HTTP 200 but skipped **12** sources still inside their configured polling intervals; the scheduler subsequently performed its normal refresh.
- The persisted cache was not manually edited. The browser showed usable story cards and loaded YouTube thumbnails. Two publisher-hosted images were blocked by the browser with `net::ERR_BLOCKED_BY_ORB`; the existing card handler hides a failed image. No application JavaScript exception was observed.

### External integration limits observed

- **Facebook:** `check_facebook_access` made three real Graph API requests. The account and permissions endpoints returned HTTP 200, and `/me/accounts` returned HTTP 200 but no managed Pages. The intended NLETA Page was not accessible, and Page Public Content Access was not approved. The Facebook adapters therefore cannot fetch posts. The external blocker is Page authorization/access (or a user token for an account that manages the Page) and, for public third-party Pages, Meta business verification and App Review approval. No Facebook success is claimed.
- **YouTube:** the official API returned HTTP 429 because the configured safety limit of **80 `search.list` requests / 8,000 quota units per UTC day** had been reached. Six real YouTube articles remain eligible in the Previous window and the integration resumes after the UTC day changes; no quota-limit workaround was attempted.
- **GDELT:** the latest requests timed out before an HTTP response, at the configured eight-second read timeout. The source reports temporarily unavailable; no code or timeout-policy change was made based on this transient external failure.

No application-code changes were required by these checks. This section records the current runtime evidence and replaces neither the historical findings nor existing integration/cache behavior. The only file changed for this verification was `PROJECT_AUDIT_REPORT.md`.

## Facebook keyword-based Page discovery - 3 November 2026

This update supersedes earlier Facebook credential and access statements above where they conflict with the live results below. No `.env` values were changed; no token was printed. The existing authorized NLETA Page collector remains separate from the new optional keyword-discovery source.

### Implementation

- Added a bounded, rotating Facebook query plan based on the existing equipment taxonomy: lifts/elevators, escalators, travelators, moving walks, and construction hoists; query combinations cover incident outcomes and industry news. The cursor is persisted separately as `facebook-search-cursor.json`.
- Added the separate `Facebook - Keyword Page Discovery` source. When configured, it uses Meta's official `type=page` search to discover independent Pages, excludes the configured NLETA Page from that source, and then requests returned Pages' supported `/posts` and `/videos` connections. It is capped at five independent Pages per refresh and preserves source publication dates, original URLs, existing validation, deduplication, and cache flow.
- Page Search finds Pages, not matching posts across all of Facebook. This is therefore a limited, officially supported discovery path—not global Facebook post search or complete platform coverage. No private profiles, groups, scraping, or bypasses are used.
- Facebook articles now receive exactly one evidence-backed category with the requested priority: FATAL > INJURED > TRAPPED > OTHER; otherwise they remain `industry_news`. Cached Facebook records are normalized the same way. Reel counts are derived from returned original `/reel/` permalinks on the `/videos` edge; no separate Reel-reading edge is claimed.
- Corrected `check_facebook_access`: the local `META_FACEBOOK_PUBLIC_CONTENT_ACCESS` flag is reported as configured, while Meta App Review approval is explicitly `unknown` unless Meta exposes verifiable approval evidence. A local flag and `/me/permissions` are not treated as approval.

### Current live Meta results (token redacted)

- `/me?fields=id,name`: HTTP 200; authenticated identity **Skill India Mission Nleta**, ID `122151632715016281`.
- `/me/permissions`: HTTP 200; granted `pages_read_engagement`, `pages_read_user_content`, `pages_show_list`, `public_profile`; no denied permissions returned.
- `/me/accounts`: HTTP 200; **0 managed Pages**. This does not prove that the prior Business Suite assignment was never made.
- Configured Page `815312134999319`: HTTP 200 and resolves to **National Lift Escalator Testing Agency**; the name matches the intended Page.
- Configured Page `/posts`: HTTP 400, Graph error **190** (OAuthException; diagnostic reports token invalid/expired for this connection).
- Configured Page `/videos`: HTTP 200, 30 records observed across three pages by the diagnostic; pagination was incomplete. A subsequent bounded collector fetch returned **9 videos, including 7 records with original `/reel/` permalinks**. The Page collector accepted **5 real stories** into the existing cache; no demo records were created. The post connection again failed with Graph error 190.
- Two actual Page Search queries were attempted across the live keyword-discovery fetch runs. Both failed with HTTP 400, Graph error **200**, `Permissions error`. The second run's persisted diagnostics identify its query as `elevator death`. No independent Pages, posts, videos, Reels, or eligible stories were returned by the discovery source: **0 / 0 / 0 / 0 / 0**. Query errors and counts are reported rather than converted into a success-shaped empty result.
- `META_FACEBOOK_PUBLIC_CONTENT_ACCESS` is locally configured as true, but Meta approval remains **unverified**. The actionable blocker is Page Search authorization for the app/token: verify business verification and approved Page Public Content Access for the exact Meta app backing this token in Meta for Developers → App Review → Permissions and Features. If approval is already present, Meta must investigate the returned Graph error 200 for Page Search. Do not repeat the Page assignment based on the empty `/me/accounts` response.

### Categories, dates, dashboard, and runtime

- The five real stories returned by the separately labeled authorized NLETA Page collector classify as: FATAL **0**, TRAPPED **1**, INJURED **0**, OTHER **2**, industry news **2**. Their publication-date buckets are TODAY **0**, YESTERDAY **0**, PREVIOUS 2 MONTHS **5**. These are NLETA Page results and are not evidence of multi-publisher discovery.
- The new keyword-discovery source has zero accepted stories in every category and date bucket because its Page Search requests were denied.
- Live dashboard API requests returned HTTP 200: TODAY **0**, YESTERDAY **0**, PREVIOUS **17**. The browser displayed those counts and the existing empty states. Its console showed no application JavaScript exception; it did show an external image ORB block, a YouTube embed reporting an unavailable video, and an unrecognized `web-share` feature warning.
- The active API process still reports **69** sources and has no keyword-discovery source row, while the checked-in source registry has **70** entries and includes the new source. The running Django server uses `--noreload` and was not restarted because the operator explicitly asked not to start another server or duplicate scheduler. Consequently, the new source is implemented and unit-tested but is **not loaded into the already-running API process**; a controlled restart of that existing server (not a second server) is required to expose it to the scheduler/status endpoint. The active API and scheduler were verified responding afterward; the latest scheduler heartbeat was `2026-11-02T19:51:41Z`.
- Cache was not cleared. The fetcher's reported cache size remained **78** after the authorized Page fetch; the five current Facebook Page articles remain identifiable by source. No claim is made that the running server's in-memory cache was reloaded.

### Process review and verification

- Copilot shell 382 (PID **3892**) was the duplicate Vite server on port 5174 (elapsed **34,559 seconds** at inspection); its latest output was `VITE v5.4.21 ready` at `http://127.0.0.1:5174/`. It was stopped after confirming the existing frontend already served port 5173.
- Copilot shell 417 (PID **39448**) ran a guarded old-process check followed by `manage.py runserver 127.0.0.1:8000 --noreload` (elapsed **3,885 seconds** at inspection); its latest output contained HTTP 200 status/news requests at `00:10:02`. It no longer owned port 8000, so that duplicate server shell was stopped. The existing listener on port 8000 remained available.
- The duplicate Anaconda `manage.py run_news_scheduler` process (PID **13128**) was stopped after confirming the virtual-environment scheduler (PID **30156**) was the active client of port 8000. The API subsequently reported the scheduler running; no replacement scheduler was launched. No Copilot-managed background shells remained running at the final check.
- `python manage.py test news.tests.test_facebook news.tests.test_facebook_discovery news.tests.test_discovery news.tests.test_api`: **58 passed**. `python manage.py check`: **no issues**. Tests emitted the existing simulated GDELT/Indian Express timeout log messages but passed.

**Outcome:** the closest legitimate multi-publisher Page-discovery implementation is present in code, but Meta's live Graph permission denial prevented discovery, and the active Django process was intentionally not restarted under the no-new-server instruction. Do not claim Facebook-wide coverage or live keyword-source operation until Meta authorization is confirmed and the existing backend is reloaded.

## Runtime and preservation follow-up - 3 November 2026

This append-only follow-up records checks made against the already-running applications. No application server or scheduler was started or restarted, and no news/cache records, environment values, source configuration, or integrations were changed during these checks.

### Live application and browser

- The live Django API returned HTTP 200 with **0 Today**, **0 Yesterday**, and **17 Previous** stories. The dashboard displayed the 17 Previous stories, including six YouTube video cards; video cards did not render duplicate card thumbnails. The Today view displayed zero eligible stories.
- The running API returned HTTP 400 for `date=all`, with `{"detail":"date must be one of: today, yesterday, previous."}`. The checked-in API code supports `all`, but the active server was launched with `--noreload` and has not loaded that code. A controlled reload of the existing backend is needed; no second server was started.
- No application JavaScript exception was observed. Browser-side limitations included blocked external publisher images and two YouTube embeds reporting unavailable videos.
- The on-disk source registry contains **70** entries; the live API exposes **69**. Its Facebook row is `Facebook - Approved Public Pages` with status `credentials_required`; the new keyword Page-discovery source is not loaded in this process. Live Meta results recorded above still show Page Search permission denial, so no independent-publisher discovery or global Facebook coverage is claimed.

### Scheduler, cache, and source errors

- The project-venv scheduler remained active. Its latest observed refresh was `2026-11-03T05:31:52.424071Z`, with heartbeat `2026-11-03T05:31:51.574556Z`. The scheduler's `last_refresh_error` field recorded a GDELT timeout at its configured eight-second read limit.
- A later duplicate Anaconda scheduler (PID **34448**) was verified by its command line and stopped. The project-venv scheduler process tree (PIDs **11304** and **30156**) was left running; no replacement scheduler was launched.
- The persisted cache contained **78** records at the check. Twenty-five additional accepted records identified in two valid cache snapshots were not merged because the active scheduler writes the cache. No existing records or cache files were manually altered.
- The live YouTube process still reflects the older **80-call UTC** implementation and returned HTTP 429. Checked-in code has the newer serialized, Pacific-Time-reset quota implementation with a 100-call hard ceiling; the runtime must be reloaded before that code is active. No new YouTube search request was made in this follow-up.

### Validation and preserved implementation

- Backend suite: **134 tests passed**. `python manage.py check`: **passed**. Frontend production build: **passed** (395 modules transformed).
- Existing code changes remain in the backend fetcher, source registry, discovery, API views, incident classifier, deduplicator, and their related tests; frontend changes remain in `App.jsx`, `FilterBar.jsx`, and `NewsCard.jsx`. They preserve existing sources and YouTube/Facebook collectors, merge rather than replace fetched history, improve strict incident classification and duplicate matching, add serialized YouTube quota controls, and improve dashboard date/media rendering. No additional application-code change was made during this follow-up; this report update is documentation-only.
- No SMTP test email was sent. Facebook access is not represented as working: the prior live Page post request returned Graph error 190, and Page Search returned Graph error 200. No token was displayed or changed.

**Current operational limitation:** the on-disk fixes and tests pass, but the live Django process is stale. Reload only the existing backend during an approved maintenance window to activate its checked-in API, source registry, and YouTube quota changes; retain the currently active project-venv scheduler and do not claim Meta public-content discovery until the live permission denial is resolved.

## Live news discovery follow-up - 25 November 2026

This append-only update supersedes the older "live Django process is stale" statements above. The existing applications were verified in place; no additional server or scheduler was started. Facebook remained outside this review and was not changed.

### Running application and date filters

- The existing Django API answered on port 8000 (listener PID **15476**), Vite answered on port 5173 (PID **26156**), and one `manage.py run_news_scheduler` process was confirmed (PID **3708**). The scheduler heartbeat reported active. The Django command's parent process is not a second listener; only PID 15476 owns port 8000.
- Live API counts were Today **0**, Yesterday **0**, Previous 2 Months **22**, and All Dates **40**. API responses were HTTP 200; cache-persistence error was empty. The archive's newest article date was **12 November 2026**.
- The dashboard was reloaded in the browser and displayed the same empty Today state with "Scheduler Active." A subsequent page reload captured no failed HTTP responses. The initial reload logged external 403 resources; no API failure was observed.
- The date filter converts timestamped publications to the configured timezone (`Asia/Kolkata`) before comparing dates. Current API results and the cached publication dates are consistent with that code path; there is no evidence that a timezone conversion is causing the empty Today/Yesterday sections. No cache was cleared, seeded, or replaced.

### Live non-Facebook source results

- The runtime exposes **71** registry entries, of which **68** are non-Facebook. Two of those are pre-existing Instagram registry entries; Instagram was not implemented or investigated. The remaining **66** non-Facebook, non-Instagram news sources are in scope. **13** in-scope sources are enabled for collection: five currently report eligible articles, seven made successful requests but found no eligible articles, and GDELT is temporarily unavailable.
- Current in-scope news-source status totals: operational with articles **5**, operational with no eligible articles **7**, temporarily unavailable **7**, access restricted **8**, not yet verified **2**, and unsupported **37**. The previously unverified candidates were individually reviewed and their registry entries retain the resulting evidence and access classifications. The two still marked not yet verified are **NLETA** and **UP Lift Inspection Portal**; public DNS registries did not verify their candidate domains.
- Live successful collector examples: Elevator World Global **11 discovered / 3 eligible**; Elevator World India **45 / 5**; U.S. CPSC **18 / 13**; LEIA **5 / 4**. The national Indian Express feed and its official Ahmedabad RSS feed each returned HTTP 200 and **200 parsed items / 0 relevant** on the latest refresh. The Ahmedabad feed is enabled; its latest items did not contain approved vertical-transportation evidence.
- The latest scheduled GDELT query received **HTTP 429** from the DOC API, returned no results, and remained queued. The configured symmetric request timeout is `(45, 45)` and the fetch is bounded to one query/page per refresh. The new regression test confirms an HTTP 429 does not advance or discard the queued GDELT search. The observed live blocker is upstream rate limiting, not a local read timeout.
- Other current registry evidence includes connection timeouts for Kochi Metro Rail, Safe Work Australia, European Lift Association, Elevatori Magazine, and Subir & Bajar; HTTP 503 for GMR Group; and access denials or disallowed paths for Otis, Schindler India, MTA equipment status, U.S. OSHA, IAEC, ISO TC 178, and ET Infra. These sources were not scraped or bypassed. Their individual endpoint evidence and any available alternatives remain recorded in the source registry.

### YouTube, collection pipeline, and diagnosis

- A real YouTube Data API `search.list` call returned HTTP **200** and **50** parsed videos for the Surat/India lift-elevator priority query. All **50** were rejected by existing relevance validation: channel not verifiable **35**, entertainment/fiction **7**, generic education/fitness **5**, no incident/industry context **2**, non-vertical use of lift **1**. Thus **0** new videos from this response were relevant; the **9** `videos_retained` are existing cached articles, not new accepted results. The classifier was not relaxed because rejected titles were not retained as evidence that these items were genuine reports.
- The persistent Pacific-Time quota currently reports **2/100** calls used (**98 remaining**), **2/90** scheduled calls used, no pagination calls used, and a **960-second** minimum interval. The base plan remains **325** combinations plus **10** priority searches; the live queue is position **95/335**, with an estimated full rotation of **4.06 days**. Old pagination remains deferred rather than blocking fresh searches. This is a staged rotation; a complete live sweep of all 335 searches has not yet occurred.
- Fresh collection is reaching the API, parsers, and publisher feed endpoints. The latest missing-daily-news evidence points to result eligibility and provider availability: the live YouTube response had no items passing relevance, both tested Indian Express feeds had no eligible VT items, and GDELT was rate-limited. No cache persistence error or API date-filter discrepancy was observed. This does not establish that no relevant news exists outside the sources/results checked.
- Facebook was excluded as requested. Its source errors can still appear in the application's aggregate refresh-error field because the pre-existing scheduler continues its configured sources; no Facebook settings, collector, records, or cache were changed here.

### Validation and files

- `python manage.py test news.tests --verbosity 1`: **142 tests passed**; Django reported no system-check issues. This includes the new GDELT HTTP 429 cursor-preservation regression test.
- `npm.cmd run build`: **passed**, with **395 modules transformed**. Pylance syntax checks passed for the changed Python files.
- Discovery implementation files: `backend/news/services/discovery.py`, `backend/news/services/fetcher.py`, `backend/news/services/source_registry.py`; regression coverage: `backend/news/tests/test_discovery.py`; this report was appended. No frontend source, cache, historical article, YouTube quota counter, scheduler configuration, or Facebook code was changed.

**Outcome:** the application, dashboard, API, and scheduler are running; historical news and links remain available. Today and Yesterday are honestly empty in the live API and dashboard. The most concrete current source blockers are YouTube's 0/50 relevant results for the latest priority search and GDELT's HTTP 429; accessible publisher feeds are operating but produced no current qualifying items.

## Live verification and filtering correction - 27 November 2026

### Current live product state

- The existing Django backend is listening on port 8000, the existing Vite frontend is listening on port 5173, and the one existing `run_news_scheduler` process remains active as PID 3708. No duplicate backend, frontend, or scheduler process was started.
- Live API verification returned HTTP 200 for all date filters. Today: **0**; Yesterday: **1**; Previous 2 Months: **21**; All Dates: **42**.
- The live browser cards matched the API counts: Today **0**, Yesterday **1**, Previous 2 Months **21**, All Dates **42**. No browser alert/error state was shown for these filters.
- The cache contains **103 raw records** and the status API reports **42 eligible articles**. All 42 All-Dates URLs are unique.
- The genuine Yesterday result was a publisher-reported lift-related murder report from The Indian Express:\n+  - Title: **Bengaluru lift operator beaten to death by friends over motorcycle dispute, 3 held**\n+  - Original URL: https://indianexpress.com/article/cities/bangalore/bengaluru-lift-operator-murder-motorcycle-dispute-10979722/\n+  - Publisher date: **26 November 2026 10:57:57 UTC** / 26 November 2026 16:27:57 Asia/Kolkata.\n+  - Category: **Fatal**.\n+\n+### Filtering correction
\n+- Two cached YouTube titles were incorrectly acceptable as trapped-rescue news even though they are trolling/entertainment shorts: “Police stuck in elevator trolled.” and “Firefighters Troll Trapped Police Officers in Elevator!#Shorts #News #Entertainment #Trending #Viral”.\n+- Added a narrow title-level entertainment/trolling exclusion in `backend/news/services/relevance.py` and a cache restoration regression test to preserve the cached records while marking them rejected rather than deleting them.\n+- After restarting Django, both trolling records remain in the raw cache but have `relevance_status=rejected` and are excluded from every news date filter. The All-Dates fatal category count increased only for genuinely classified records.\n+- This correction did not change YouTube search keywords, pagination, quota state, Facebook integration, the cache's raw records, or the existing scheduler.\n+\n+### Live source and refresh evidence\n+\n+- The latest live refresh parsed **755** entries, found **24** relevant/date-valid candidates, removed **3** duplicates, and added **1** genuinely new cache record in the report's recorded refresh pipeline. The cache persisted without persistence errors.\n+- A real YouTube refresh retrieved **50** videos, accepted **0 new videos**, and retained **9** existing eligible YouTube records. The latest quota state showed **1/100** used on 26 November 2026 Pacific quota day and a 960-second interval.\n+- GDELT remains backoff/rate-limited and queued; it is not being hammered.\n+- LEIA remained unavailable because of malformed RSS XML.\n+- CPSC was interrupted by a live read timeout during the 27 November refresh.\n+- Facebook remains outside scope and returned the existing expired/invalid token Graph error 190 in scheduler aggregate errors.\n+- Today remains **0** in both API and browser because no eligible article passed the Asia/Kolkata Today filter in the verified live cache.\n+\n+### Validation\n+\n+- `python manage.py check`: passed.\n+- Targeted relevance/cache tests: **40 tests passed**.\n+- Full backend suite: **151 tests passed**.\n+- `npm.cmd run build`: passed, 395 modules transformed.\n+- Browser/API checks: Today 0, Yesterday 1, Previous 21, All Dates 42; browser card counts matched all four filters.\n*** End Patch

## Elevator World Global collection correction and verification - 27 November 2026

### Changes made

- Added a source-specific collector in `backend/news/services/elevatorworld_global.py`. It follows only publisher-provided archive pagination on the Elevator World news path, honors the existing robots policy, applies a one-second request delay, uses bounded retries, and records each archive/article request outcome.
- Article pages now contribute the publisher headline fallback, publication timestamp, article text for relevance/classification, and Open Graph/Twitter/JSON-LD/body media metadata. When the article page supplies a timestamp, it replaces the less precise listing date so date validation uses the publisher timestamp and Asia/Kolkata calendar day.
- New acceptance for this source is restricted to in-window accident/incident reporting and uses both headline and article body. Routine elevator replacement/modernization stories are rejected as non-accident reports. The publisher report is not labelled authority-confirmed unless the text explicitly says an authority confirmed it; preliminary language is surfaced separately.
- A partial archive traversal is now reported as `partially_operational_*`, rather than treating a first-page HTTP 200 as proof that pagination completed. The API exposes optional source verification status and multiple extracted image URLs.
- Historical entries are retained by the existing cache merge. The isolated pipeline run suppressed cache/status persistence and the automatic email hook; no production cache was cleared, replaced, or written by this verification. No Facebook, YouTube, scheduler, or frontend code was changed.

### Live Elevator World request evidence

The collector was run against the public publisher from an isolated Django process on 27 November 2026. A second source-only refresh exercised the actual collection-to-API pipeline while suppressing persistence and email side effects.

| Request | Observed result |
|---|---|
| `https://elevatorworld.com/news/` | HTTP 200 at 13:50:05 UTC; `text/html; charset=UTF-8`; 238,062 response bytes; 11 article links parsed. |
| Publisher-provided `/news/page/2/` | HTTP 403 at 13:50:08 UTC; `text/html; charset=UTF-8`; 5,881 response bytes. No bypass or retry of this access denial was attempted. Pagination therefore remained incomplete; only the first archive page was available. |
| In-window article pages | 10 article pages requested and parsed, each HTTP 200. One older listing entry was outside the two-month window and was not fetched. |
| Robots handling | The existing policy allowed the first archive page and the ten in-window article pages. The blocked archive page was an HTTP denial, not a robots-policy rejection. |

The source-only pipeline run at approximately 13:55 UTC reported:

| Stage | Actual result |
|---|---:|
| Archive links discovered / records parsed | 11 / 11 |
| Article pages fetched / parsed | 10 / 10 |
| Date-valid in the inclusive two-calendar-month window | 10 |
| Rejected outside the date window | 1 |
| Accident-relevant candidates | 1 |
| Accepted by this source refresh | 1 |
| Duplicates removed in this run | 0 |
| Newly added to the isolated cache | 0 |
| Cache eligible records before / after isolated run | 44 / 44 |

The accepted genuine report was **“Snapped Freight Lift Cable Results in Death for 49-Year-Old Worker in Bangkok”**, published 13 October 2026 at `https://elevatorworld.com/news/snapped-freight-lift-cable-results-in-death-for-49-year-old-worker-in-bangkok/`. The article page was HTTP 200 and its body confirmed the freight-lift cable failure and death. It was classified **Fatal** with `publisher_reported_unverified`; the article did not establish authority confirmation. This story was already in the cache/API, so the refresh saved **no new article**.

The other nine date-valid candidates were rejected for these observed reasons: six lacked accident/incident context, two lacked approved equipment evidence, and one described a routine elevator replacement rather than an accident. The eleventh candidate, “In Memoriam: Colin Craney,” was outside the date window. The cached Elevator World replacement and modernization stories remained present; this source-specific run did not delete or reclassify historical cache records.

### API, dashboard, media, and process verification

- The isolated source-only refresh returned **1 attempted, 1 succeeded, 0 failed** and the updated code reported `partially_operational_with_articles`, with `archive_http_403` recorded in pagination evidence.
- The updated API route, exercised in that isolated process against its in-memory copy, returned HTTP 200 for all date filters: Today **0**, Yesterday **1**, Previous 2 Months **23**, All Dates **44**. Elevator World contributed **0**, **0**, **2**, and **3** records respectively; the accepted October fatal report was among the existing cached stories.
- The existing live backend returned the same four counts at 13:59:58 UTC. Its process was started with `--noreload`, so its source status still reflected the older loaded code (`operational_with_articles`, last success 13:56:50 UTC, 11 discovered, 2 eligible). No backend or scheduler restart was performed. Do not interpret that older process status as evidence that archive pagination completed.
- The live browser displayed Today **0**, Yesterday **1**, Previous 2 Months **23**, and All Dates **44**; its Today/All-news view was restored after checking the filters. The dashboard's Yesterday article was the existing Indian Express fatal lift-operator report, not a newly collected Elevator World report.
- The ten fetched article pages exposed media URLs, including five image URLs on the accepted Bangkok article; no video URL was found for it. Browser inspection recorded an `ERR_BLOCKED_BY_ORB` failure for the Bangkok article's Elevator World JPEG, so extraction was verified but successful browser rendering of that image was not. Filter navigation also aborted external YouTube embeds; no player change was made. API requests succeeded.
- The existing scheduler remained active (PID 3708). It independently completed its normal refresh around 13:56 UTC; the live cache's eligible count remained 44. No scheduler process was started or stopped.

### Validation

- `python manage.py test news.tests.test_elevatorworld_global news.tests.test_article_validator --verbosity 1`: **20 tests passed**.
- `python manage.py check`: passed with no system-check issues.
- Pylance syntax checks passed for the changed Python files.
- The focused tests cover the local-date two-month boundary/timezone conversion, missing/naive/future dates, accident categories and uncertainty, rejection of routine replacements, archive/article parsing and media, pagination HTTP 403 evidence, preservation of a dated article timestamp, and API serialization of verification/media fields.

**Remaining blocker:** Elevator World's public archive page 2 returned HTTP 403. The first page and its article pages work, but the live collector cannot claim a complete two-month archive sweep until the publisher makes additional archive pages publicly accessible. The accepted live accident report was already cached, so Today remains empty and no new article was added in this run.

## Live Continuation — Cache Preservation Follow-up

**Evidence captured:** 27 November 2026, 15:54–15:56 UTC.

### Current runtime and API

- The existing backend, frontend, and scheduler were already running (PIDs 7476, 26156, and 3708); ports 8000 and 5173 were listening. No service was started, stopped, or restarted in this continuation.
- Read-only GET requests to `/api/news/?date=today`, `yesterday`, `previous`, and `all` returned HTTP 200 with **0, 1, 26, and 47** records respectively. Elevator World contributed **0, 0, 5, and 6** records respectively.
- `/api/news/status/` returned HTTP 200. Elevator World status was `operational_with_articles`; latest attempt was `2026-11-27T15:54:31.057548+00:00` and latest success was `2026-11-27T15:55:08.741326+00:00`.
- The cache contained **110 raw records**. The three newly collected records remained present and accepted: “Hong Kong Hospital Faces Lift Scandal,” “Firefighters Rescue Five From Elevator at 3 WTC in Manhattan,” and “Hippodrome Elevator — Florida’s Oldest — Down for Repairs.” Their cache entries retained source-specific `elevatorworld_publisher_report` incident classification and publisher-incident evidence. The Bangkok fatal report and existing Elevator World industry records also remained in API results.
- The dashboard had previously been browser-verified at 15:46 UTC with Today **0**, Yesterday **1**, Previous 2 Months **26**, and All Dates **47**. The API counts remained the same in this later read, but the browser was not reopened in this continuation; the later API check alone is not represented as a new browser verification.

### Cache-reprocessing change status and validation

- A narrow source-specific cache-preservation branch and regression test were briefly applied to retain already accepted Elevator World incident records when generic startup relevance processing rejects their cached summaries. The regression case reproduced the Hippodrome summary’s “1911” false rejection. That temporary version passed **8** `test_elevatorworld_global` tests and both changed files passed Pylance syntax checks.
- Those code and test edits were subsequently undone. They are **not present in the current project**, and no backend restart was performed to exercise them. The current retained code was then revalidated: `python manage.py test news.tests.test_elevatorworld_global --verbosity 1` passed **5 tests**, and `python manage.py check` passed with no issues.
- No cache refresh, cache reset, quota reset, pagination reset, email send, or source configuration change was made during this continuation. The running scheduler was left untouched.

### Remaining verification limits

- Since the source-specific startup-preservation change is not retained, persistence through a future backend startup has not been verified and the generic reprocessing behavior remains unresolved for the Hippodrome summary.
- The prior integrated-browser check recorded `ERR_BLOCKED_BY_ORB` for an Elevator World JPEG. Direct image URL availability does not establish successful dashboard rendering; no new media-rendering verification was performed.

## Latest live verification and filter correction

**Evidence captured:** 27 November 2026, 17:15–17:30 UTC. This section supersedes earlier continuation figures of 47 accepted stories and 0/1/26/47 date-filter counts.

### Confirmed fixes and validation

- `backend/news/services/elevatorworld_global.py` now uses Elevator World's robots-allowed public WordPress posts API with bounded, sequential date-window pagination, retains the existing archive route, records route diagnostics, and prioritizes likely relevant articles within the existing 40-page extraction cap. The API returned HTTP 200 on both pages and exposed 173 posts; combined discovery was 184 links / 174 unique parsed records, with 173 date-valid. The archive's second page remained HTTP 403, and 133 candidate article pages were not fetched because of the cap.
- Elevator World incident classification recognizes publisher-reported equipment outages despite historical-context false positives and excludes unrelated status, policy, and statistics items. Cache reprocessing preserves previously accepted publisher-classified incident entries. The cached Hippodrome outage was retained and accepted; this refresh added no new Elevator World URLs.
- `backend/news/services/fetcher.py` strips a leading UTF-8 BOM and whitespace before parsing RSS XML. The live LEIA feed returned HTTP 200 (20,393 bytes), parsed five entries, and a source-only refresh accepted four, including one newly added genuine article: [BSI publishes BS 8486-10:2026](https://www.leia.co.uk/bsi-publishes-bs-8486-102026/) (published 15 October 2026).
- A live browser reproduction showed the Yesterday filter reporting 2 stories while 48 cards remained in the DOM. `frontend/src/App.jsx` no longer keeps removed cards in an `AnimatePresence` exit list. After the change, rendered card counts matched API results for all four date ranges.
- Backend verification: `python manage.py test news.tests.test_elevatorworld_global news.tests.test_article_validator --verbosity 1` — **23 tests passed**, with Django's system check reporting no issues.
- Frontend verification: `npm run build` — **passed** with 395 modules transformed. The Windows shell environment required `$env:ComSpec = "$env:WINDIR\System32\cmd.exe"` for npm script execution; no project configuration was changed.

### Current application, API, cache, and dashboard

- The existing backend and Vite frontend were available at ports 8000 and 5173. The existing scheduler reported `running: true`, a 300-second refresh interval, and a 450-second heartbeat validity window. Latest refresh was `2026-11-27T17:27:27.774508+00:00`; latest heartbeat was `2026-11-27T17:24:26.484850+00:00`. No duplicate service was started.
- Read-only API requests returned HTTP 200. Actual response counts and browser-rendered card counts were:

  | Filter | API count / results | Browser cards |
  |---|---:|---:|
  | Today | 0 / 0 | 0 |
  | Yesterday | 2 / 2 | 2 |
  | Previous 2 Months | 26 / 26 | 26 |
  | All Dates | 48 / 48 | 48 |

- Yesterday's two API records were:
  - “Bengaluru lift operator beaten to death by friends over motorcycle dispute, 3 held” — The Indian Express, `2026-11-26T10:57:57+00:00`, original URL: `https://indianexpress.com/article/cities/bangalore/bengaluru-lift-operator-murder-motorcycle-dispute-10979722/`.
  - “Inverter Drive Repair Ltd joins LEIA” — LEIA, `2026-11-25T18:55:24+00:00`, original URL: `https://www.leia.co.uk/inverter-drive-repair-ltd-joins-leia/`.
- The status API reported **48 eligible cached articles and 111 raw cache records**. The latest whole-cycle diagnostics reported 228 received, 218 parsed, 3 URL-validated, 3 relevant, 173 date-valid, 214 unrelated rejections, 3 accepted into cache, **0 newly added** in that cycle, and 111 cache records after refresh. These are aggregate refresh diagnostics and are not source-specific counts.
- Today is genuinely empty in the current API/cache snapshot. The dashboard now accurately shows zero; it does not manufacture or substitute older stories. These counts do not prove that no eligible story exists elsewhere on the public web.

### Current source evidence and blockers

- **LEIA:** the live RSS request succeeded and the parser extracted five entries; the source-only run accepted four and added the BSI article above. The later Yesterday API result includes the Inverter Drive Repair membership article.
- **Elevator World:** the public WordPress API was successful as described above; article-page extraction remains capped at 40 pages. The cached Bangkok fatality, WTC rescue, Hong Kong hospital lift story, and Hippodrome outage remain in the archive; no historical cache was cleared.
- **The Indian Express:** national and Ahmedabad feeds returned HTTP 200 and parsed 200 entries each, but the latest recorded run found 0 relevant and accepted 0. This is a feed-window result, not evidence that the publisher has no relevant reporting elsewhere.
- **U.S. CPSC Recalls:** HTTP 200; 18 entries received and parsed, 16 relevant, 13 accepted, and 0 newly added in the latest source diagnostic.
- **GDELT:** HTTP 429 at `2026-11-27T17:24:26.485036+00:00`; the collector recorded the requested endpoint `https://api.gdeltproject.org/api/v2/doc/doc`, zero response bytes, and backoff through `2026-11-27T23:16:05.678896+00:00`. The queued search is configured to resume after backoff; no repeated retry was made during this verification.
- **YouTube:** the latest recorded Data API request returned HTTP 200 and one parsed page but discovered 0 new videos. Existing 12 eligible videos were retained. The diagnostic showed 25 requests used from the 100-request daily budget and 75 remaining. The quota counter was not reset. No player code was changed.
- **Media:** browser evidence still includes Elevator World image requests blocked with `ERR_BLOCKED_BY_ORB` / HTTP 403. YouTube iframe requests were aborted during filter changes; this is not treated as proof of a player defect. Successful rendering of those external media remains unverified.

No Facebook or Instagram integration, credentials, quota, cache reset, scheduler process, historical records, or email automation were changed during this verification.

## Public publisher-sitemap discovery expansion

**Live probes:** 27 November 2026, 17:45–17:48 UTC. **Code loaded into the running backend:** 27 November 2026, approximately 17:49 UTC.

- Added metadata-only discovery for three publicly listed publisher News Sitemaps: News18 (`https://www.news18.com/commonfeeds/v1/eng/sitemap/google-news.xml`), India Today (`https://www.indiatoday.in/news-it-sitemap.xml`), and India TV (`https://www.indiatvnews.com/news-sitemap.xml`). Each sitemap route appears in the publisher's robots.txt. The collector stores only headline, publication date, publisher label, and original URL; it does not store full article text from the sitemap.
- Current live probes returned HTTP 200: News18 **766** entries / 827,653 bytes; India Today **603** / 678,593 bytes; India TV **164** / 143,672 bytes. The exact sitemap parser successfully parsed all entries. The current headline relevance pass found **0 relevant items** in these three snapshots. News18's general RSS feed separately returned HTTP 200 and 200 parsed entries with 0 relevant; India Today returned HTTP 200 and 20 parsed entries with 0 relevant; India TV returned HTTP 200 and 10 parsed entries with 0 relevant.
- India Today's sitemap included false keyword matches such as “Ready for lift-off...” and “Veil will soon be lifted...”; the relevance analyzer rejected these as unrelated rather than treating ordinary “lift” wording as a vertical-transportation story.
- Limited article-page context extraction is enabled for at most two incident-like sitemap candidates per source refresh. It checks robots.txt before fetching and only uses extracted text for relevance/classification; original headline and publisher URL remain unchanged. No access control, CAPTCHA, paywall, or robots restriction is bypassed.
- Additional probe outcomes: News18 Gujarat feed guesses returned HTTP 200 but JSON error payloads (43 bytes), not RSS; Deccan Herald's guessed RSS route redirected to an HTML section page; India TV's guessed feed was a valid 10-entry RSS feed but had no relevant item; Times Now RSS returned HTTP 404; NDTV alternate RSS returned HTTP 403; Bing News RSS probes returned HTTP 200 but zero parsed entries. These routes were not activated as sources based on those outcomes.
- Times of India remains unpolled: the existing source note records personal-use-only RSS terms and requires written permission/licensed access for aggregation. Public visibility alone does not establish permission to ingest it. The new publisher sitemap routes provide independent alternatives without bypassing that restriction.
- Implemented in `backend/news/services/fetcher.py` and `backend/news/services/source_registry.py`; parser, source registration, and bounded article-context behavior are covered by `backend/news/tests/test_discovery.py`. Targeted suite `news.tests.test_discovery news.tests.test_relevance news.tests.test_api` passed **99 tests**; `manage.py check` passed.
- After the backend reload, the eligible cache remained **48**. The pre-refresh counts remained Today **0**, Yesterday **2**, Previous 2 Months **26**, and All Dates **48**. New sitemap sources were awaiting their first scheduled collection at the moment of this snapshot; their subsequent scheduled request outcomes must be read from `/api/news/status/` before calling them operational.

## Scheduled sitemap run: first genuine Today article

**Collection completed:** 27 November 2026, 18:13:33 UTC (23:43:33 IST). **API verification:** 18:14 UTC.

- The existing scheduler remained running (PID 3708); the backend listener was live on port 8000. Its scheduled refresh completed with 33 accepted records across attempted sources and **one newly added** article. Cache grew from **48 to 49 eligible records**; no old records were removed.
- **Hindustan Times News Sitemap** returned HTTP 200 from `https://www.hindustantimes.com/sitemap/news.xml`; it discovered and parsed **1,267** entries, found **1 relevant** article, accepted it, and added **1 new URL**. Its original headline is **“Shimla: Lifts, funicular rail to ease access to The Ridge”**, published `2026-11-27T07:53:40+05:30`. Original publisher link: `https://www.hindustantimes.com/cities/chandigarh-news/shimla-lifts-funicular-rail-to-ease-access-to-the-ridge-101795721918384.html`. Relevance is lift equipment plus a funicular/access project; this is legitimate VT industry/project coverage, not an accident classification.
- Direct permitted article-page verification returned HTTP 200, `text/html; charset=utf-8`, 430,803 bytes and 8,040 extracted characters. The article text confirms lifts under construction from Lakkar Bazar bus stand toward Rivoli Market. Headline, publication date, and original URL in the API are preserved.
- Post-refresh read-only API results were HTTP 200: **Today 1**, **Yesterday 2**, **Previous 2 Months 26**, **All Dates 49**. Today returned the Shimla project with `feed_source: Hindustan Times News Sitemap`; the other 48 records were retained. This is the first confirmed genuine Today item from the expanded discovery route in this live run.
- **India Today sitemap:** HTTP 200, 605 entries parsed, 0 relevant accepted; sample candidates were rejected for absent VT equipment evidence. **India TV sitemap:** HTTP 200, 165 parsed, 0 relevant accepted. These sources are reachable but have no eligible records in this run.
- **News18 sitemap:** direct endpoint probe earlier in this session returned HTTP 200 and 765/766 entries, but the scheduled collector later received HTTP 403 (434-byte HTML response) at `2026-11-27T18:09:54.640057+00:00`. It is currently unavailable to the collector; no retries or access bypass were attempted.
- GDELT remains in its recorded 429 backoff. Facebook endpoints returned HTTP 401 due an expired/invalid token during the scheduler's normal full cycle; no Facebook settings or integration code were changed.
- `news.tests.test_discovery news.tests.test_relevance news.tests.test_article_validator` passed **93 tests** and Django checks passed after the sitemap and funicular relevance changes. The frontend build also passed. API counts are verified live; the existing browser automation was not re-run after the new cache entry, so the latest card paint for the newly added item remains **not independently browser-verified** in this continuation.

## Live YouTube and Times of India follow-up

**Full refresh:** `2026-11-27T18:46:49Z` (`2026-11-28T00:16:49+05:30`). **Browser/API verification:** approximately `2026-11-27T18:52Z` (`2026-11-28T00:22 IST`). This section supersedes earlier statements that Times of India had not yet been polled. No YouTube quota/cursor state was reset, and no Facebook settings or integration code were changed.

### Times of India

- The existing Times of India collector completed successfully. Its public sitemap requests all returned HTTP 200 without redirects:
  - `/sitemap/today`: 29,350 bytes.
  - `/sitemap/yesterday`: 684 bytes.
  - `sitemap-yesterday-1.xml`: 1,164,960 bytes; `sitemap-yesterday-2.xml`: 805,420 bytes.
  - `sitemap-index.xml`: 148,895 bytes; selected `2026-November-1.xml` archive shard: 2,654,653 bytes.
- The source diagnostics report **11,743 sitemap entries received, 1,744 parsed, 1 relevant, 1 accepted, and 0 newly added** during this refresh. The accepted item was already in the cache from the earlier successful TOI run. Two bounded public article-page extractions returned HTTP 200: the existing Pune lift-rescue article (339,441 bytes; 1,976 extracted characters) and an unrelated rock-python rescue (813,984 bytes; 1,414 extracted characters). The latter was not accepted as VT news.
- The genuine cached TOI story was verified in the live API and visibly rendered on the dashboard under **Previous 2 Months → Trapped / Rescue**: “Pune engineering student trapped in college lift for 12 hours after repeated power cuts, rescued next morning,” published `2026-11-22T17:34:00+05:30`. Its original article URL is preserved: `https://timesofindia.indiatimes.com/city/pune/pune-engineering-student-trapped-in-college-lift-for-12-hours-after-repeated-power-cuts-rescued-next-morning/articleshow/136073483.cms`. This refresh did not produce a new Today TOI story.

### YouTube

- One naturally paced official YouTube Data API `search.list` request completed at `2026-11-27T18:47:02Z`; it returned HTTP 200, JSON, **194 bytes, and zero video results**. It searched recent fatal-event terms for “moving walkway”/“moving walk” and selected translated terms in the **United Kingdom** region. Because the provider returned no items, this request produced **0 parsed, 0 relevant, 0 rejected, and 0 newly saved** videos; it is not evidence that the relevance/date filters rejected videos.
- At that observation the preserved cursor showed **30/100 requests used** against the configured daily cap (20 scheduled searches and 10 pagination requests), next request no earlier than `2026-11-27T19:02:57Z`, and the 960-second minimum interval. The 10/10 India/local priority searches for the day had been used; the next priority search is Surat lift/elevator. The 325-search base rotation is estimated at **97.5 hours (4.06 days)** at its configured daily budget. The API key was not displayed or changed.
- The API still retains **12 eligible cached YouTube records**; this is historical/cache availability, not evidence that this latest empty search found new videos. No claim is made that YouTube produced a new story in this refresh.

### Current application results and observed failures

- The API and browser dashboard agreed on date-filter counts: **Today 0, Yesterday 1, Previous 2 Months 29, All Dates 50**. The Yesterday result is the previously collected Hindustan Times Shimla lifts/funicular project story (published `2026-11-27T07:53:40+05:30`); the TOI rescue is in Previous 2 Months. The dashboard rendered the TOI story and its original link. This confirms date/timezone placement for those two dated stories, not that every source has been exhaustively checked.
- The scheduler status reported `running: true` and a heartbeat at `2026-11-27T18:48:05Z`. The full refresh attempted 20 sources; 16 succeeded and four failed: GDELT was in HTTP 429 backoff, News18 returned HTTP 403, and the two existing Facebook adapters returned HTTP 401 / Graph error 190. Facebook was not deliberately selected or modified; these calls occurred because the one full refresh ran the configured source set.
- The browser showed two external image requests blocked by `net::ERR_BLOCKED_BY_ORB` for Elevator World images and two HTTP 403 resource errors. No application JavaScript exception was observed in the captured browser events. These media failures did not prevent the TOI news card from rendering.
- The outstanding product gap is real: **Today remains empty**, and the latest YouTube request returned no videos. No fabricated stories were inserted and no code change is claimed to have created a Today item. The next YouTube request must continue to respect the persisted 960-second interval and quota cursor.

## Overnight scheduled collection follow-up

**Latest verification:** `2026-11-28T04:25Z` (approximately 09:55 IST). This addendum supersedes the earlier snapshot counts and YouTube result above. It records naturally scheduled refreshes; no quota, cache, source cursor, or pagination state was reset.

- **Current date filters:** live API GETs returned Today **0**, Yesterday **1**, Previous 2 Months **31**, and All Dates **52**. The browser displayed the same results: 0, 1, 31, and 52 cards respectively. Scheduler status was **Active** in the browser; the status API reported it running with heartbeat `2026-11-28T04:23:07Z` and last completed refresh `2026-11-28T04:25:29Z`.
- **Archive limit distinction:** the API's default All Dates request returns 50 of 52 and sets `truncated: true`. The dashboard client explicitly requests `limit=100`; that live API response returned all **52/52** with `truncated: false`, and the browser rendered all 52. Previous 2 Months returns all **31/31** without truncation.
- **Times of India additions:** the continued sitemap rotation now has three genuine TOI stories available in the archive, including the earlier Pune lift rescue. A newly added policy story, “Maharashtra notifies new lift safety rules; monthly checks, annual audits now mandatory,” was published `2026-11-14T00:32:00+05:30`, saved `2026-11-28T03:54:14Z`, and visibly rendered under Previous 2 Months. The source returned HTTP 200 for its article page (347,537 bytes; 4,617 extracted characters); the original URL is preserved: `https://timesofindia.indiatimes.com/city/pune/maharashtra-notifies-new-lift-safety-rules-monthly-checks-annual-audits-now-mandatory/articleshow/135815067.cms`. Another cached TOI article, “Caught between work and worry: Pune parents divided over under-12 lift rule,” was published `2026-11-19T00:29:00+05:30` and is also in Previous 2 Months. Neither is a Today story.
- **Latest YouTube query:** the official API returned HTTP 200 at `2026-11-28T04:16:05Z`, JSON, 6,576 bytes. It returned four videos for the UK lift/elevator trapped/rescue search. All four were rejected by relevance checks, with no date-invalid results and no newly saved videos:
  - “Firefighters Lift Residents From Burning Glasgow Block Near Ibrox” — `no_incident_or_industry_context`.
  - “The Vault of Horror | 1973 | Classic Horror Film | Thriller” — `entertainment_or_fiction`.
  - “Prince Louis Comes to the Rescue as Bored King Charles Reaches His Limit at Coronation Rehearsal” — `no_approved_equipment_evidence`.
  - “Stuck in an Elevator and EVERYONE Gets Weird 😭💀 #shorts” — `youtube_reporting_channel_not_verifiable`.
  - Actual source stages for this request: **4 discovered → 4 parsed → 0 relevant → 4 rejected → 0 newly saved**. The API/cache still retains **12** prior eligible YouTube videos (9 returned by Previous 2 Months and 12 by All Dates). The status field `accepted_into_cache: 12` denotes retained source-cache records here, not acceptance of these four new candidates; `videos_relevant: 0`, `videos_retained: 12`, and `newly_added_to_cache: 0` distinguish the result.
- **Quota and rotation:** the preserved cursor now shows **33/100** requests used (23 scheduled, 10 pagination); next request no earlier than `2026-11-28T04:32:06Z` at the configured 960-second interval. All 10/10 local-priority searches for the current quota day have been used; the next priority search is Surat lift/elevator after the `08:00Z` quota reset. The 325-search base rotation remains estimated at 97.5 hours. No token was displayed.
- **Current diagnosis:** YouTube authorization/token is working (the live API returned HTTP 200). The recorded title/rejection samples do not establish that any of the four candidates is relevant; candidate descriptions and channel names were not retained in the diagnostic sample, so the first ambiguous title cannot be independently adjudicated after this request. The latest request did **not** find a new relevant video; Today remains empty. No broad relevance-rule relaxation was made. The next India-priority query is pending the existing quota-day reset and must use the current cursor and pacing.
- Django `manage.py check` passed with no issues during this follow-up. The previously run focused discovery/relevance tests passed **84 tests** after the TOI implementation. No functional code change was made during this follow-up; this report update records the verified live results and the remaining lack of eligible Today/YouTube news honestly.

## Live discovery expansion and product verification - 28 November 2026

This addendum records a separate set of live refreshes and fixes. All times below are UTC. The existing backend (`127.0.0.1:8000`), Vite frontend (`127.0.0.1:5173`), and scheduler were used; no duplicate service was started. Cache, historical articles, YouTube quota counters, and search cursors were not reset. No article was seeded and no YouTube player or Facebook configuration was changed.

### Changes made

- Added robots-listed publisher news-sitemap discovery for Gujarat Samachar, The New Indian Express, News9 Live, ABP Live, and Amar Ujala. Enabled Business Standard's sitemap as metadata-only discovery. Added bounded article-context extraction for selected news-sitemap candidates, with robots checks and a two-page per-source cap.
- Corrected relevance evidence so publisher labels alone cannot make unrelated headlines relevant; added Gujarati equipment/context vocabulary. Added explicit `date_valid_candidates` and `relevant_and_date_valid` diagnostics because the older `date_valid` field is not measured at the same pipeline stage by every collector.
- Added an optional configured-source allowlist to the local refresh endpoint. One manual allowlist unintentionally included the Facebook keyword-page source; its Graph request returned HTTP 401/error 190. No Facebook code, token, or configuration was changed, and no Facebook data was fetched by that failed request. Future targeted runs must exclude social sources explicitly.
- Fixed the dashboard operational-endpoint metric: the prior calculation omitted the partially operational Elevator World Global endpoint. The label now says "Operational Endpoints" and includes partial operation. Fixed the source-diagnostics React list key for extraction samples whose URL is missing; a live status record had one such sample and the browser had emitted the corresponding React key warning.

At the status API snapshot `2026-11-28T06:21:54Z`, the 80 catalogued entries were: 26 enabled endpoints (24 non-social), 21 operational/partially operational, 9 temporarily unavailable, 35 unsupported, 4 not yet verified, 3 credentials-required, and 8 access-restricted. These are registry/status entries, not 80 endpoints polled in one refresh.

### Run-scoped collection results

These are distinct refresh snapshots and must not be added together.

| Refresh (UTC) | Discovered | Parsed | Relevant | Date-valid diagnostics | Accepted | Newly saved | Evidence |
|---|---:|---:|---:|---:|---:|---:|---|
| Targeted refresh beginning 05:54:29 | 16,329 | 6,320 | 25 | 6,318 candidates with valid source dates; 25 relevant-and-date-valid | 22 | 0 | Existing cache stayed at 115 records |
| Scheduled refresh 06:16:18-06:18:20 | 3,078 | 3,068 | 4 | 174 | 16 | 0 | Cache stayed at 115 records |
| Scheduled refresh 06:23:21-06:25:28 | 228 | 218 | 3 | 173 | 3 | 0 | Cache stayed at 115 records |

The latest 06:23 refresh comprised Elevator World Global (HTTP 200: 184 discovered, 174 parsed, 3 relevant, 173 date-valid, 3 accepted, 0 new), Elevator World India (HTTP 200: 44 discovered/parsed, 0 relevant), and GDELT (HTTP 429 in backoff; 0 received/parsed). The aggregate therefore is 228 discovered, 218 parsed, 3 relevant, 3 accepted, and 0 newly saved. `date_valid` is not a relevance intersection; it must not be interpreted as 173 relevant articles.

The accepted-versus-new counters have distinct meanings in `fetcher.py`: an accepted URL can already exist in `existing_article_keys`, so it counts as accepted but not newly saved. `duplicates_removed` counts duplicate candidates within the current refresh, not matches against the pre-existing cache. Thus 22 accepted/0 newly saved in the targeted run, and 3 accepted/0 newly saved in the latest scheduled run, means those accepted URLs were already present; it is not evidence that the cache discarded them. The merge retains old records, and the cache stayed at 115.

In the 05:54 targeted refresh, the source-level relevant/accepted records were: CPSC 16 relevant/13 accepted; LEIA 4/4; Elevator World Global 3/3; Times of India 1/1; and Hindustan Times News Sitemap 1/1. All had 0 newly saved. Times of India returned HTTP 200 from its sitemap rotation (12,582 URLs discovered across the route set, 2,583 parsed, 1 relevant/accepted, 0 new). Hindustan Times News Sitemap returned HTTP 200 and parsed 1,205 entries, with 1 relevant/accepted and 0 new. The latter is the already cached Shimla lifts/funicular story.

### Added publisher routes and failure evidence

| Source / method | Live result | Eligible candidates |
|---|---|---:|
| Gujarat Samachar `https://www.gujaratsamachar.com/news-sitemap.xml` | HTTP 200, 231,875 bytes; 389 parsed | 0 |
| The New Indian Express `https://www.newindianexpress.com/news_sitemap.xml` | HTTP 200, 550,804 bytes; 668 parsed | 0 |
| News9 Live `https://www.news9live.com/news-sitemap.xml` | HTTP 200, 30,273 bytes; 26 parsed | 0 |
| ABP Live `https://www.abplive.com/google-news-sitemap.xml` | HTTP 200, 349,805 bytes; 500 parsed | 0 |
| Amar Ujala `https://www.amarujala.com/sitemap-news-v1.xml` | HTTP 200, 688,223 bytes; 700 parsed | 0 |
| Business Standard news sitemap | HTTP 403, 419 bytes | Not parsed |
| News18 news sitemap | HTTP 403, 434 bytes | Not parsed |
| Dainik Bhaskar `robots.txt` | HTTP 403, 118-byte HTML response; no sitemap was probed after this denial | Not verified beyond robots.txt |

ABP's robots-listed generic sitemap index and daily sitemap were also accessible. The daily shard contained 107 URL entries but no title-bearing records for this parser; the robots-listed Google News sitemap above supplied 500 parseable metadata entries. Existing feed snapshots also produced: Indian Express RSS HTTP 200 with no relevant entries; Hindustan Times RSS 100 parsed/0 relevant; NDTV 20/0; India Today sitemap 394/0; and India TV sitemap 164/0. These are counts from their observed snapshots, not claims that the publishers have no relevant stories elsewhere.

GDELT's current failure is an upstream HTTP 429, not the old eight-second timeout. At the 06:23:21 attempt the collector remained in persisted backoff until `2026-11-28T09:54:01.382405Z`; no retry was sent during the backoff. News18 and Business Standard remain HTTP 403. No restricted route was bypassed.

### YouTube, cache, API, and browser

- The naturally scheduled YouTube request at `2026-11-28T06:16:26Z` returned HTTP 200, `application/json`, 194 bytes in 843 ms. It searched one UK `moving_walk` / `trapped_rescue` combination and returned **0 videos**, so 0 were parsed, relevant, or newly saved. The cache retained 12 prior eligible YouTube items. The request was not rejected by relevance/date code; the provider response contained no results.
- The persisted quota at that point was 36/100 total requests (26 scheduled/90 and 10 pagination), with the 960-second interval preserved. The 10/10 daily priority searches were used; next priority is Surat lift/elevator. The base queue remains 325 searches with a 97.5-hour estimated rotation. Next request availability was `2026-11-28T06:32:21.841414Z`. No key or token was displayed.
- Read-only API GETs after the 06:25 scheduler completion returned HTTP 200: Today **0**, Yesterday **1**, Previous 2 Months **31**, and All Dates **52** (`limit=100`, not truncated). The single Yesterday item is "Shimla: Lifts, funicular rail to ease access to The Ridge", published `2026-11-27T07:53:40+05:30`, with the original Hindustan Times URL preserved. The browser displayed the same date-filter results, and All Dates rendered 52 cards.
- The cache still contains **115** records; the eligible All Dates API archive contains **52**, of which **47 are non-Facebook**. The API archive includes 5 preserved records labelled "Facebook - Authorized Page" (3 in Previous 2 Months, 5 in All Dates); these were not changed. The non-Facebook Previous 2 Months count is **28**. The status dashboard's publisher-domain table omits the Facebook domain and sums to 47, while the API eligible total is 52; the five-record difference is exactly the preserved Facebook archive entries.
- Browser verification showed the operational-endpoint metric corrected from 20 to **21** (80 catalogued sources; 26 enabled endpoints in the status API, including two social endpoints). The source-status API has 80 entries. A post-fix browser reload showed no new React key warning. External Elevator World images still fail with `net::ERR_BLOCKED_BY_ORB` / HTTP 403; YouTube iframe requests aborted during filter/reload navigation, which is not evidence of a player defect. The player was not changed.
- Backend focused tests: **113 passed**; Django's test-run system check reported no issues. Frontend `npm.cmd run build`: passed (395 modules transformed) after the UI changes. Vite returned HTTP 200; at this snapshot the scheduler was running, with latest completed refresh at `2026-11-28T06:25:28.692256Z` (superseded by the 06:39 cycle below).

### Product result and remaining limitation

The live product is running, the filters and original article link work, and the archive was preserved. The concrete gap remains: **Today has 0 genuine eligible stories; Yesterday has 1; Previous 2 Months has 28 non-Facebook records; All Dates has 47 non-Facebook records**. The latest sources produced no new unique record. These real results do not meet a target of 1,000 articles; the observed 25 relevant candidates in the targeted refresh and 3 in the 06:23 scheduler refresh do not support claiming that target. No filter was broadened merely to inflate counts.

## Newest scheduled cycle - 28 November 2026, 06:37-06:39 UTC

This final status supersedes the 06:25 completion time above. The existing scheduler ran from `2026-11-28T06:37:31.423045Z` to `2026-11-28T06:39:35.378323Z`. Its latest aggregate was **3,088 discovered, 3,078 parsed, 4 relevant, 174 date-valid, 16 accepted, 0 newly saved**, with 115 cache records retained. This is not a linear funnel: the 16 accepted count includes 12 previously retained YouTube records, while the newest YouTube search itself returned 0 items. The four newly relevant candidates were 3 Elevator World Global and 1 already cached Hindustan Times item.

Source outcomes in this cycle: Elevator World Global HTTP 200 (184/174 discovered/parsed, 3 relevant, 3 accepted, 0 new); Elevator World India HTTP 200 (44/44, 0 relevant); Hindustan Times News Sitemap HTTP 200 (1,193/1,193, 1 relevant/accepted, 0 new); India Today sitemap HTTP 200 (404 parsed, 0 relevant); India TV sitemap HTTP 200 (166/166, 0 relevant); Gujarat Samachar HTTP 200 (391/391, 0 relevant); New Indian Express HTTP 200 (674/674, 0 relevant); News9 Live HTTP 200 (32/32, 0 relevant). GDELT remained HTTP 429 in backoff; News18 and Business Standard returned HTTP 403. No restricted source was retried outside its configured schedule.

The naturally scheduled YouTube query at `2026-11-28T06:37:35.635028Z` was a UK construction-hoist / trapped-rescue search. It returned HTTP 200 JSON, 190 bytes, in 1,088 ms, with 0 videos; 12 prior videos remain cached and 0 were newly saved. The persisted counter is now **37/100 total** (27 scheduled, 10 pagination); next request is no earlier than `2026-11-28T06:53:34.444689Z`. The 960-second minimum interval and the 325-search base queue remain intact.

Post-cycle API counts remained Today **0**, Yesterday **1**, Previous 2 Months **31** (28 non-Facebook), and All Dates **52** (47 non-Facebook). No new article was displayed or fabricated.

## Indian publisher discovery expansion and Amar Ujala archive check

**Code validation:** 28 November 2026. **Bounded live collection:** `2026-11-28T08:04:55Z`–`08:04:57Z`. No scheduler, YouTube, Facebook, or email configuration was changed. The single manual collector call selected only the five new publisher sources; its digest send was suppressed for that run only.

- Added five robots-listed public News Sitemaps: Dainik Jagran, Patrika, Jansatta, Aaj Tak, and Deccan Herald. The catalogue now contains **88 sources** (up from 83). The existing unified dashboard and its date filters were not changed.
- The sitemap parser now retains Google News publication language and keywords as relevance-only metadata. These fields are passed to the existing strict vertical-transportation relevance check; they do not replace the headline or become the displayed article summary. The filter also explicitly rejects “lift irrigation,” preventing this common non-elevator meaning from being accepted as VT news.
- Actual collector response and processing counts from the same bounded run:

| Source | HTTP | Discovered | Parsed | Date-valid candidates | Relevant | Accepted | Newly saved |
|---|---:|---:|---:|---:|---:|---:|---:|
| Dainik Jagran News Sitemap | 200 | 1,000 | 1,000 | 1,000 | 0 | 0 | 0 |
| Patrika Google News Sitemap | 200 | 763 | 763 | 763 | 0 | 0 | 0 |
| Jansatta News Sitemap | 200 | 305 | 305 | 305 | 0 | 0 | 0 |
| Aaj Tak News Sitemap | 200 | 904 | 904 | 904 | 0 | 0 | 0 |
| Deccan Herald News Sitemap | 200 | 432 | 432 | 432 | 0 | 0 | 0 |
| **Total** | **5 succeeded / 0 failed** | **3,404** | **3,404** | **3,404** | **0** | **0** | **0** |

These are current sitemap snapshots, not evidence that these publishers have no VT stories in their older archives. They supplied no eligible headline/metadata in this run. The existing cache remained **115 records before and after**; no historical news was removed and no demo records were created. The app’s `operational_no_eligible_articles` status means the endpoint and parser worked, but the observed snapshot did not pass relevance.

### Amar Ujala — 12 November story remains unverified

- The existing robots-listed current News Sitemap had previously returned HTTP 200 with 700 parsed entries and no eligible VT headline in the `2026-11-27` snapshot (see the earlier sitemap probe above).
- The live archive index `https://www.amarujala.com/sitemap/sitemap-index.xml` returned HTTP 200 with 355 entries. Its available dated shards 350–353 cover `2026-08-30` through `2026-10-24`; the expected `sitemap-354.xml` route returned HTTP 404. The index does not expose a dated archive shard covering 12 November.
- Public `/news-archives` and `/news-headlines` pages returned HTTP 200, but neither contained a `2026-11-12` date reference in the fetched HTML. No matching November 12 lift/elevator article URL or headline was verified from the accessible sitemap/archive evidence.
- **Blocker / next action:** Amar Ujala's accessible public sitemap/archive routes do not provide the requested date range in a working shard. Supply the article URL/headline if already known, or request the publisher to restore/provide an authorized archive route for 12 November. No blocked route was bypassed and no article was inferred from a search-result snippet.

### Verification

- `manage.py test news.tests.test_discovery news.tests.test_relevance`: **89 tests passed**.
- `manage.py check`: **passed**.
- One bounded real collector refresh exercised all five newly registered sources and persisted their HTTP/source diagnostics. The existing scheduler process was left running; its backend API target was not listening during this update, so no automatic full-source refresh was triggered.
- Django API GETs against the persisted cache returned HTTP 200 with `limit=100`, `truncated=false`: Today **0**, Yesterday **1**, Previous **31**, All Dates **52**. The status endpoint returned all **88** sources and showed each new sitemap as HTTP 200 / operational with no eligible records. The API totals match the existing 115-record cache's currently eligible view; the five-source run added no eligible records.
- Vite remained reachable at `http://127.0.0.1:5173/` (HTTP 200). The Django HTTP listener on port 8000 was unavailable, so the browser could not be verified against a live backend during this update; the Django test client verified the actual API views without enabling the scheduler's full refresh.
- This update does not claim that the 1,000-story target was met: the five new live sitemaps yielded **0** relevant/accepted/new records. Their source routes are operational; the observed content did not satisfy the existing relevance criteria.

## Relevance, translation and India Today implementation — 1 December 2026

### Changes made

- Tightened lift/elevator relevance handling in `backend/news/services/relevance.py`.
- Added explicit rejection coverage for powerlifting, weightlifting, bike/lift rides, JCB/dumper/vehicle lifting, lifting restrictions and Hindi/JCB/vehicle-lift false positives.
- Preserved genuine lifts, elevator projects, funicular access projects, escalators and construction-hoist industry reports.
- Extended `backend/news/services/translation.py` so non-English title and summary fields can be translated into English for analysis while preserving original content.
- Added in-process translation metrics and cache hit/miss visibility, plus 1-second request spacing and the existing 5-minute 429 cooldown.
- The India Today source is already registered and enabled as `India Today News Sitemap` with `https://www.indiatoday.in/news-it-sitemap.xml`.
- Improved India Today/current-sitemap candidate prioritisation in `backend/news/services/fetcher.py` using VT terms, incident terms, unseen URLs and publication metadata.
- Changed the frontend default date in `frontend/src/App.jsx` from All Dates to Today.

### Verification evidence

- Baseline targeted suite before changes: **121 tests passed**.
- Final focused relevance and translation suite: **53 tests passed**.
- Final sitemap, article-validator and discovery suite: **69 tests passed**.
- Complete backend suite: **196 tests passed**.
- Django `manage.py check`: passed.
- Frontend production build: passed, 395 modules transformed.
- Live date API counts at `2026-12-01T06:42Z`: Today 2, Yesterday 6, Previous 2 Months 58, All Dates 95.
- Live priority counts: Fatal 13, Injuries 11, Trapped / Rescue 12, Other Accident 14, Industry News 50.
- The deprecated `incident=fatal` API parameter returned HTTP 400 with the priority-parameter instruction.
- Browser verification: All Dates initially rendered 95 cards; after the Today default fix, reload rendered 2 cards and Today was `aria-pressed=true`.
- Browser also confirmed the two Today cards, original publisher links, and that the cached YouTube iframe/media behavior remains external-player-dependent.

### India Today live evidence

The direct live India Today sitemap request returned HTTP 200, `application/xml`, 487,429 bytes and 432 URL entries. The independent keyword sample found no title containing `lift`, `elevator`, `escalator`, `hoist`, `travelator`, `लिफ्ट`, or `एस्केलेटर`.

The runtime India Today source status later reported:

| State | HTTP | Discovered | Parsed | Bodies extracted | Relevant | Newly accepted |
|---|---:|---:|---:|---:|---:|---:|
| Latest observed | 200 | 431 | 431 | 4 | 0 | 0 |

The 431 parsed records were correctly rejected as unrelated where no VT equipment/context existed. India Today's source is therefore operational and its diagnostics are honest: no live VT record was fabricated or inserted.

### Remaining limitations

- Google Translate is used through the unofficial `deep-translator` Google web provider. It has no credential in this project and no provider-exposed quota API is assumed.
- The provider is capped locally by 1-second spacing and a 5-minute cooldown after HTTP/TooManyRequests-style rate limiting.
- Meta/Facebook/Instagram live credentials and approval state were not read or changed. Any credential-required or permission-required state remains external configuration.
- GDELT was in persisted HTTP 429 backoff during live verification.
- The live India Today snapshot contained no eligible VT keyword headline and did not add a cache record.
- Translation provider live requests were not issued as a service verification in this implementation pass; mocked provider tests and cache/rate-limit unit tests passed.
- Browser YouTube embed/player requests showed unavailable or aborted external embed content on some videos; this is reported as external media behavior, not as successful media loading.

## Continued defect remediation — 1 December 2026

### A. Previous Copilot findings verified

- The earlier relevance fix was partial: it added false-positive keywords but one test suite still allowed standalone `Elevator`, `Escalator`, `Lift`, and other regional equipment words to pass without context.
- The earlier cache reprocessing code existed, but it contained preserved-evidence exceptions that could retain stale articles.
- The earlier cache-pruning function was still a no-op: `prune_expired_articles()` returned all records and did not remove dated records.
- The earlier India Today source and Today-default frontend change were present.
- Translation title/summary support was present in code, but the reported live 3,641-failure scale was not independently reproducible from this pass.

### B. Relevance fixes and cache reprocessing

Changed files:

- `backend/news/services/relevance.py`
- `backend/news/tests/test_relevance.py`
- `backend/news/services/fetcher.py`
- `backend/news/tests/test_cache_store.py`
- `backend/news/tests/test_api.py`

Corrections:

- Standalone equipment names no longer establish relevance without an incident or industry context.
- Powerlifting, weightlifting, bike ride with `लिफ्ट`, JCB/crane/dumper vehicle lifting, lifting restrictions/bans and horse/loader rescue lifting are rejected.
- Genuine lift/elevator, escalator, travelator, hoist, inspection, maintenance, modernization and industry reports remain relevant.
- Existing cached accepted/rejected records are reprocessed with strict relevance before being persisted.
- Cache records are now classified before incident data is trusted, preventing unrelated records from receiving VT incident categories.

Actual cache evidence:

| Stage | Total | Accepted | Rejected | Older than 1 October 2026 | Unknown dates |
|---|---:|---:|---:|---:|---:|
| Initial current cache | 160 | 95 | 65 | 31 | 0 |
| Final persisted cache | 129 | 42 | 87 | 0 | 0 |

The initial 31 dated records older than the two-month cutoff at this evidence date were removed. One cached horse/loader YouTube false positive was found and moved from accepted to rejected by the final cache reprocess.

Live feed verification after reprocessing:

- All Dates: 42 cards
- Today: 1 card
- Horse/mare false-positive titles in All Dates: 0
- Frontend reload retained Today as the default and showed 1 card.

### C. Two-month retention implementation

`prune_expired_articles()` now:

- Calculates the cutoff as two calendar months before `Asia/Kolkata` local today.
- Uses `published_on`, timezone-aware `published_at`, or timezone-aware `source_seen_at`.
- Removes dated records older than the cutoff from memory.
- Retains records with unknown dates with an explicit unknown-date metric.
- Atomically persists the retained records.
- Applies expiry during cache restore and scheduled refresh completion.

The production JSON cache was inspected after persist and contained 129 records, with no record dated before 1 October 2026.

### D. Translation verification

- `needs_translation()` identifies non-ASCII and explicit non-English language metadata.
- Original title and summary remain unchanged in article records.
- `translate_article()` can produce separate `translated_title` and `translated_summary` analysis fields.
- Translation caching uses the existing `lru_cache` keyed by text.
- One-second request spacing and the 5-minute provider-cooldown remain.
- Mocked title/summary, repeated-text cache, provider-error and 429 tests pass.
- Live provider quota and current provider-success counts were not asserted; no credentials or quota endpoint were accessed.

### E. Testing and live verification

- Full backend suite: **196 tests passed**.
- Relevance/cache/API/core suites passed during the final focused run.
- Django `manage.py check`: passed.
- Frontend `npm run build`: passed, 395 modules transformed.
- Live backend API:
  - All: 42
  - Today: 1
- Live browser:
  - Today selected
  - 1 card mounted
  - Horse false positive absent
  - One YouTube embed request was externally aborted/unavailable; the original publisher link remained present.

### F. Remaining limitations

- Article expiry removes dated records older than two months; unknown-date records are preserved rather than guessing a date.
- The existing translation abstraction still uses the unofficial Google web provider through `deep-translator`; live provider success and quotas remain externally dependent.
- Full article-body enrichment and Facebook/Instagram diagnostics remain separate larger follow-up items; no credential or secret files were accessed.
- GDELT is currently in provider backoff and was not used to claim new live coverage.

## Completed translation, body extraction and India source expansion — 1 December 2026

### Translation

- Replaced title-only analysis with title and summary translation support.
- Preserved original title and summary for API/frontend display.
- Added stable SHA-256 text-key and language-pair cache keys.
- Added an atomic JSON translation cache at `backend/.cache/translation-cache.json`.
- Added 1-second request spacing, 2 bounded retries with exponential backoff, and 5-minute 429 cooldown.
- Added metrics for attempted, succeeded, failed, cached, skipped, cache hits, misses and cache size.
- Kept provider-specific code behind a small translation provider interface for a future legitimately configured provider.
- Added isolated cache-reset handling to translation tests to prevent disk/process cache pollution.

Verification:

- Hindi title plus Hindi summary mocked translation test passed.
- Stable/language-pair cache-key test passed.
- Repeated text cache test passed.
- 429 cooldown and provider-failure tests passed.
- Final translation suite: 8 tests passed.

Live provider status: the current process reported no provider failures or live API attempts after the cache reset and no credentials or secret files were accessed. This is not a claim of successful live translation quota verification.

### Article-body extraction

- `_extract_public_article_body()` remains robots/conformance limited and same-source domain restricted.
- Extracted body text is now stored in the article record and serialized in the API.
- OG image, OG video and OG video type metadata are extracted when publicly available.
- `_ARTICLE_ENRICHMENT_LIMIT` is configurable with `NEWS_ARTICLE_ENRICHMENT_LIMIT`, default 6 and bounded to 12.
- Candidate pages are prioritized from VT terms, incident terms, publication metadata and unseen URLs.
- Failed HTTP, redirect, robots, non-HTML, timeout and text-not-found outcomes remain explicit extraction diagnostics.

Verification:

- RSS media/body parsing tests passed.
- Body/summary/article URL preservation tests passed.
- Live article pages continue to report exact HTTP/extracted-character outcomes in source diagnostics.

### India source expansion

Verified by direct HTTP/XML parsing:

| Source | Route | Live status | Parsed records |
|---|---|---:|---:|
| OneIndia News RSS | `https://www.oneindia.com/rss/news-fb.xml` | 200 XML, 30 records | 30 |
| Republic World India RSS | `https://www.republicworld.com/rss/india.xml` | 200 XML, 34 records | 34 |
| Livemint | `https://www.livemint.com/rss/news` | 200 XML, 35 records | 35 |

Existing sitemap/RSS source additions were preserved. Direct probes that returned 404/403 or HTML-only responses were not registered or were not claimed operational:

- ThePrint redirect/HTML-only feed was not registered.
- Firstpost, Zee News, DNA India, The Telegraph, ANI, Times Now and several other candidates were HTTP 404/403/HTML.
- PTI returned HTML instead of parseable RSS.
- Business Standard RSS parsed directly with Python in a separate direct probe, but the application collector's live request returned HTTP 403; it remains in the registry and is reported `temporarily_unavailable`, not operational.

Live source status from the restarted application:

- OneIndia: HTTP 200, 30 discovered, 0 eligible VT articles.
- Republic: HTTP 200, 34 discovered, 0 eligible VT articles.
- Livemint: HTTP 200, 35 discovered, 0 eligible VT articles.
- Business Standard: HTTP 403, 0 parsed, 0 eligible.

These counts prove route availability and parser execution, not that the current snapshot contains a relevant VT incident.

### Broad incident classification

- Added explicit injury evidence for cuts, balance loss, falling inside lift/escalator areas, and bleeding.
- Added regression tests for a passenger cut, fall/lost balance and escalator fall with bleeding.
- Existing fatal, injuries, trapped/rescue and other-accident priority behavior is preserved.
- Classification still runs only after VT relevance passes.

### Final verification

- Full backend suite: 198 tests passed.
- Django system check: passed.
- Translation suite: 8 tests passed.
- Live source parser verification: OneIndia 30, Republic 34, Livemint 35 records.
- Live cache: 42 eligible records.
- Frontend build and live browser remain in the project verification flow.

## Live body extraction and live provider verification — 1 December 2026

### Live article-body extraction proof

A real cached Indian Express URL was fetched through `_extract_public_article_body()`:

- URL: `https://indianexpress.com/article/cities/bangalore/bengaluru-lift-operator-murder-motorcycle-dispute-10979722/`
- HTTP status: 200
- Extracted body: 1,703 characters
- Extracted title: `Bengaluru lift operator beaten to death by friends over motorcycle dispute, 3 held`
- Publisher publication timestamp: `2026-11-26T16:27:57+05:30`
- OG image: `https://images.indianexpress.com/2026/11/lift-operator-killers.jpg`
- Video metadata: none in the tested page
- Outcome: `article_text_extracted`

This proves the article body and media metadata path on a real cached publisher record. No blocked or unavailable path was represented as a successful extraction.

### Live multilingual provider result

The live provider was exercised with Hindi, Gujarati, Bengali and Japanese sample fields. The provider answered with `TooManyRequests` and no live text was translated. The application converted this into `TranslationProviderError`, applied the existing 5-minute cooldown, and preserved the original-language article fields instead of rejecting silently.

The live API status after this run showed zero provider metrics from the separate process snapshot because provider attempt metrics are process-local; the provider result itself was observed in the direct service process.

Provider limitation:

- Deep-translator Google web provider is unofficial and quota/rate-limit controlled externally.
- No API key or provider quota dashboard was available or accessed.
- Live success remains external-rate-dependent.
- Disk translation cache, stable hash keys, 1-second spacing, retry/backoff and 429 cooldown are implemented.

### Source and test evidence

- OneIndia, Republic World, Livemint and other RSS routes were parsed through the existing RSS parser.
- OneIndia live: HTTP 200, 30 parsed.
- Republic live: HTTP 200, 34 parsed.
- Livemint live: HTTP 200, 35 parsed.
- Business Standard direct route returned HTTP 200 in a direct bounded probe, but the application collector returned HTTP 403 and remains `temporarily_unavailable`.
- Final source subset: 77 tests passed.
- Full suite: 198 tests passed.
- Frontend final build: passed.

## Incident subtype and source inventory completion — 1 December 2026

### Detailed incident understanding

The incident classifier now exposes these VT-specific subtypes after relevance passes:

| Subtype | Captured evidence |
|---|---|
| Entrapment | Hand, finger, leg, clothing or body part caught between/inside a door |
| Stranded | Elevator/lift stopped, stuck or passengers remaining inside |
| Fall or slip | Fall or balance loss on escalator, travelator or moving walk |
| Door incident | Closing, crushing, jamming or trapping at a lift/shaft door |
| Mechanical failure | Sudden jerk, cable failure, freefall or uncontrolled movement |
| Rescue | Fire brigade, firefighter, technician or emergency-team rescue |
| Passenger complaint | Repeated stops, unsafe operation or frequent breakdown complaints |

General maintenance, inspection, installation and modernization remain industry news unless report text provides a confirmed incident outcome.

The API Incident object includes `subtypes` and `subtype_evidence`; the React card displays a short `Incident signals` line. Relevance is still evaluated before classification.

### Added verified Indian sources

The live HTTP/XML batch produced these added registry entries:

| Source | Live result |
|---|---|
| News18 India RSS | Registered and application-tested; live collector returned HTTP 403 |
| Sakshi Telugu RSS | HTTP 200, 10 parsed in direct parser verification |
| Mathrubhumi RSS | HTTP 200, 59 parsed in direct parser verification |
| OneIndia News RSS | HTTP 200, 30 discovered in runtime status, 0 VT eligible |
| Republic World India RSS | HTTP 200, 34 discovered in runtime status, 0 VT eligible |

The requested source catalog includes many portals whose route was not proven. The following routes were tested and not added as verified operational sources:

- Navbharat Times RSS: HTTP 404
- Live Hindustan RSS: HTTP 503
- Zee News, Zee24Taas, WION: HTTP 403
- News18 Hindi: HTTP 404
- Times Now, Firstpost, Prajavani, Dinamalar, Daily Thanthi, Malayala Manorama: HTTP 404
- Eenadu: HTTP 200 HTML, no verified RSS route
- The Wire/Scroll/ThePrint: HTML, timeout or no verified parseable feed route

A route's publisher homepage presence is not treated as a verified source. It can be added later if an official RSS/sitemap endpoint and robots terms are verified.

### Live result

- Live registry: 95 sources
- Live dashboard operational source status: 30
- Live eligible cache/API: 43
- Today: 1
- Browser card: Trapped / Rescue, with `Incident signals: rescue`
- No horse/mare false-positive card appeared in the verified browser feed.
- Full backend suite: 199 tests passed.

## Complete 107-publisher inventory reconciliation — 1 December 2026

The inventory is counted in seven user-defined groups: 10 + 20 + 20 + 15 + 20 + 17 + 5 = 107.

Verified application-level or direct XML-capable routes are listed below. “Enabled” means an active feed/sitemap endpoint exists in `source_registry.py`; “Candidate” means the publisher was investigated but no verified route was enabled.

| Publisher section | Publisher names already or newly represented | Actual status |
|---|---|---|
| Specialized VT publishers | Elevator World India, Elevator World Global/Daily News, Construction Week India, Construction World, Infrastructure Today, Industrial Safety Review/OHS India, Lift-related trade candidates | Elevator World routes enabled; trade/safety candidates remain endpoint/permission dependent |
| National English | NDTV, Hindustan Times, Indian Express, India Today, News18, Hindu, Deccan Herald, New Indian Express, India TV, Republic, OneIndia, Dainik Jagran, Aaj Tak, ABP Live, LiveMint, Amar Ujala, Patrika, Jansatta, Gujarat Samachar | 16 RSS/sitemap routes live-tested or already enabled; remaining names are candidates until exact official feed/sitemap is verified |
| North India/regional | Jagran, Amar Ujala, Aaj Tak, ABP Live, Dainik Bhaskar, Patrika, Jansatta, Dainik Jagran, Gujarat Samachar, etc. | Existing routes preserved; regional editions are separate registry targets but a shared edition feed is not duplicated |
| Maharashtra | Maharashtra regional publishers | No route was claimed operational without real XML evidence |
| South India | Sakshi, Mathrubhumi, Deccan Herald, The Hindu Chennai, The Indian Express; candidate expansion for Eenadu, Daily Thanthi, Malayala Manorama, Dinamalar, Prajavani | Sakshi and Mathrubhumi verified at HTTP 200; other routes remain blocked/404/HTML pending route discovery |
| West/East/regional | Gujarat Samachar, ABP Live, Amar Ujala, Deccan Herald, Jagran, Jansatta, Aaj Tak | Verified routes retained; Bengali/Odia/Assamese/English regional routes require exact official endpoint verification |
| Wire/legal | PTI, ANI, IANS, LiveLaw, Bar and Bench | PTI HTML/not parseable; ANI/PTI some blocked/404 probes; no legal/civic route claimed operational |

### Live source refresh evidence

Real run `9a9e483888ff4df5a42d4b0c83ced93a` at `2026-12-01T09:53:07Z`:

- Sources attempted: 27
- Skipped by source interval: 12
- Successful: 20
- Failed: 7
- Received: 7,726
- Parsed: 7,716
- VT relevant: 4
- Accepted: 16
- Newly saved: 0
- Cache after refresh: 130 raw records
- Outside retention: 1
- Translation failures: 4,473
- API All Dates: 42

The 16 accepted count is not newly collected: it includes already cached records.

The 4,473 translation failures are a provider/blocker condition, not a successful multilingual feed. Original-language records were not converted to relevance failures solely by missing English translation; title/body evidence and context remained independently available.

### Live source statuses

- News18 India RSS: HTTP 403
- News18 India sitemap: HTTP 403
- Business Standard RSS/sitemap: HTTP 403
- GDELT: 429/backoff
- Meta/Facebook/Instagram: credential/token-denied or credentials-required
- OneIndia RSS: HTTP 200 / 30 discovered / 0 VT eligible
- Republic RSS: HTTP 200 / 34 discovered / 0 VT eligible
- Sakshi RSS: HTTP 200 / 10 discovered / 0 VT eligible
- Mathrubhumi RSS: HTTP 200 / 59 discovered / 0 VT eligible

### Remaining 107-list blockers

The complete 107 names are not all claimed operational. Routes with no official machine-readable endpoint, 404/403/HTML-only responses, or access terms could not be enabled without fabrication or bypass. Each will remain a candidate entry or unsupported source until its official RSS/sitemap/category API is verified.

### Final runtime closeout

- Latest bounded refresh run ID: `9a9e483888ff4df5a42d4b0c83ced93a`
- Live API/cache eligible count: 42
- Live source registry count: 95
- Live source registry count after exact-inventory reconciliation: 107

### Scheduler and deployment readiness

- Global cadence configured to exactly 120 seconds; 30 possible cycles per hour.
- Separate Django management worker command: `python manage.py run_news_scheduler`.
- Backend command: `python manage.py runserver 0.0.0.0:<port>` or production WSGI/ASGI server.
- Health endpoint: `GET /api/news/health/`.
- Refresh endpoint: `POST /api/news/refresh/`, protected for loopback/scheduler token as before.
- Duplicate worker protection: persistent `backend/.cache/scheduler.lock` PID sentinel plus stale-PID cleanup.
- Scheduler unit tests cover cadence and second-process rejection.
- Live one-shot scheduler verified: 20 successful/25 attempted, 14 skipped.
- Live loop and backend processes remain separate; scheduler heartbeats and source cadence are persisted process-safe where supported.
- Generic `Procfile` declares `web` and `worker` roles only; no external deployment provider or infrastructure account was configured.
- Cache, source-status, GDELT cursor and scheduler lock remain local filesystem files; deployment requires a persistent writable volume.
- Exact global refresh cadence: 120 seconds, 30 cycles/hour
- Full backend test suite: 199 passed
- Django system check: passed
- Frontend production build: passed
- Browser: Today remains selected; 1 Today card was mounted with the original publisher link and rescue incident subtype
- Clean restart verification: backend listener PID 24912, frontend listener PID 17064, no recurring scheduler shell process left running
- Today browser verification after clean restart: 1 card, Today selected, horse false-positive absent, one card with incident subtype
- Live MyMemory provider evidence:
  - Hindi: `Escalator malfunction at Lucknow Metro Station` → VT relevant
  - Gujarati: `Passengers trapped in an elevator in Surat` → VT relevant
  - Bengali: `Passenger injured in escalator accident` → VT relevant
  - Marathi: `Passengers trapped in elevator` → VT relevant
  - Tamil: `Passengers were trapped in the elevator` → VT relevant
  - Telugu: `Passengers were trapped in the elevator` → VT relevant

### Exact requested 107-publisher reconciliation

Status abbreviations: `Enabled` = application route exists; `Verified limited` = XML/route direct-verified but not yet eligible; `Blocked/404/HTML` = permitted route not established; `Candidate` = no machine-readable route enabled.

#### A. Specialized VT publishers (10)

| # | Requested publisher | Existing | Enabled | Status |
|---|---|---|---|---|
| 1 | Elevator World India | Yes | Yes | Verified HTML collector |
| 2 | Elevator World Daily News | No exact name; Elevator World global route exists | Yes | `Elevator World - Global News` |
| 3 | LiftInverter India Accident Log | No | No | Candidate |
| 4 | Elevator Accident Blog (India) | No | No | Candidate |
| 5 | Elevating India | No | No | Candidate |
| 6 | Construction Week India | Candidate | No | Official route not verified |
| 7 | Construction World | Yes | No | Existing route returned no useful feed |
| 8 | Infrastructure Today | No | No | Candidate |
| 9 | Industrial Safety Review | No | No | Candidate |
| 10 | OHS India | No | No | Candidate |

#### B. National English portals (20)

| # | Requested publisher | Existing | Enabled | Status |
|---|---|---|---|---|
| 1 | NDTV | Yes | Yes | RSS HTTP 200/XML |
| 2 | Times of India | Yes | Yes | Robots-listed sitemap adapter |
| 3 | Hindustan Times | Yes | Yes | RSS and sitemap enabled |
| 4 | The Indian Express | Yes | Yes | RSS enabled |
| 5 | India Today | Yes | Yes | Sitemap enabled |
| 6 | News18 India | Yes | Yes | Sitemap candidate; RSS application 403 |
| 7 | The Hindu | Yes | Yes | RSS and Chennai RSS enabled |
| 8 | Deccan Herald | Yes | Yes | Sitemap enabled |
| 9 | The New Indian Express | Yes | Yes | Sitemap enabled |
| 10 | DNA India | No | No | Probe returned 403 |
| 11 | Zee News | No | No | Probe returned 403 |
| 12 | Republic World | Yes | Yes | RSS verified 200/XML |
| 13 | Times Now | No | No | Probe returned 404 |
| 14 | News9 / Mirror Now | News9 Live existing | Yes | News9 sitemap enabled |
| 15 | WION | No | No | Probe returned 403 |
| 16 | Firstpost | No | No | Probe returned 404 |
| 17 | The Quint | No | No | Candidate |
| 18 | Scroll.in | No | No | HTML-only route at verification time |
| 19 | ThePrint | No | No | Timeout/HTML-only route |
| 20 | LiveMint | Yes | Yes | RSS verified 200/XML |

#### C. Delhi-NCR, UP, Haryana and North India (20)

| # | Requested publisher | Existing | Enabled | Status |
|---|---|---|---|---|
| 1 | Dainik Jagran — NCR | Existing Jagran sitemap | Yes | HTTP 200/XML |
| 2 | Amar Ujala — Ghaziabad | Amar Ujala sitemap | Yes | HTTP 200/XML |
| 3 | Amar Ujala — Noida | Amar Ujala sitemap | Yes | Same technical feed; separate edition not fabricated |
| 4 | Navbharat Times — NCR | No | No | Probe 404 |
| 5 | Live Hindustan — NCR | No | No | Probe 503 |
| 6 | Aaj Tak | Yes | Yes | Sitemap enabled |
| 7 | ABP Live — UP/UK | Existing ABP sitemap | Yes | HTTP 200/XML |
| 8 | News18 Hindi — Uttar Pradesh | Existing News18 family | No | Hindi route 404/application 403 |
| 9 | TV9 Bharatvarsh | No | No | Candidate |
| 10 | India TV Hindi | Existing India TV sitemap | Yes | Sitemap enabled |
| 11 | Dainik Bhaskar — National | Yes | Yes | Google sitemap shard enabled |
| 12 | Patrika — Uttar Pradesh | Yes | Yes | Sitemap HTTP 200/XML |
| 13 | Punjab Kesari — Delhi | No | No | Candidate |
| 14 | The Tribune — Chandigarh/Haryana | No | No | Candidate |
| 15 | Noida News / Tricity Today | No | No | Candidate |
| 16 | Greater Noida News / Ten News | No | No | Candidate |
| 17 | Rajasthan Patrika | No exact route | No | Candidate |
| 18 | Prabhat Khabar — Bihar/Jharkhand | No | No | Candidate |
| 19 | Haribhoomi — MP/CG/Haryana | No | No | Candidate |
| 20 | Nai Dunia — MP/CG | No | No | Candidate |

#### D. Mumbai, Pune and Maharashtra (15)

| # | Requested publisher | Existing | Enabled | Status |
|---|---|---|---|---|
| 1 | Mid-Day — Mumbai | No | No | Candidate |
| 2 | The Free Press Journal — Mumbai | No | No | Candidate |
| 3 | Mumbai Mirror | No | No | Candidate |
| 4 | Pune Mirror | No | No | Candidate |
| 5 | Lokmat | No | No | Candidate |
| 6 | Maharashtra Times | No | No | Candidate |
| 7 | Sakal / eSakal | No | No | Candidate |
| 8 | Loksatta | No | No | Candidate |
| 9 | ABP Majha | No exact route | No | Candidate |
| 10 | TV9 Marathi | No | No | Candidate |
| 11 | Zee 24 Taas | No | No | Probe 403 |
| 12 | Saamana | No | No | Candidate |
| 13 | Divya Marathi | No | No | Candidate |
| 14 | Pudhari | No | No | Candidate |
| 15 | Nagpur Today | No | No | Candidate |

#### E. Bengaluru, Chennai, Hyderabad and South India (20)

| # | Requested publisher | Existing | Enabled | Status |
|---|---|---|---|---|
| 1 | Bangalore Mirror | No | No | Candidate |
| 2 | The News Minute | No | No | Candidate |
| 3 | DT Next — Chennai | No | No | Candidate |
| 4 | Telangana Today | No | No | Candidate |
| 5 | The Hans India | No | No | Candidate |
| 6 | Deccan Chronicle | No | No | Candidate |
| 7 | Daily Thanthi | No | No | Probe 404 |
| 8 | Dinamalar | No | No | Probe 404 |
| 9 | Dinakaran | No | No | Candidate |
| 10 | Puthiya Thalaimurai | No | No | Candidate |
| 11 | Polimer News | No | No | Candidate |
| 12 | Eenadu | No | No | HTML-only route, no RSS verified |
| 13 | Sakshi | Yes | Yes | RSS HTTP 200/XML |
| 14 | Andhra Jyothy | No | No | Candidate |
| 15 | TV9 Telugu | No | No | Candidate |
| 16 | Malayala Manorama | No | No | Probe 404 |
| 17 | Mathrubhumi | Yes | Yes | RSS HTTP 200/XML |
| 18 | Asianet News | No | No | Candidate |
| 19 | Vijaya Karnataka | No | No | Candidate |
| 20 | Prajavani | No | No | Probe 404 |

#### F. West, East and regional publishers (17)

| # | Requested publisher | Existing | Enabled | Status |
|---|---|---|---|---|
| 1 | Gujarat Samachar | Yes | Yes | Sitemap HTTP 200/XML |
| 2 | Sandesh — Gujarat | No | No | Candidate |
| 3 | Divya Bhaskar — Gujarat | Yes (Dainik Bhaskar/Gujarat) | Yes | Sitemap family |
| 4 | Ahmedabad Mirror | No | No | Candidate |
| 5 | TV9 Gujarati | No | No | Candidate |
| 6 | DeshGujarat | No | No | Candidate |
| 7 | Anandabazar Patrika | No | No | Candidate |
| 8 | Bartaman Patrika | No | No | Candidate |
| 9 | Sangbad Pratidin | No | No | Candidate |
| 10 | The Telegraph India | No | No | Probe 403 |
| 11 | ABP Ananda | Existing ABP family | No exact route | Candidate |
| 12 | Sambad | No | No | Candidate |
| 13 | Odisha TV / OTV | No | No | Candidate |
| 14 | Pragativadi | No | No | Candidate |
| 15 | The Assam Tribune | No | No | Candidate |
| 16 | G Plus — Guwahati | No | No | Candidate |
| 17 | ETV Bharat | No | No | Candidate |

#### G. Wire agencies and legal/civic reporting (5)

| # | Requested publisher | Existing | Enabled | Status |
|---|---|---|---|---|
| 1 | Press Trust of India | No | No | PTI route returned HTML/not parseable |
| 2 | ANI News | No | No | Probe 403 |
| 3 | IANS Live | No | No | Candidate |
| 4 | LiveLaw | No | No | Candidate |
| 5 | Bar and Bench | No | No | Candidate |
