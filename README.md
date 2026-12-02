# NLETA VT News

NLETA VT News is a React/Vite editorial client backed by a Django REST Framework source-ingestion API. It displays verified publisher metadata and directs each story card to its original article or authorized social post. It does not create demo stories.

## Architecture

- `frontend/`: React 18, JavaScript JSX, Vite, Tailwind CSS, Framer Motion and GSAP ScrollTrigger.
- `backend/`: Python 3.11+, Django and Django REST Framework. The backend has no database.
- Local mode is the default outside Render (`DJANGO_DEBUG=true`); Render defaults to production mode and rejects `DJANGO_DEBUG=true`.
- Django and Vite do not load `.env` files. Local development uses safe defaults; production configuration is supplied through the service environment.
- `backend/news/services/source_registry.py`: operational feed/search adapters and documented, unconfigured candidates.
- `backend/news/services/discovery.py`: GDELT full-text query construction and official YouTube Data API response parsing.
- `backend/news/services/fetcher.py`: scheduled source polling, RSS/Atom/HTML/JSON parsing, relevance, validation, deduplication, date/priority filters, diagnostics and cache refresh.
- `backend/news/services/cache_store.py`: atomic JSON persistence for accepted article records.
- `backend/news/services/scheduler.py` and `backend/news/management/commands/run_news_scheduler.py`: separate polling process calling the local refresh API.
- `backend/news/tests/`: Django unit/API tests.

## Run on Windows PowerShell

Start the backend from its directory:

```powershell
Set-Location "C:\Users\ajays\OneDrive\Desktop\Nelta_VT_News\nleta-vt-news\backend"
'RENDER','RENDER_EXTERNAL_HOSTNAME','DJANGO_SECRET_KEY','NEWS_SCHEDULER_TOKEN','NEWS_API_REFRESH_URL','NEWS_CACHE_PATH' | ForEach-Object { Remove-Item -LiteralPath ("Env:\" + $_) -ErrorAction SilentlyContinue }
$env:DJANGO_DEBUG = 'true'
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py runserver 127.0.0.1:8000
```

Leave that terminal running. To stop the backend, press `Ctrl+C` in that terminal.

In a second terminal, start the frontend:

```powershell
Set-Location "C:\Users\ajays\OneDrive\Desktop\Nelta_VT_News\nleta-vt-news\frontend"
npm install
npm run dev
```

Leave it running and open `http://127.0.0.1:5173/`. The Vite development proxy defaults to the local Django server at `http://127.0.0.1:8000`; `VITE_API_PROXY_TARGET` may select another HTTP loopback address, but remote targets are rejected. Development ignores `VITE_API_BASE_URL`. Vite reads no project `.env` files. Press `Ctrl+C` in this terminal to stop Vite.

In a third terminal, activate the backend environment and start the optional local scheduler:

```powershell
Set-Location "C:\Users\ajays\OneDrive\Desktop\Nelta_VT_News\nleta-vt-news\backend"
'RENDER','RENDER_EXTERNAL_HOSTNAME','DJANGO_SECRET_KEY','NEWS_SCHEDULER_TOKEN','NEWS_CACHE_PATH' | ForEach-Object { Remove-Item -LiteralPath ("Env:\" + $_) -ErrorAction SilentlyContinue }
Remove-Item Env:\NEWS_API_REFRESH_URL -ErrorAction SilentlyContinue
$env:DJANGO_DEBUG = 'true'
.\.venv\Scripts\Activate.ps1
python manage.py run_news_scheduler
```

The scheduler defaults to the local API and rejects a non-loopback target while `DEBUG` is enabled. It refreshes immediately and then keeps a 120-second start-to-start cadence. Only run one scheduler at a time; the process lock rejects a duplicate. Press `Ctrl+C` to stop it.

Check local API endpoints from PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/news/health/
Invoke-RestMethod "http://127.0.0.1:8000/api/news/?date=today&limit=1000"
Invoke-RestMethod http://127.0.0.1:8000/api/news/status/
```

Safely verify the local refresh endpoint without polling sources by submitting an empty source allowlist:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/news/refresh/ -ContentType "application/json" -Body '{"source_names":[]}'
```

