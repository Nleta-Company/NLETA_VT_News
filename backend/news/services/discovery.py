import json
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


EQUIPMENT_GROUPS = {
    "lift_elevator": (
        "elevator", "elevators", "lift", "lifts", "elevator shaft", "lift shaft",
        "elevator installation", "lift installation", "ascenseur", "ascensor",
        "aufzug", "лифт", "مصعد", "लिफ्ट", "エレベーター", "엘리베이터", "电梯",
    ),
    "escalator": (
        "escalator", "escalators", "escalator steps", "escalator entrapment",
        "escalier mécanique", "escalera mecánica", "rolltreppe", "эскалатор",
        "سلم كهربائي", "एस्केलेटर", "エスカレーター", "에스컬레이터", "扶梯",
    ),
    "travelator": (
        "travelator", "travelators", "walkalator", "walkalators",
    ),
    "moving_walk": (
        "moving walkway", "moving walk", "moving walks", "moving walkways",
        "tapis roulant", "cinta transportadora peatonal", "動く歩道", "自动人行道",
    ),
    "construction_hoist": (
        "construction hoist", "builder's hoist", "builders hoist",
        "personnel hoist", "material hoist", "construction lift",
        "Bauaufzug", "elevador de obra", "hoist de construcción",
    ),
}

INCIDENT_GROUPS = {
    "fatal": (
        "fatal", "fatality", "death", "died", "dies", "dead", "killed",
        "succumbed", "electrocution", "electrocuted", "electric shock",
        "shock death", "murió", "falleció", "morreu", "décès", "gestorben",
        "погиб", "умер", "मौत", "मृत्यु", "وفاة", "死亡", "사망",
    ),
    "trapped_rescue": (
        "trapped", "stuck", "stranded", "entrapped", "entrapment", "rescued",
        "rescue operation", "freed", "evacuated", "locked inside", "atrapado",
        "bloqué", "eingeschlossen", "застрял", "फंसे", "被困", "갇혔",
    ),
    "injuries": (
        "injured", "injury", "hurt", "hospitalized", "critical condition",
        "crushed", "caught", "fell", "fall", "fracture", "burned", "wounded",
        "herido", "lesionado", "verletzt", "травмирован", "घायल", "負傷",
        "受伤", "부상", "أصيب",
    ),
    "other_accident": (
        "accident", "malfunction", "breakdown", "failure", "collapse",
        "mechanical failure", "fell", "fall", "crushed", "caught",
        "accidente", "unfall", "авария", "事故", "故障", "حادث",
    ),
}

INCIDENT_PRIORITY = ("fatal", "injuries", "trapped_rescue", "other_accident")
COUNTRY_CODES = (
    "US", "CA", "GB", "IE", "FR", "DE", "ES", "IT", "NL", "SE",
    "AE", "SA", "QA", "KW", "CN", "JP", "KR", "SG", "AU", "NZ",
    "ZA", "NG", "BR", "AR", "MX", "KE", "EG", "PK", "BD", "ID",
    "TH", "MY", "PH", "VN",
)
GDELT_PAGE_SIZE = 250
GDELT_QUERY_MAX_BYTES = 240
GDELT_QUERY_BATCH_SIZE = 1
GDELT_MAX_PAGES_PER_REFRESH = 1
GDELT_REQUEST_TIMEOUT = (45, 45)
GDELT_TIMEOUT_RETRIES = 1
GDELT_RETRY_BACKOFF_SECONDS = 2
YOUTUBE_DAILY_REQUEST_BUDGET = 100
YOUTUBE_DAILY_SCHEDULED_BUDGET = 90
YOUTUBE_DAILY_PAGINATION_RESERVE = 10
YOUTUBE_DAILY_PRIORITY_SEARCH_BUDGET = 10
YOUTUBE_SEARCH_INTERVAL_SECONDS = 960
YOUTUBE_LEGACY_DAILY_REQUEST_BUDGET = 80
FACEBOOK_SEARCH_RESULT_LIMIT = 10
FACEBOOK_SEARCH_PAGES_PER_QUERY = 3
FACEBOOK_DISCOVERED_PAGES_PER_REFRESH = 5

