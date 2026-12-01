from dataclasses import dataclass
import os

from news.services.discovery import YOUTUBE_SEARCH_INTERVAL_SECONDS

@dataclass(frozen=True)
class Source:
    name: str
    domain: str
    feed_url: str = ""
    method: str = "unverified"
    minimum_interval: int = 300
    note: str = ""
    initial_status: str = "not_yet_verified"
    api_account_id: str = ""
    query_scope: str = ""


# All 15 approved original candidates are preserved, alongside verified global VT publications,
# safety authorities, manufacturers, transit operators and infrastructure newsrooms.
# Only verified, operational endpoints are polled. Candidate notes record manual checks, not collector attempts.
_meta_version = os.environ.get("META_GRAPH_API_VERSION", "").strip()
_meta_token = os.environ.get("META_ACCESS_TOKEN", "").strip()
_facebook_page_id = os.environ.get("META_FACEBOOK_PAGE_ID", "").strip()
_instagram_user_id = os.environ.get("META_INSTAGRAM_USER_ID", "").strip()

_facebook_configured = bool(_meta_version and _meta_token and _facebook_page_id)
_instagram_configured = bool(_meta_version and _meta_token and _instagram_user_id)
_instagram_hashtags = tuple(dict.fromkeys(
    tag.strip().lstrip("#").lower()
    for tag in os.environ.get(
        "META_INSTAGRAM_HASHTAGS",
        "elevator,escalator,travelator,movingwalkway,constructionhoist",
    ).split(",")
    if tag.strip()
))[:30]
_instagram_public_configured = bool(
    _instagram_configured
    and os.environ.get("META_INSTAGRAM_PUBLIC_CONTENT_ACCESS", "").strip().lower() == "true"
    and _instagram_hashtags
)
_facebook_public_page_ids = tuple(
    page_id.strip()
    for page_id in os.environ.get("META_FACEBOOK_PUBLIC_PAGE_IDS", "").split(",")
    if page_id.strip()
)
_facebook_public_configured = bool(
    _meta_version
    and _meta_token
    and _facebook_public_page_ids
    and os.environ.get("META_FACEBOOK_PUBLIC_CONTENT_ACCESS", "").strip().lower() == "true"
)
_facebook_keyword_discovery_configured = bool(
    _meta_version
    and _meta_token
    and os.environ.get("META_FACEBOOK_PUBLIC_CONTENT_ACCESS", "").strip().lower() == "true"
)