The local JSON cache defaults to `backend/.cache/news-cache.json`. The API owns cache writes; the scheduler only calls the refresh endpoint. Production uses the separately configured Render cache path below.

## API and date sections

- `GET /api/news/?date=today&limit=1000`
- `GET /api/news/?date=yesterday&limit=1000`
- `GET /api/news/?date=previous&limit=1000`
- Optional priority filter: `priority=all|fatal|trapped_rescue|injuries|other_accident|industry_news`
- `GET /api/news/status/`
- `POST /api/news/refresh/` (loopback development or authenticated scheduler only)

The date sections are Today, Yesterday, Previous 2 Months and All Dates. Date boundaries and displayed dates use `Asia/Kolkata`. Previous excludes Today and Yesterday and includes records from the date two calendar months before today. The independent priority filter supports Fatal, Trapped / Rescue, Injuries, Other Accident and Industry News without changing date sections. Results are ordered by incident priority, then publication time. `limit` is 1–1000 (default 1000). The API rejects the old `incident` parameter.

The local refresh endpoint may receive `{"source_names":["Configured Source"]}` to refresh only selected configured sources. Omitting `source_names` retains the scheduler's existing all-source behavior; unknown names are rejected.

The ingestion relevance check covers lift/elevator, escalator, travelator, moving walk/walkway and construction/builder/material/personnel hoists, including selected local-language terms. Explicit equipment headlines no longer need an additional incident/context keyword; the ambiguous English word “lift” still needs context to avoid unrelated matches. Candidates are checked using their headline and summary first; non-English candidates that lack enough evidence are translated with `deep-translator` before rejection. Search queries, keywords and hashtags are discovery metadata, not article evidence. When an article body is available, body-only matches must be supported by a single sentence rather than unrelated text elsewhere on the page. Stale cached relevance tags alone cannot keep an article eligible. No Google Cloud API key is required. This package uses Google's public translation webpage rather than an official supported API and may be rate-limited or change without notice. Entertainment/fiction, pranks, memes, generic educational/fitness content, unrelated work injuries, and unsupported keyword-only matches remain rejected. GDELT DOC searches indexed full text but does not return the full article body or a content excerpt to this app. Incident cards visibly mark automated incident classifications as **Auto** and retain the text evidence.

Fatal classification requires explicit death evidence; electrocution alone is not treated as a confirmed death. Injury and trapped/rescue categories likewise require explicit text evidence. Existing cached records are reprocessed on backend startup. Rejected records are kept in the local cache with a rejection reason but excluded from API feed results, including after a later successful refresh. Related reports are conservatively consolidated by canonical URL/video ID or matching incident date, equipment/category, location and distinctive title/summary details. Consolidated cards retain original source links under “Other reporting sources”; ambiguous similar headlines are not merged.

YouTube is stricter than ordinary publisher feeds: in addition to the equipment/context checks, an incident video needs identifiable news/official-channel metadata and a report-specific factual detail (for example, a named emergency service, hospital, age or location). Fictional/drama, generic “stuck elevator” clips, unrelated heavy-lift drone videos and videos without enough source evidence are rejected from the feed. A YouTube search result or Shorts label alone is never evidence that an incident occurred; `Shorts` by itself is not a rejection reason.

Article responses may include `language`, `country`, `discovery_provider`, `image_url`, `video_url` and `video_type` when the source provides those fields. Only HTTP(S) media URLs are retained. The frontend displays source images, supported YouTube/Vimeo embeds and direct video resources when their metadata identifies a supported format. Every media card includes a link to the original article/post. GDELT returns `seendate` (when GDELT first saw the article), not a guaranteed publisher publication time; such records expose `date_basis=source_seen_at`, `source_seen_at`, and `publication_precision=source_seen_date`. Their date sections use the provider-seen date and the card labels it as “First seen,” rather than presenting it as a verified publication timestamp.

## Cache and scheduler behavior