FACEBOOK_EQUIPMENT_SEARCH_TERMS = {
    "lift_elevator": ("elevator", "lift", "elevator shaft", "lift shaft"),
    "escalator": ("escalator", "escalator entrapment"),
    "travelator": ("travelator", "walkalator"),
    "moving_walk": ("moving walkway", "moving walk"),
    "construction_hoist": (
        "construction hoist", "builder hoist", "material hoist", "personnel hoist",
    ),
}
FACEBOOK_INCIDENT_SEARCH_TERMS = {
    "fatal": ("fatal", "death", "killed", "electrocuted"),
    "trapped_rescue": ("trapped", "entrapment", "rescue", "stuck"),
    "injuries": ("injured", "injury", "hospitalized"),
    "other_accident": ("accident", "failure", "malfunction", "collapse"),
    "industry_news": ("installation", "maintenance", "inspection", "modernization"),
}
FACEBOOK_SEARCH_PLAN = tuple(
    {
        "equipment_group": equipment_group,
        "equipment_term": equipment_term,
        "incident_type": incident_type,
        "incident_term": incident_term,
        "query": f"{equipment_term} {incident_term}",
    }
    for equipment_group, equipment_terms in FACEBOOK_EQUIPMENT_SEARCH_TERMS.items()
    for equipment_term in equipment_terms
    for incident_type, incident_terms in FACEBOOK_INCIDENT_SEARCH_TERMS.items()
    for incident_term in incident_terms
)

YOUTUBE_EQUIPMENT_TERMS = {
    "lift_elevator": (
        "elevator", "lift", "elevator shaft", "lift shaft",
        "ascensor", "ascenseur", "aufzug", "مصعد", "लिफ्ट", "電梯", "エレベーター",
    ),
    "escalator": (
        "escalator", "escalator steps", "escalera mecánica", "escalier mécanique",
        "Rolltreppe", "扶梯",
    ),
    "travelator": (
        "travelator", "walkalator", "tapis roulant", "moving walkway",
    ),
    "moving_walk": (
        "moving walkway", "moving walk", "動く歩道", "自动人行道",
    ),
    "construction_hoist": (
        "construction hoist", "builder hoist", "material hoist", "personnel hoist",
        "Bauaufzug", "elevador de obra",
    ),
}
YOUTUBE_INCIDENT_TERMS = {
    "fatal": (
        "died", "killed", "fatal", "electrocuted", "fell", "collapse",
        "死亡", "사망", "मौत",
    ),
    "trapped_rescue": (
        "trapped", "stuck", "rescued", "rescue", "entrapment", "caught",
        "被困", "बचाया",
    ),
    "injuries": (
        "injured", "injury", "hurt", "crushed", "fall", "hospitalized",
        "受伤", "घायल",
    ),
    "other_accident": (
        "accident", "malfunction", "mechanical failure", "cable failure",
        "door failure", "sudden stop", "collapse", "事故", "दुर्घटना",
    ),
    "industry_news": (
        "installation", "maintenance", "inspection", "safety",
        "modernisation", "project", "安装", "स्थापना",
    ),
}

YOUTUBE_REGION_LANGUAGES = (
    {"region_code": "", "relevance_language": "", "location": ""},
    {"region_code": "IN", "relevance_language": "en", "location": "India"},
    {"region_code": "IN", "relevance_language": "hi", "location": "India"},
    {"region_code": "US", "relevance_language": "en", "location": "United States"},
    {"region_code": "GB", "relevance_language": "en", "location": "United Kingdom"},
    {"region_code": "FR", "relevance_language": "fr", "location": "France"},
    {"region_code": "DE", "relevance_language": "de", "location": "Germany"},
    {"region_code": "ES", "relevance_language": "es", "location": "Spain"},
    {"region_code": "BR", "relevance_language": "pt", "location": "Brazil"},
    {"region_code": "JP", "relevance_language": "ja", "location": "Japan"},
    {"region_code": "KR", "relevance_language": "ko", "location": "South Korea"},
    {"region_code": "AE", "relevance_language": "ar", "location": "United Arab Emirates"},
    {"region_code": "ID", "relevance_language": "id", "location": "Indonesia"},
)


def _youtube_query_clause(terms):
    return "|".join(f'"{term}"' for term in terms)