SOURCES = (
    # --- Active Verified Industry Publications & Safety Feeds ---
    Source(
        "Elevator World - Global News",
        "elevatorworld.com",
        "https://elevatorworld.com/news/",
        "elevatorworld_html",
        300,
        "Official global vertical transportation newsroom. Returns structured article cards with verified publication dates, original headlines and direct article URLs.",
    ),
    Source(
        "Elevator World India",
        "elevatorworld.com",
        "https://elevatorworld.com/india/",
        "elevatorworld_html",
        300,
        "Official Elevator World India edition. Returns verified India-specific project reports, safety standards analyses and OEM updates.",
    ),
    Source(
        "U.S. CPSC Recalls",
        "cpsc.gov",
        "https://www.saferproducts.gov/RestWebServices/Recall?format=json&RecallTitle=elevator",
        "cpsc_json",
        3600,
        "Official public safety recall JSON endpoint on SaferProducts.gov. Returns verified residential elevator and component recall notices with canonical cpsc.gov notice URLs.",
    ),
    Source(
        "LEIA",
        "leia.co.uk",
        "https://www.leia.co.uk/feed/",
        "rss",
        3600,
        "Official RSS feed of the Lift and Escalator Industry Association. Returns valid RSS 2.0 XML with dated British and international lift standards, testing guidelines and industry news.",
    ),
    Source(
        "GDELT Global and India News Search",
        "api.gdeltproject.org",
        "https://api.gdeltproject.org/api/v2/doc/doc",
        "gdelt_doc",
        300,
        "Cycles targeted global and India searches per equipment group, plus fatal/rescue/injury searches across 34 country scopes, over GDELT's monitored multilingual coverage. Paginates result pages and runs resumable three-month historical recovery; results remain subject to GDELT coverage and availability.",
        query_scope="rotating",
    ),
    Source(
        "Google News - India VT",
        "news.google.com",
        note="Endpoint returns HTTP 200, but its RSS notice limits use to personal, non-commercial feed readers. Not polled until the operator verifies that internal research use is permitted or obtains permission/licensed access.",
        initial_status="unsupported",
    ),
    Source(
        "Google News - Global VT",
        "news.google.com",
        note="Endpoint returns HTTP 200, but its RSS notice limits use to personal, non-commercial feed readers. Not polled until the operator verifies that internal research use is permitted or obtains permission/licensed access.",
        initial_status="unsupported",
    ),
    Source(
        "Google News - UK VT",
        "news.google.com",
        note="Endpoint returns HTTP 200, but its RSS notice limits use to personal, non-commercial feed readers. Not polled until the operator verifies that internal research use is permitted or obtains permission/licensed access.",
        initial_status="unsupported",
    ),
    Source(
        "UK HSE Press",
        "hse.gov.uk",
        "https://press.hse.gov.uk/feed/",
        "rss",
        3600,
        "Official RSS feed of the Health and Safety Executive. Returns valid RSS 2.0 XML with industrial safety enforcement notices and workplace safety updates.",
    ),
    Source(
        "The Indian Express",
        "indianexpress.com",
        "https://indianexpress.com/feed/",
        "rss",
        3600,
        "Official RSS feed returned valid RSS 2.0 XML; robots.txt allows general crawling. General news feed checked for elevator, lift and escalator reporting.",
    ),
    Source(
        "The Indian Express - Ahmedabad",
        "indianexpress.com",
        "https://indianexpress.com/section/cities/ahmedabad/feed/",
        "rss",
        3600,
        "Official Ahmedabad city RSS feed returned current RSS 2.0 XML with publication dates and original article URLs. Adds Gujarat-local discovery alongside the national feed; no article content is copied from the feed.",
    ),
    Source(
        "The Hindu",
        "thehindu.com",
        "https://www.thehindu.com/feeder/default.rss",
        "rss",
        3600,
        "Official RSS feed returned valid RSS 2.0 XML; robots.txt allows access. General national feed checked for VT and transit infrastructure stories.",
    ),
    Source(
        "The Hindu - Chennai",
        "thehindu.com",
        "https://www.thehindu.com/news/cities/chennai/feeder/default.rss",
        "rss",
        3600,
        "Official Chennai section RSS feed. Polled for city transit, metro walkalator and municipal elevator infrastructure reporting.",
    ),
    Source(
        "Hindustan Times",
        "hindustantimes.com",
        "https://www.hindustantimes.com/feeds/rss/india-news/rssfeed.xml",
        "rss",
        3600,
        "Official national RSS feed returned valid RSS 2.0 XML; robots.txt allows the feed path. Polled for domestic infrastructure and safety incidents.",
    ),
    Source(
        "NDTV",
        "ndtv.com",
        "https://feeds.feedburner.com/ndtvnews-india-news",
        "rss",
        3600,
        "Officially branded NDTV India news RSS feed. Returns valid RSS 2.0 XML; monitored for national transit and safety coverage.",
    ),
    Source(
        "News18 India News Sitemap",
        "news18.com",
        "https://www.news18.com/commonfeeds/v1/eng/sitemap/google-news.xml",
        "news_sitemap",
        900,
        "Public Google News sitemap listed by News18 robots.txt. Collects headline, publication date, publisher and original URL metadata only.",
    ),
    Source(
        "India Today News Sitemap",
        "indiatoday.in",
        "https://www.indiatoday.in/news-it-sitemap.xml",
        "news_sitemap",
        900,
        "Public news sitemap listed by India Today robots.txt. Collects headline, publication date, publisher and original URL metadata only.",
    ),
    Source(
        "India TV News Sitemap",
        "indiatvnews.com",
        "https://www.indiatvnews.com/news-sitemap.xml",
        "news_sitemap",
        900,
        "Public news sitemap listed by India TV robots.txt. Collects headline, publication date, publisher and original URL metadata only.",
    ),
    Source(
        "Hindustan Times News Sitemap",
        "hindustantimes.com",
        "https://www.hindustantimes.com/sitemap/news.xml",
        "news_sitemap",
        900,
        "Public news sitemap listed by Hindustan Times robots.txt. Collects headline, publication date, publisher and original URL metadata only.",
    ),
    Source(
        "Gujarat Samachar News Sitemap",
        "gujaratsamachar.com",
        "https://www.gujaratsamachar.com/news-sitemap.xml",
        "news_sitemap",
        900,
        "Public news sitemap linked from the publisher's robots-listed sitemap index. Collects only headline, publication date, publisher and original URL metadata.",
    ),
    Source(
        "New Indian Express News Sitemap",
        "newindianexpress.com",
        "https://www.newindianexpress.com/news_sitemap.xml",
        "news_sitemap",
        900,
        "Public news sitemap listed by the publisher's robots.txt. Collects only headline, publication date, publisher and original URL metadata.",
    ),
    Source(
        "News9 Live News Sitemap",
        "news9live.com",
        "https://www.news9live.com/news-sitemap.xml",
        "news_sitemap",
        900,
        "Public news sitemap listed by the publisher's robots.txt. Collects only headline, publication date, publisher and original URL metadata.",
    ),
    Source(
        "ABP Live Google News Sitemap",
        "abplive.com",
        "https://www.abplive.com/google-news-sitemap.xml",
        "news_sitemap",
        900,
        "Public Google News sitemap listed by ABP Live robots.txt. Collects headline, publication date, publisher and original URL metadata only.",
    ),
    Source(
        "Amar Ujala News Sitemap",
        "amarujala.com",
        "https://www.amarujala.com/sitemap-news-v1.xml",
        "news_sitemap",
        900,
        "Public news sitemap listed by Amar Ujala robots.txt. Collects headline, publication date, publisher and original URL metadata only.",
    ),
    Source(
        "Dainik Jagran News Sitemap",
        "jagran.com",
        "https://www.jagran.com/news-sitemap.xml",
        "news_sitemap",
        900,
        "Public news sitemap listed by Jagran robots.txt. Collects headline, publication date, publisher and original URL metadata only.",
    ),
    Source(
        "Patrika Google News Sitemap",
        "patrika.com",
        "https://www.patrika.com/google-news-sitemap-v1.xml",
        "news_sitemap",
        900,
        "Public Google News sitemap listed by Patrika robots.txt. Collects headline, publication date, publisher and original URL metadata only.",
    ),
    Source(
        "Jansatta News Sitemap",
        "jansatta.com",
        "https://www.jansatta.com/news-sitemap.xml",
        "news_sitemap",
        900,
        "Public news sitemap listed by Jansatta robots.txt. Collects headline, publication date, publisher and original URL metadata only.",
    ),
    Source(
        "Aaj Tak News Sitemap",
        "aajtak.in",
        "https://www.aajtak.in/rssfeeds/news-sitemap.xml",
        "news_sitemap",
        900,
        "Public news sitemap listed by Aaj Tak robots.txt. Collects headline, publication date, publisher and original URL metadata only.",
    ),
    Source(
        "Deccan Herald News Sitemap",
        "deccanherald.com",
        "https://www.deccanherald.com/news_sitemap.xml",
        "news_sitemap",
        900,
        "Public news sitemap listed by Deccan Herald robots.txt. Collects headline, publication date, publisher and original URL metadata only.",
    ),
    Source(
        "Facebook - Authorized Page",
        "graph.facebook.com",
        f"https://graph.facebook.com/{_meta_version}"
        if _facebook_configured else "",
        "facebook_graph" if _facebook_configured else "authorized_social_api",
        1800,
        "Uses the official Meta Graph API to collect paginated posts and videos from the explicitly configured Page. Requires META_GRAPH_API_VERSION, META_ACCESS_TOKEN and META_FACEBOOK_PAGE_ID.",
        "not_yet_verified" if _facebook_configured else "credentials_required",
        _facebook_page_id,
    ),
    Source(
        "Instagram - Authorized Professional Account",
        "graph.facebook.com",
        f"https://graph.facebook.com/{_meta_version}/{_instagram_user_id}/media?fields=id,caption,media_type,media_url,permalink,timestamp,thumbnail_url&limit=100"
        if _instagram_configured else "",
        "instagram_graph" if _instagram_configured else "authorized_social_api",
        1800,
        "Uses the official Meta Graph API only for an authorized professional Instagram account. Requires META_GRAPH_API_VERSION, META_ACCESS_TOKEN and META_INSTAGRAM_USER_ID; public arbitrary-account discovery is not available through this adapter.",
        "not_yet_verified" if _instagram_configured else "credentials_required",
        _instagram_user_id,
    ),
    Source(
        "Instagram - Approved Public Hashtag Search",
        "graph.facebook.com",
        f"https://graph.facebook.com/{_meta_version}"
        if _instagram_public_configured else "",
        "instagram_hashtag_graph" if _instagram_public_configured else "authorized_social_api",
        1800,
        "Official Instagram Hashtag Search API for public tagged media with Graph API cursor pagination. Requires META_GRAPH_API_VERSION, META_ACCESS_TOKEN, META_INSTAGRAM_USER_ID, META_INSTAGRAM_PUBLIC_CONTENT_ACCESS=true, App Review approval for Instagram Public Content Access and instagram_basic. The default five equipment hashtags stay below Meta's 30 unique hashtag queries per rolling seven days.",
        "not_yet_verified" if _instagram_public_configured else "credentials_required",
        _instagram_user_id,
    ),
    Source(
        "Facebook - Approved Public Pages",
        "graph.facebook.com",
        f"https://graph.facebook.com/{_meta_version}"
        if _facebook_public_configured else "",
        "facebook_public_pages" if _facebook_public_configured else "authorized_social_api",
        1800,
        "Official Graph API access to paginated public posts and videos from explicitly configured Page IDs. Requires META_GRAPH_API_VERSION, META_ACCESS_TOKEN, META_FACEBOOK_PUBLIC_PAGE_IDS, business verification, and App Review approval for Page Public Content Access. This does not search Facebook users or groups.",
        "not_yet_verified" if _facebook_public_configured else "credentials_required",
    ),
    Source(
        "Facebook - Keyword Page Discovery",
        "graph.facebook.com",
        f"https://graph.facebook.com/{_meta_version}"
        if _facebook_keyword_discovery_configured else "",
        "facebook_keyword_discovery" if _facebook_keyword_discovery_configured else "authorized_social_api",
        1800,
        "Uses Meta's official Page Search API to discover independent Pages for rotating equipment/incident keyword queries, then checks only returned public Page videos/posts. Requires Page Public Content Access, successful Meta App Review and the applicable system-user token; the environment flag enables a probe but does not establish approval. Page Search discovers Pages, not all Facebook posts or profiles.",
        "not_yet_verified" if _facebook_keyword_discovery_configured else "credentials_required",
    ),
    Source(
        "X / Twitter - Official API",
        "api.x.com",
        note="No X API collector or developer credentials are configured. Public search requires authorized X API access; no web scraping or login bypass is used.",
        initial_status="credentials_required",
    ),
    Source(
        "LinkedIn - Official Posts API",
        "api.linkedin.com",
        note="No LinkedIn API collector or approved OAuth application is configured. Posts access is permission-gated; no web scraping or login bypass is used.",
        initial_status="credentials_required",
    ),
    Source(
        "YouTube Data API - Global VT Search",
        "youtube.com",
        "https://www.googleapis.com/youtube/v3/search"
        if os.environ.get("YOUTUBE_DATA_API_KEY", "").strip() else "",
        "youtube_data_api",
        YOUTUBE_SEARCH_INTERVAL_SECONDS,
        "Official YouTube Data API video search; preserves the existing 325 equipment/incident/region-language combinations and adds 10 daily Surat/Gujarat priority searches. One search.list page runs at a time; the priority queue gets at most 10 scheduled calls, fresh base searches get the remaining 80, and older pagination is deferred rather than blocking fresh searches. Requires YOUTUBE_DATA_API_KEY. Persistent cross-process locking enforces a 960-second interval, a 90-call scheduled-search budget, a 10-call pagination reserve, and a 100-call hard cap per Pacific Time quota day; estimated full query rotation is about 4.1 days.",
        "not_yet_verified" if os.environ.get("YOUTUBE_DATA_API_KEY", "").strip() else "credentials_required",
        query_scope="global",
    ),

    # --- Original 15 Candidates Preserved & Documented ---
    Source("Elevator World Daily News", "elevatorworld.com", note="Publisher's exact daily-news endpoint was not verified as a separate syndication route; existing Elevator World global and India collectors remain preserved.", initial_status="not_yet_verified"),
    Source("LiftInverter India Accident Log", "liftinverter.com", note="No official RSS/sitemap/article API was verified for this requested publisher name.", initial_status="not_yet_verified"),
    Source("Elevator Accident Blog (India)", "elevatoraccidentsblog.com", note="No official publisher route was verified; no content is assumed or fabricated.", initial_status="not_yet_verified"),
    Source("Elevating India", "elevatingindia.com", note="No official RSS/sitemap/public article feed was verified.", initial_status="not_yet_verified"),
    Source("Infrastructure Today", "infrastructuretoday.co.in", note="Requested publisher candidate; official machine-readable route remains to be verified.", initial_status="not_yet_verified"),
    Source("Industrial Safety Review", "industrialsafetyreview.com", note="Requested publisher candidate; official RSS/sitemap/API route remains unverified.", initial_status="not_yet_verified"),
    Source("OHS India", "ohsindia.com", note="Requested publisher candidate; official public endpoint remains unverified.", initial_status="not_yet_verified"),
    Source("DNA India", "dnaindia.com", note="Tested RSS route returned HTTP 403; no bypass or alternate route is assumed.", initial_status="blocked"),
    Source("Zee News", "zeenews.india.com", note="Tested national RSS route returned HTTP 403; no alternate route was claimed.", initial_status="blocked"),
    Source("WION", "wionews.com", note="Tested RSS route returned HTTP 403; no bypass or scraping is enabled.", initial_status="blocked"),
    Source("Firstpost", "firstpost.com", note="Tested RSS route returned HTTP 404; no verified feed is enabled.", initial_status="unsupported"),
    Source("Press Trust of India", "ptinews.com", note="Tested route returned HTML rather than parseable RSS/XML; no article syndication route is claimed.", initial_status="unsupported"),
    Source(
        "Elevator World India News",
        "elevatorworld.com",
        note="The public India page and tested WordPress REST routes returned HTTP 403 HTML. The separate Elevator World India HTML collector is active; no workaround is attempted for the restricted REST routes.",
        initial_status="access_restricted",
    ),
    Source("BIS", "bis.gov.in", note="robots.txt returned HTTP 200; sitemap.xml returned XML once and timed out on repeat; /feed/ returned HTTP 404. Sitemap-only discovery is not a dated news feed.", initial_status="unsupported"),
    Source("BIS Standards Portal", "standards.bis.gov.in", note="sitemap.xml returned XML with 62 URLs including /website/news-updates; /feed/ returned HTML, not RSS. Sitemap/page links are not a news feed.", initial_status="unsupported"),
    Source("NLETA", "", note="Candidate domain and permitted news syndication endpoint could not be verified in public DNS registries."),
    Source("UP Lift Inspection Portal", "", note="Candidate official government domain could not be verified in public DNS registries."),
    Source(
        "Times of India",
        "timesofindia.indiatimes.com",
        "https://timesofindia.indiatimes.com/sitemap/today",
        "timesofindia_sitemap",
        3600,
        "Uses the robots-listed Today/Yesterday and monthly News Sitemap indexes for headlines, dates and original article URLs. RSS is not used. At most two robots-allowed article pages per hourly refresh are read transiently for relevance/date metadata; article bodies are not stored or displayed.",
    ),
    Source(
        "Dainik Bhaskar Google News Sitemap",
        "bhaskar.com",
        "https://www.bhaskar.com/sitemaps-v1--sitemap-google-news-1.xml",
        "news_sitemap",
        3600,
        "Uses the first Google News sitemap shard linked from Dainik Bhaskar's public robots.txt sitemap index. Collects headline, publication date, publisher and original URL metadata only; does not fetch article pages.",
    ),
    Source(
        "Livemint",
        "livemint.com",
        "https://www.livemint.com/rss/news",
        "rss",
        3600,
        "Official Livemint RSS news feed (HTTP 200 verified). Collects English-language business and infrastructure news headlines with publication dates. Article-page enrichment enabled for VT incident candidates.",
    ),
    Source(
        "Business Standard RSS",
        "business-standard.com",
        "https://www.business-standard.com/rss/home_page_top_stories.rss",
        "rss",
        900,
        "Official Business Standard RSS feed verified with HTTP 200 and RSS/XML content. Monitored for genuine lift, elevator, escalator, transit and infrastructure stories with bounded article-page enrichment.",
    ),
    Source(
        "OneIndia News RSS",
        "oneindia.com",
        "https://www.oneindia.com/rss/news-fb.xml",
        "rss",
        900,
        "Official OneIndia RSS XML route verified with HTTP 200. Monitored for India, city, safety and infrastructure incidents with bounded article-page extraction.",
    ),
    Source(
        "Republic World India RSS",
        "republicworld.com",
        "https://www.republicworld.com/rss/india.xml",
        "rss",
        900,
        "Official Republic World India RSS/XML route verified with HTTP 200. Monitored for lift, elevator, escalator, hoist and transport incident reporting.",
    ),
    Source(
        "News18 India RSS",
        "news18.com",
        "https://www.news18.com/commonfeeds/v1/eng/rss/india.xml",
        "rss",
        900,
        "Official News18 India RSS/XML route verified with HTTP 200. Monitored for national lift, elevator, escalator, hoist and incident reports.",
    ),
    Source(
        "Sakshi Telugu RSS",
        "sakshi.com",
        "https://www.sakshi.com/rss.xml",
        "rss",
        900,
        "Official Sakshi Telugu RSS/XML route verified with HTTP 200. Monitored for regional lift, elevator, escalator and accident reporting.",
    ),
    Source(
        "Mathrubhumi RSS",
        "mathrubhumi.com",
        "https://www.mathrubhumi.com/rss",
        "rss",
        900,
        "Official Mathrubhumi RSS/XML route verified with HTTP 200. Monitored for Malayalam lift, elevator, escalator and safety incidents.",
    ),
    Source("Otis", "otis.com", note="Tested newsroom, robots.txt, sitemap and feed routes returned HTTP 403 HTML. Automated access is restricted; no workaround or adapter.", initial_status="access_restricted"),
    Source("KONE India", "kone.in", note="Official sitemap returned XML listing the India newsroom; tested news route and /feed/ returned HTTP 404. Sitemap links alone do not provide a dated feed.", initial_status="unsupported"),
    Source("Schindler India", "schindler.in", note="Tested media route returned HTTP 403 HTML; sitemap and feed paths returned HTTP 404. No public RSS/Atom route verified.", initial_status="access_restricted"),
    Source("TK Elevator India", "tkelevator.com", note="Tested India news path returned HTML redirecting to a global 404 page; common sitemap/feed paths returned HTML, not machine-readable feeds.", initial_status="unsupported"),

    # --- Transit & Metro Rail Authorities ---
    Source("Delhi Metro Rail Corporation", "delhimetrorail.com", note="Press-release listing returned HTTP 200 HTML; sitemap and feed routes returned HTML, not XML/RSS. Releases are PDF attachments without a dated feed.", initial_status="unsupported"),
    Source("Chennai Metro Rail Limited", "chennaimetrorail.org", note="Press-release page returned HTTP 200; /feed/ returned RSS but its 10 sampled entries were utility/terms pages, not a useful press-news stream.", initial_status="unsupported"),
    Source("Mumbai Metro Rail Corporation Limited", "mmrcl.com", note="Press-release page returned HTTP 200; tested feed and sitemap routes returned HTML rather than machine-readable data. Releases are document links.", initial_status="unsupported"),
    Source("Bengaluru Metro Rail Corporation", "english.bmrc.co.in", note="Tested press-release, robots.txt, sitemap and feed paths returned HTTP 404. No public machine-readable route verified.", initial_status="unsupported"),
    Source("Maha Metro", "mahametro.org", note="sitemap.xml returned XML; tested press-release and feed routes returned HTTP 404. Sitemap is URL discovery only, not a news feed.", initial_status="unsupported"),
    Source("Kochi Metro Rail Limited", "kochimetro.org", note="Current site/news, robots, sitemap and feed checks timed out; a prior news-route check returned HTTP 403. No public route currently verified.", initial_status="temporarily_unavailable"),
    Source(
        "MTA Elevator & Escalator Status",
        "mta.info",
        note="Tested robots, sitemap and feed probes returned HTTP 403 HTML. The service is equipment telemetry/outage status, not dated journalism; excluded from the news cache.",
        initial_status="access_restricted",
    ),
    Source("Transport for London", "tfl.gov.uk", note="Press-release listing returned HTTP 200 HTML and sitemap returned XML; tested /feed/ returned HTTP 404. Use manual links; no RSS adapter verified.", initial_status="unsupported"),
    Source("Singapore SMRT", "smrt.com.sg", note="sitemap returned XML; /feed/ returned HTTP 404. Lift/escalator material is operational alerts rather than dated editorial news.", initial_status="unsupported"),

    # --- Aviation & Airport Authorities ---
    Source("Airports Authority of India", "aai.aero", note="robots.txt returned HTTP 200; sitemap, feed and tested press-release paths returned HTTP 404. No public news feed verified.", initial_status="unsupported"),
    Source("BLR Airport", "bengaluruairport.com", note="sitemap.xml returned XML with media/news-press-release URLs; tested /media/ returned HTTP 404. Sitemap is link discovery only; extraction/terms are not cleared.", initial_status="unsupported"),
    Source("GMR Group", "gmrgroup.in", note="Site, robots.txt, sitemap and feed probes returned HTTP 503 HTML. No endpoint available to configure.", initial_status="temporarily_unavailable"),

    # --- Government Safety & Regulatory Authorities ---
    Source("U.S. OSHA", "osha.gov", note="Tested robots, sitemap and feed probes returned HTTP 403; a specific news RSS route returned HTTP 404. Automated route not verified; no bypass.", initial_status="access_restricted"),
    Source("Safe Work Australia", "safeworkaustralia.gov.au", note="Current robots, sitemap and feed requests timed out. Registry material is primarily statutory safety guidance; no current news feed verified.", initial_status="temporarily_unavailable"),
    Source("EMSD Hong Kong", "emsd.gov.hk", note="Tested robots, sitemap and feed routes returned HTTP 404. No public press/news syndication endpoint verified.", initial_status="unsupported"),
    Source("BCA Singapore", "bca.gov.sg", note="robots.txt returned HTTP 200; sitemap and feed routes returned HTML, not machine-readable XML/RSS. Regulatory circulars have no verified news feed.", initial_status="unsupported"),
    Source("NYC Department of Buildings", "nyc.gov", note="Sitemap returned XML; feed returned HTTP 490. Sitemap/page links can identify notices, but no dated RSS route is available.", initial_status="unsupported"),
    Source("Chicago Department of Buildings", "chicago.gov", note="Tested robots, sitemap and feed paths returned HTTP 404. No public route verified.", initial_status="unsupported"),
    Source("California DOSH Elevator Unit", "dir.ca.gov", note="robots.txt returned HTTP 200; sitemap and feed returned HTTP 404. Safety orders and permits have no verified syndication feed.", initial_status="unsupported"),
    Source("Transport Canada", "tc.canada.ca", note="robots.txt and sitemap returned HTTP 200/XML; feed timed out. Sitemap/document discovery is not a lift-news feed.", initial_status="unsupported"),

    # --- Global Elevator & Component Manufacturers ---
    Source("KONE Global", "kone.com", note="robots.txt returned HTTP 200; tested sitemap was HTML, not XML, and feed returned HTTP 404. No machine-readable newsroom route verified.", initial_status="unsupported"),
    Source("Schindler Global", "schindler.com", note="robots.txt returned HTTP 200; tested sitemap and feed paths returned HTTP 404. No RSS/Atom route verified.", initial_status="unsupported"),
    Source("Mitsubishi Electric Building Solutions", "mitsubishielectric.com", note="robots.txt returned HTTP 200; tested sitemap and feed paths returned HTTP 404. No public syndication route verified.", initial_status="unsupported"),
    Source("Hitachi Building Systems", "hitachi.com", note="www.hitachi.com returned HTTP 200 HTML and robots.txt returned HTTP 200; sitemap and feed returned HTTP 404. No lift-specific machine-readable route verified.", initial_status="unsupported"),
    Source("Fujitec", "fujitec.com", note="sitemap.xml returned XML and includes investor/news URLs; /feed returned RSS with zero items. No usable feed at verification time.", initial_status="unsupported"),
    Source("Hyundai Elevator", "hyundaielevator.co.kr", note="Root returned HTTP 200 HTML; robots, sitemap and feed routes returned HTML rather than machine-readable endpoints.", initial_status="unsupported"),
    Source("Wittur Group", "wittur.com", note="robots.txt returned HTTP 200; tested sitemap and feed paths returned HTTP 404. No syndication route verified.", initial_status="unsupported"),

    # --- Industry Trade Associations & Standards Bodies ---
    Source("NAEC", "naec.org", note="robots.txt and sitemap returned HTTP 200/XML; feed returned HTTP 404. Registry records member bulletins as authenticated; use only public sitemap for editorial link discovery.", initial_status="unsupported"),
    Source("European Lift Association", "ela-eeig.eu", note="Both tested bare and www hosts failed to connect. No current public endpoint verified.", initial_status="temporarily_unavailable"),
    Source("VDMA Lifts and Escalators", "vdma.org", note="robots.txt and sitemap returned HTTP 200/XML; feed returned HTTP 404. Registry records relevant material as member-only; no member access or feed adapter.", initial_status="unsupported"),
    Source("IAEC", "iaec.org", note="robots, sitemap and feed probes returned HTTP 406 HTML. No permitted machine-readable route verified.", initial_status="access_restricted"),
    Source("ASME Standards", "asme.org", note="robots.txt and sitemap returned HTTP 200/XML; /feed/ returned HTML, not RSS. No news syndication feed verified.", initial_status="unsupported"),
    Source("ISO TC 178", "iso.org", note="Tested robots, sitemap and feed probes returned HTTP 403 HTML. No workaround or public feed verified.", initial_status="access_restricted"),

    # --- Trade Publications & Infrastructure Media ---
    Source("Lift Journal", "lift-journal.com", note="sitemap returned XML with 1,506 URLs including news pages; /feed/ returned HTTP 404. Sitemap discovery is not a syndicated article feed; terms for automated extraction remain unverified.", initial_status="unsupported"),
    Source("Elevatori Magazine", "elevatori-magazine.com", note="Root, robots, sitemap and feed requests failed to connect. No current endpoint verified.", initial_status="temporarily_unavailable"),
    Source("Subir & Bajar", "subirybajar.com", note="Root, robots, sitemap and feed requests failed to connect. No current endpoint verified.", initial_status="temporarily_unavailable"),
    Source("Lift and Hoist International", "liftandhoist.com", note="/feed/ redirected to www.int-liftandhoist.com/feed/ and returned XML with zero RSS items. No usable feed at verification time.", initial_status="unsupported"),
    Source("ET Infra", "infra.economictimes.indiatimes.com", note="robots.txt returned HTTP 200 and disallows search paths; feed returned HTTP 403 and sitemap HTTP 404. Do not scrape disallowed paths.", initial_status="access_restricted"),
    Source("Construction World", "constructionworld.in", note="sitemap returned XML; /feed/ returned RSS with zero items. No useful feed at verification time.", initial_status="unsupported"),
    Source(
        "Business Standard",
        "business-standard.com",
        "https://www.business-standard.com/sitemap/news-sitemap.xml",
        "news_sitemap",
        900,
        "Public news sitemap explicitly listed in robots.txt. Collects headline, publication date, publisher and original URL metadata only; article-page extraction is not enabled.",
    ),
)