Articles and retained previously cached rejections are stored atomically in a JSON file at `NEWS_CACHE_PATH`; by default this is `backend/.cache/news-cache.json`. The cache survives ordinary backend restarts, retains records from the rolling three-calendar-month cutoff, and persists the last successful refresh timestamp. Only records that pass the current relevance validation are returned to the news API. Set `NEWS_CACHE_PATH` to an appropriate writable durable location in deployments. The cache file is runtime data and is git-ignored.

Source request diagnostics and scheduler heartbeat remain process-local. The GDELT recurring-query cursor is atomically saved beside the cache so a backend restart does not restart the rotation at its first query. After an API restart, cached articles and their last refresh time are restored, but the scheduler is reported inactive until its new heartbeat arrives. `cache_persist_error` in `/api/news/status/` reports article-cache persistence failures. A scheduler heartbeat is a freshness lease, not an operating-system process probe.

## Source and third-party access limitations

`backend/news/services/source_registry.py` marks unverified or restricted candidates without polling them. A homepage or successful HTTP response alone is not treated as an operational news integration. GDELT results expose publisher domains observed in accepted cached articles at `/api/news/status/`; these are discovery records, not independently verified publisher feeds. The recurring collector cycles three focused searches per refresh through a priority-ordered plan spanning five equipment groups, four accident classes, global and India scopes, 34 explicit country scopes for fatal/rescue/injury searches, plus industry-news queries. Normal searches use a rolling one-week window; every twelfth refresh uses a three-month window for wider recovery. Requests are spaced by at least five seconds and result pages are followed until a short page or a repeated page; GDELT's 250-record page size is a provider limit, not a local result cutoff. Provider throttling, malformed responses and timeouts are reported as failures rather than empty successful results.

The registry includes:

- The GDELT DOC 2.0 full-text search endpoint. Its recurring plan targets fatal, trapped/rescue, injuries and other accidents for each equipment group in global and India-scoped searches; fatal, trapped/rescue and injury searches also run against 34 explicit country scopes, and industry news is searched separately. India and country scopes use GDELT `sourcecountry` filters; actual returned source-country metadata must still be checked before interpreting results as country-accurate.
- GDELT searches monitored global coverage, including supported non-English coverage through machine translation. Results may include publisher URLs, language, source-country and image metadata. Run a resumable, date-windowed targeted recovery from the backend directory with `python manage.py backfill_gdelt_news`; by default it searches the previous three calendar months, continues until the provider returns a failure, and saves progress beside the news cache. The current plan contains 152 searches for each of four explicit 30-day `Asia/Kolkata` calendar windows (converted to UTC for the API), with provider pagination up to its 250-record page size. At least five seconds between API requests means a complete run takes substantial time, before pagination. GDELT throttling is possible; a failed query stops the run, preserves prior cached articles, and can be resumed later. This does not guarantee complete worldwide coverage.
- An official YouTube Data API v3 search adapter, disabled until a key is configured. It rotates through 25 multilingual searches covering all five equipment groups and fatal, trapped/rescue, injuries, other accidents and industry news. It makes one billable `search.list` request per source run, requesting up to 50 results; a page token is persisted and continued on a later run before advancing the query. A persisted UTC-day safety cap limits requests to 80/day (8,000 quota units), below YouTube's default 10,000-unit daily quota. It preserves the original video title, channel name, upload date, description, thumbnail, video ID and URL, and passes candidates through the existing relevance validation, incident classification, deduplication and persistent article cache.

### YouTube API key setup

To enable YouTube locally, provide `YOUTUBE_DATA_API_KEY` as a backend process environment variable after enabling **YouTube Data API v3** in your Google Cloud project and restricting the key to that API. Do not put it in frontend variables or source files. Django does not load `.env` files; restart the backend and scheduler after changing their process environment.

Run these commands in two separate PowerShell terminals from the project root:

```powershell
# Backend terminal
Set-Location "C:\Users\ajays\OneDrive\Desktop\Nelta_VT_News\nleta-vt-news\backend"
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

```powershell
# Scheduler terminal
Set-Location "C:\Users\ajays\OneDrive\Desktop\Nelta_VT_News\nleta-vt-news\backend"
.\.venv\Scripts\python.exe manage.py run_news_scheduler
```

After both processes restart with the key configured, the live verification is one real `search.list` request through the scheduler/API pipeline. Check `GET http://127.0.0.1:8000/api/news/status/` for YouTube configuration, last successful request/error, query, discovery/acceptance/rejection counts, pagination and quota diagnostics. The key must not appear in status or logs. A source is not live-verified until that request returns a valid API response; YouTube results do not always include a source-language field, so language is retained only when supplied by the API. At this time no live request has been made from this workspace.