def _youtube_search_query(equipment_terms, incident_terms, location):
    location_clause = f' "{location}"' if location else ""
    return (
        f"{_youtube_query_clause(equipment_terms)} "
        f"{_youtube_query_clause(incident_terms)}{location_clause}"
    )


YOUTUBE_BASE_SEARCH_PLAN = tuple(
    {
        "equipment_group": equipment_group,
        "incident_type": incident_type,
        "region_code": region["region_code"],
        "relevance_language": region["relevance_language"],
        "query": _youtube_search_query(
            equipment_terms,
            incident_terms,
            region["location"],
        ),
    }
    for region in YOUTUBE_REGION_LANGUAGES
    for incident_type, incident_terms in YOUTUBE_INCIDENT_TERMS.items()
    for equipment_group, equipment_terms in YOUTUBE_EQUIPMENT_TERMS.items()
)

_YOUTUBE_PRIORITY_INCIDENT_TERMS = tuple(dict.fromkeys(
    term
    for incident_type, terms in YOUTUBE_INCIDENT_TERMS.items()
    if incident_type != "industry_news"
    for term in terms
))
YOUTUBE_PRIORITY_SEARCH_PLAN = tuple(
    {
        "equipment_group": equipment_group,
        "incident_type": "priority_incident",
        "region_code": "IN",
        "relevance_language": "en",
        "query": _youtube_search_query(
            equipment_terms,
            _YOUTUBE_PRIORITY_INCIDENT_TERMS,
            location,
        ),
        "priority_location": location,
    }
    for location in ("Surat", "Gujarat")
    for equipment_group, equipment_terms in YOUTUBE_EQUIPMENT_TERMS.items()
)
YOUTUBE_SEARCH_PLAN = YOUTUBE_BASE_SEARCH_PLAN + YOUTUBE_PRIORITY_SEARCH_PLAN


class GdeltArticleRecords(list):
    def __init__(self, records=(), rejected_reasons=None):
        super().__init__(records)
        self.rejected_reasons = rejected_reasons or {}


YOUTUBE_QUERY = YOUTUBE_SEARCH_PLAN[0]["query"]


def _quoted(term):
    if " " in term or "'" in term:
        return f'"{term}"'
    return term


def _group_clause(terms):
    return "(" + " OR ".join(_quoted(term) for term in terms) + ")"


def build_gdelt_query(scope, equipment_group=None, incident_type=None):
    equipment_terms = (
        EQUIPMENT_GROUPS.get(equipment_group, ())
        if equipment_group
        else tuple(term for group in EQUIPMENT_GROUPS.values() for term in group)
    )
    if not equipment_terms:
        raise ValueError(f"Unknown equipment group: {equipment_group}")
    query = _group_clause(equipment_terms)
    if incident_type:
        incident_terms = INCIDENT_GROUPS.get(incident_type, ())
        if not incident_terms:
            raise ValueError(f"Unknown incident type: {incident_type}")
        query = f"{query} {_group_clause(incident_terms)}"
    if scope == "india":
        query = f"sourcecountry:IN {query}"
    elif scope.startswith("country:"):
        country_code = scope.split(":", 1)[1]
        if country_code not in COUNTRY_CODES:
            raise ValueError(f"Unknown GDELT country scope: {scope}")
        query = f"sourcecountry:{country_code} {query}"
    elif scope != "global":
        raise ValueError(f"Unknown GDELT scope: {scope}")
    return query


def build_gdelt_query_parts(scope, equipment_group=None, incident_type=None):
    equipment_terms = (
        tuple(term for group in EQUIPMENT_GROUPS.values() for term in group)
        if equipment_group in {None, "all", "all_equipment"}
        else EQUIPMENT_GROUPS.get(equipment_group, ())
    )
    if not equipment_terms:
        raise ValueError(f"Unknown equipment group: {equipment_group}")
    incident_terms = INCIDENT_GROUPS.get(incident_type, ()) if incident_type else ()
    if incident_type and not incident_terms:
        raise ValueError(f"Unknown incident type: {incident_type}")

    equipment_chunks = [equipment_terms]
    incident_chunks = [tuple(incident_terms)] if incident_terms else [()]
    scope_prefix = ""
    if scope == "india":
        scope_prefix = "sourcecountry:IN "
    elif scope.startswith("country:"):
        country_code = scope.split(":", 1)[1]
        if country_code not in COUNTRY_CODES:
            raise ValueError(f"Unknown GDELT country scope: {scope}")
        scope_prefix = f"sourcecountry:{country_code} "
    elif scope != "global":
        raise ValueError(f"Unknown GDELT scope: {scope}")

    def clause(terms):
        return _group_clause(terms) if terms else ""

    def query_length(equipment, incidents):
        query = scope_prefix + clause(equipment)
        if incidents:
            query += " " + clause(incidents)
        return len(query.encode("utf-8"))

    while True:
        oversized = [
            (query_length(equipment, incidents), equipment_index, incident_index)
            for equipment_index, equipment in enumerate(equipment_chunks)
            for incident_index, incidents in enumerate(incident_chunks)
            if query_length(equipment, incidents) > GDELT_QUERY_MAX_BYTES
        ]
        if not oversized:
            break
        _, equipment_index, incident_index = max(oversized)
        equipment = equipment_chunks[equipment_index]
        incidents = incident_chunks[incident_index]
        equipment_clause_length = len(clause(equipment))
        incident_clause_length = len(clause(incidents))
        if len(equipment) > 1 and (
            len(incidents) <= 1 or equipment_clause_length >= incident_clause_length
        ):
            midpoint = len(equipment) // 2
            equipment_chunks[equipment_index:equipment_index + 1] = [
                equipment[:midpoint],
                equipment[midpoint:],
            ]
        elif len(incidents) > 1:
            midpoint = len(incidents) // 2
            incident_chunks[incident_index:incident_index + 1] = [
                incidents[:midpoint],
                incidents[midpoint:],
            ]
        else:
            raise ValueError(
                f"GDELT query cannot fit within {GDELT_QUERY_MAX_BYTES} UTF-8 bytes."
            )

    return [
        scope_prefix + clause(equipment)
        + (f" {clause(incidents)}" if incidents else "")
        for equipment in equipment_chunks
        for incidents in incident_chunks
    ]


def build_gdelt_search_plan(scopes=("global", "india"), include_industry=True):
    plan = []
    for incident_type in INCIDENT_PRIORITY:
        for equipment_group in EQUIPMENT_GROUPS:
            for scope in scopes:
                plan.append({
                    "scope": scope,
                    "equipment_group": equipment_group,
                    "incident_type": incident_type,
                    "query": build_gdelt_query(scope, equipment_group, incident_type),
                })
    for incident_type in ("fatal", "trapped_rescue", "injuries"):
        for country_code in COUNTRY_CODES:
            scope = f"country:{country_code}"
            plan.append({
                "scope": scope,
                "equipment_group": "all_equipment",
                "incident_type": incident_type,
                "query": build_gdelt_query(scope, incident_type=incident_type),
            })
    if include_industry:
        for equipment_group in EQUIPMENT_GROUPS:
            for scope in scopes:
                plan.append({
                    "scope": scope,
                    "equipment_group": equipment_group,
                    "incident_type": "industry_news",
                    "query": build_gdelt_query(scope, equipment_group),
                })
    return plan


def gdelt_date_windows(start_date, end_date, window_days=30):
    if isinstance(start_date, str):
        start_date = date.fromisoformat(start_date)
    if isinstance(end_date, str):
        end_date = date.fromisoformat(end_date)
    if end_date < start_date:
        raise ValueError("end_date must not precede start_date.")
    if window_days < 1:
        raise ValueError("window_days must be positive.")
    windows = []
    cursor = start_date
    while cursor <= end_date:
        window_end = min(cursor + timedelta(days=window_days - 1), end_date)
        local_start = datetime.combine(
            cursor,
            time.min,
            tzinfo=ZoneInfo("Asia/Kolkata"),
        ).astimezone(timezone.utc)
        local_end = datetime.combine(
            window_end,
            time.max.replace(microsecond=0),
            tzinfo=ZoneInfo("Asia/Kolkata"),
        ).astimezone(timezone.utc)
        windows.append({
            "start_date": cursor.isoformat(),
            "end_date": window_end.isoformat(),
            "start_datetime": local_start.strftime("%Y%m%d%H%M%S"),
            "end_datetime": local_end.strftime("%Y%m%d%H%M%S"),
        })
        cursor = window_end + timedelta(days=1)
    return windows