Non-English titles are translated to English using `deep-translator`'s Google Translate provider. The original title, language and description remain unchanged; a distinct English title is stored separately and displayed immediately below the original as **English Translation**. English titles are not sent for duplicate translation, identical translations are omitted, and summaries/article bodies are never sent for translation. No API key is used. Translation requires an internet connection and may be throttled or blocked by Google because this package uses the public translation webpage rather than an official supported API. Requests are serialized to one per second; a Google rate-limit response pauses further translation attempts for five minutes instead of repeatedly retrying. Translation behavior is unit-tested with mocked provider responses; live availability depends on Google's response.

Google News India and global RSS endpoints were checked and returned HTTP 200/XML, but the feed response limits the RSS results to personal, non-commercial feed readers. This project is an internal research tool, but that does not by itself establish that its use is permitted; these endpoints remain **not polled** until the operator verifies permission or obtains licensed access. Google News does not provide direct publisher URLs in every RSS record, so redirect resolution must also be authorized and validated before enabling such a source.

Meta social adapters use only official Graph API endpoints and never scrape login-protected content. The existing managed-asset adapters can read only assets the operator is authorized to manage. Official public-content adapters are also wired, but remain disabled until Meta access approval and explicit configuration are supplied:

- `META_GRAPH_API_VERSION`: the Graph API version approved for the Meta app.
- `META_ACCESS_TOKEN`: an authorized, appropriately scoped access token. Keep it private; the application sends it as a bearer header and does not expose it in the API status response.
- `META_FACEBOOK_PAGE_ID`: the Facebook Page identifier for the authorized Page feed integration.
- `META_INSTAGRAM_USER_ID`: the Instagram professional-account identifier authorized for the Instagram media endpoint.
- `META_INSTAGRAM_PUBLIC_CONTENT_ACCESS=true`: explicit operator confirmation that Meta approved the app's Instagram Public Content Access feature.
- `META_INSTAGRAM_HASHTAGS`: optional comma-separated public equipment tags. Default: `elevator,escalator,travelator,movingwalkway,constructionhoist`; maximum 30 unique tags per rolling seven days per Meta's API limit.
- `META_FACEBOOK_PUBLIC_CONTENT_ACCESS=true`: explicit operator confirmation that the app passed business verification and App Review for Page Public Content Access.
- `META_FACEBOOK_PUBLIC_PAGE_IDS`: comma-separated public Facebook Page IDs whose public posts and videos the approved app may read.

The Facebook and Instagram source rows remain `credentials_required` until all corresponding values are set. Instagram access requires an eligible professional account and Meta app permissions; Facebook access requires Page authorization and permissions. These adapters do not imply access to all public content. API errors and permission denials appear in per-source diagnostics.

Instagram's approved public hashtag adapter uses `GET /ig_hashtag_search` and each tag's paginated `/recent_media` edge to collect available captions, account names, original post permalinks, images and video metadata. Meta requires App Review approval for **Instagram Public Content Access** and `instagram_basic`, plus an authorized Instagram Business or Creator account and user token. It is not unrestricted account search: discovery is limited to tagged posts, the API caps 30 unique hashtag queries per seven-day window, and media retrieval for a hashtag also counts against that limit. Some media URLs (including certain licensed-audio Reels) are intentionally omitted by Meta.