def build_gdelt_backfill_plan(start_date, end_date, window_days=30):
    searches = build_gdelt_search_plan()
    return [
        {**window, **search}
        for window in gdelt_date_windows(start_date, end_date, window_days)
        for search in searches
    ]


def _published_at(value):
    if not isinstance(value, str) or not value:
        return ""
    try:
        parsed = datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return ""
    return parsed.isoformat()


def parse_gdelt_articles(content, search_spec=None):
    payload = json.loads(content)
    records = payload.get("articles") if isinstance(payload, dict) else None
    if not isinstance(records, list):
        raise ValueError("Expected GDELT JSON with an articles array.")

    parsed = []
    rejected_reasons = {}
    for record in records:
        if not isinstance(record, dict):
            rejected_reasons["invalid_record"] = rejected_reasons.get("invalid_record", 0) + 1
            continue
        url = str(record.get("url") or "").strip()
        domain = str(record.get("domain") or "").strip().lower()
        language = str(record.get("language") or "").strip()
        country = str(record.get("sourcecountry") or "").strip()
        if not url:
            rejected_reasons["missing_url"] = rejected_reasons.get("missing_url", 0) + 1
            continue
        if not domain:
            rejected_reasons["invalid_url"] = rejected_reasons.get("invalid_url", 0) + 1
            continue
        source_seen_at = _published_at(record.get("seendate"))
        published_on = ""
        if source_seen_at:
            published_on = datetime.fromisoformat(source_seen_at).astimezone(
                ZoneInfo("Asia/Kolkata")
            ).date().isoformat()
        article = {
            "title": str(record.get("title") or "").strip(),
            "url": url,
            "published_on": published_on,
            "published_at": "",
            "source_seen_at": source_seen_at,
            "date_basis": "source_seen_at",
            "summary": "",
            "body": "",
            "publisher": domain,
            "publisher_domain": domain,
            "country": country,
            "language": language,
            "image_url": str(record.get("socialimage") or "").strip(),
            "video_url": "",
            "video_type": "",
            "full_text_relevance": True,
            "discovery_provider": "GDELT DOC 2.0",
        }
        if search_spec:
            article.update({
                "search_scope": search_spec.get("scope", ""),
                "equipment_group": search_spec.get("equipment_group", ""),
                "incident_type": search_spec.get("incident_type", ""),
                "matched_query": search_spec.get("query", ""),
            })
        parsed.append(article)
    return GdeltArticleRecords(parsed, rejected_reasons), len(records)


def parse_youtube_videos(content):
    payload = json.loads(content)
    records = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(records, list):
        raise ValueError("Expected YouTube Data API JSON with an items array.")

    parsed = []
    for record in records:
        if not isinstance(record, dict):
            continue
        snippet = record.get("snippet")
        identity = record.get("id")
        video_id = identity.get("videoId") if isinstance(identity, dict) else ""
        if not isinstance(snippet, dict) or not video_id:
            continue
        title = str(snippet.get("title") or "").strip()
        description = str(snippet.get("description") or "").strip()
        if not title:
            continue
        thumbnails = snippet.get("thumbnails") or {}
        thumbnail = next(
            (
                str(thumbnails[name].get("url") or "")
                for name in ("high", "medium", "default")
                if isinstance(thumbnails.get(name), dict) and thumbnails[name].get("url")
            ),
            "",
        )
        video_url = f"https://www.youtube.com/watch?v={video_id}"
        parsed.append({
            "title": title,
            "url": video_url,
            "video_id": str(video_id),
            "published_at": str(snippet.get("publishedAt") or ""),
            "summary": description,
            "body": description,
            "publisher": str(snippet.get("channelTitle") or "YouTube"),
            "channel_name": str(snippet.get("channelTitle") or ""),
            "publisher_domain": "youtube.com",
            "country": "",
            "language": str(
                snippet.get("defaultLanguage")
                or snippet.get("defaultAudioLanguage")
                or ""
            ),
            "image_url": thumbnail,
            "video_url": video_url,
            "video_type": "video/youtube",
            "discovery_provider": "YouTube Data API v3",
        })
    return parsed, len(records)