The Facebook adapters collect paginated Page posts and videos from the authorized Page or explicitly configured public Page IDs. Run `python manage.py check_facebook_access` from `backend/` to safely verify `/me`, `/me/permissions`, `/me/accounts`, Page posts, video access and pagination; the command never prints access tokens. Meta's **Page Public Content Access** feature unlocks Page Search and public Page content, requires business verification and successful App Review, and in testing is limited to Pages whose admins have a role on the app. Meta recommends a system-user token for Page Public Content Access to reduce rate-limit issues. A user token for a managed Page does not grant access to every public Page; third-party Page access stays disabled until approval and explicit Page IDs are configured. Meta's Page Feed documentation further notes that video posts may require the requester to be a Page admin; the adapter records a video-permission error without discarding successfully fetched Page posts. The integration does not search arbitrary people, private groups or all Facebook posts. See Meta's [Instagram hashtag search requirements](https://developers.facebook.com/docs/instagram-api/guides/hashtag-search/), [Page Public Content Access requirements](https://developers.facebook.com/docs/features-reference/page-public-content-access/), and [Page Feed permissions and limitations](https://developers.facebook.com/docs/graph-api/reference/page/posts/) before enabling either public adapter.

Google News RSS is not polled. Live endpoints returned a feed notice limiting use to personal, non-commercial feed readers; the project uses GDELT's public DOC search instead. This is not a claim that GDELT provides complete worldwide coverage: results depend on its monitored sources, translation support, relevance ranking, API availability and record limits. YouTube and Meta access are separate integrations and are not represented as active without their required access.

## Configuration and verification

### Render deployment

The project root (the directory containing this README and `Procfile`) is the Render Root Directory; leave the Root Directory field blank or set it to `.`.

- **Web Service Build Command:** `pip install -r backend/requirements.txt`
- **Web Service Start Command:** `cd backend && gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --access-logfile - --error-logfile -`
- **Background Worker Build Command:** `pip install -r backend/requirements.txt`
- **Background Worker Start Command:** `cd backend && python manage.py run_news_scheduler`

Attach a persistent disk to the **Web Service** with mount path `/var/data`. Set `NEWS_CACHE_PATH=/var/data/news-cache.json` on the web service. The Django web service alone reads and writes this cache; the worker calls its HTTPS refresh API and must not receive a separate cache path or disk.

Set these Web Service environment variables in Render:

- `DJANGO_SECRET_KEY`: a newly generated private Django secret.
- `DJANGO_DEBUG=false`
- `DJANGO_ALLOWED_HOSTS`: the actual Render web-service hostname, without scheme or path (for example, the hostname shown in that service's Render dashboard).
- `CORS_ALLOWED_ORIGINS=https://nleta-vt-news.vercel.app`
- `CSRF_TRUSTED_ORIGINS=https://nleta-vt-news.vercel.app`
- `NEWS_SCHEDULER_TOKEN`: a newly generated private token.
- `NEWS_CACHE_PATH=/var/data/news-cache.json`

Set these Background Worker environment variables:

- `DJANGO_SECRET_KEY`: a private Django secret (it can be the web service's value).
- `DJANGO_DEBUG=false`
- `NEWS_SCHEDULER_TOKEN`: the exact same private token configured on the Web Service.
- `NEWS_API_REFRESH_URL`: `https://<actual-render-web-service-hostname>/api/news/refresh/`

The worker requires HTTPS and a configured token outside development. It retries transient request failures, uses a 300-second HTTP timeout, reports status without logging response bodies or credentials, and schedules cycles at the existing 120-second cadence. The refresh API validates the token independently of the worker's IP address. Do not configure the worker with `NEWS_CACHE_PATH`; cache updates happen only inside the web service.

The frontend already reads `VITE_API_BASE_URL` in `frontend/src/services/newsApi.js`. To connect the deployed Vercel frontend, configure this Vercel build environment variable as `https://<actual-render-web-service-hostname>/api/news/`, then redeploy the frontend yourself. No Render hostname is assumed here, and deployment or live connectivity has not been performed or verified.

For local development, the cache defaults to `backend/.cache/news-cache.json`. Production mode requires `DJANGO_DEBUG=false`, a `DJANGO_SECRET_KEY`, the scheduler token, and an HTTPS non-loopback `NEWS_API_REFRESH_URL` on the worker. Production CORS is restricted to `https://nleta-vt-news.vercel.app`; local origins are enabled only in development. Never commit secrets.

Run backend tests from `backend/`:

```powershell
python manage.py test news.tests
```

Run the frontend production build from `frontend/`:

```powershell
npm run build
```
