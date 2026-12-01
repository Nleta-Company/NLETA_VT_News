import re

from news.services.relevance import analyze_vertical_transportation_relevance


_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。！？])\s+")
_FATAL = re.compile(
    r"\b(?:died|dies|dead|death|deaths|killed|kills?|fatal(?:ity|ities)?|"
    r"succumbed|passed\s+away|lost\s+(?:his|her|their|a)\s+life|"
    r"murió|murieron|falleció|fallecieron|muerto|muerta|muertos|muertas|"
    r"morreu|morreram|morto|morta|mortos|mortas|mort|morte|morts|mortes|"
    r"décès|décédé|décédée|décédés|décédées|tué|tuée|tués|tuées|"
    r"gestorben|getötet|starb|stirbt|morto|deceduto|deceduta|"
    r"погиб|погибли|умер|умерла|"
    r"maut|mrit|perished)\b|"
    r"मौत|मृत्यु|मृत|मारे\s+गए|मर\s+गया|मर\s+गई|मर\s+गए|توفي|وفاة|قتل|"
    r"મોત|મૃત્યુ|મૃત|死亡|亡くな|사망|숨졌",
    re.IGNORECASE,
)
_INJURY = re.compile(
    r"\b(?:injur(?:y|ies|ed|es|ing)|hurt|wounded|burned|burnt|fractured?|crushed|"
    r"cut|bleeding|los[t]? balance|fell from|fell into|fell inside|"
    r"broken\s+(?:leg|arm|bone|limb)|suffered\s+(?:a\s+)?(?:injur|burn|fracture)|hospitali[sz]ed|"
    r"critical\s+condition|electric\s+shock|"
    r"herido|herida|heridos|heridas|lesionado|lesionada|ferido|ferida|blessé|blessée|blessés|"
    r"verletzt|verletzte|verletzt(?:en)?|ferito|ferita|"
    r"травмирован|травмирована|ранен|ранена|"
    r"ghayal|zakhmi)\b|घायल|जख्मी|負傷|けが|부상|다쳤|受伤|受傷|أصيب|مصاب",
    re.IGNORECASE,
)
_TRAPPED = re.compile(
    r"\b(?:trapped|stuck|stranded|entrapped|confined|rescued|rescue|freed|"
    r"evacuated|locked\s+inside|trapped\s+inside|"
    r"atrapad[oa]s?|atrapad[oa]|rescatad[oa]s?|rescatad[oa]|"
    r"bloqué|bloquée|bloqués|bloquées|secouru|secourue|"
    r"eingeschlossen|eingesperrt|gerettet|"
    r"intrappolat[oa]|salvat[oa]|"
    r"застрял|застряли|спасен|спасена|"
    r"phansa|phas(?:e|i)\s+hu(?:a|e)|bach(?:a|e)\s+li(?:y|g)e)\b|"
    r"फंसे|फँसे|बचाए|रेस्क्यू|被困|閉じ込め|閉じ込|갇혔|구조됐|受困|حاصر|محتجز|عالق|عالقة",
    re.IGNORECASE,
)
_ENTRAPMENT = re.compile(
    r"\b(?:hands?|fingers?|legs?|feet|arm|clothes|clothing|body\s+part)\b.{0,50}"
    r"\b(?:caught|trapped|jammed|stuck)\b.{0,50}\b(?:door|doors|gate|between)\b|"
    r"\b(?:door|doors|gate)\b.{0,50}\b(?:caught|trapped|jammed|stuck)\b|"
    r"दरवाज़े|दरवाजे|द्वार.{0,30}(?:फंसा|फँसा|दब|कुचला)|"
    r"ドア.{0,30}(?:挟ま|閉じ込)|门.{0,30}(?:夹住|困住)",
    re.IGNORECASE,
)
_STRANDED = re.compile(
    r"\b(?:lift|elevator|escalator|travelator)\b.{0,50}"
    r"\b(?:stopped|stuck|stranded|sudden\s+stop|out\s+of\s+service|band\s+pad)\b|"
    r"\b(?:passengers?|people)\b.{0,50}\b(?:inside|stuck|stranded|waiting)\b|"
    r"फंसे|फँसे|अंदर\s+रुका|बंद\s+हो\s+गया|निलंबित",
    re.IGNORECASE,
)
_FALL_SLIP = re.compile(
    r"\b(?:fell|fall|falls|slipped|slip|lost\s+(?:balance|footing)|tumbled)\b.{0,50}"
    r"\b(?:escalator|travelator|moving\s+walk|stair|lift|shaft)\b|"
    r"\b(?:escalator|travelator|moving\s+walk)\b.{0,50}"
    r"\b(?:fell|fall|slipped|lost\s+balance)\b|"
    r"गिरा|गिरी|गिरे|संतुलन|फिसल",
    re.IGNORECASE,
)
_DOOR_INCIDENT = re.compile(
    r"\b(?:door|doors|gate)\b.{0,40}\b(?:closed|closing|jammed|trapped|crushed|caught)\b|"
    r"\b(?:crushed|trapped|caught|jammed)\b.{0,40}\b(?:door|doors|gate)\b",
    re.IGNORECASE,
)
_MECHANICAL_FAILURE = re.compile(
    r"\b(?:sudden\s+jerk|jerked|freefall|free[- ]fall|uncontrolled\s+movement|"
    r"malfunction|breakdown|stoppage|cable\s+(?:snapped|broke)|brakes?\s+failed)\b",
    re.IGNORECASE,
)
_RESCUE = re.compile(
    r"\b(?:rescued|rescue|fire\s+brigade|firefighters?|fire\s+department|"
    r"technician|emergency\s+team|evacuated|freed)\b|"
    r"रेस्क्यू|बचाव|फायर\s+ब्रिगेड|फायरकर्मी|तुरंत\s+बचाया|救助|구조",
    re.IGNORECASE,
)
_PASSENGER_COMPLAINT = re.compile(
    r"\b(?:passengers?\s+(?:complained|reported)|complained\s+about|repeated\s+(?:malfunction|breakdown)|"
    r"unsafe\s+operation|sudden\s+stops?|frequent\s+(?:breakdown|stoppage)|"
    r"not\s+working\s+(?:again|properly))\b|"
    r"बार-बार\s+(?:खराब|बंद)|यात्रियों\s+ने\s+शिकायत",
    re.IGNORECASE,
)
_OTHER_ACCIDENT = re.compile(
    r"\b(?:accident|incident|malfunctions?|breakdown|failure|collision|crash|"
    r"fell|fall|collapse|plunged|freefall|slipped|entrapment|crushed|caught|"
    r"near[-\s]?miss(?:es)?|stoppage|sudden\s+stop|"
    r"electrocution|electrocuted|electric\s+shock|"
    r"accidente|incidente|avería|fallo|unfall|störung|absturz|"
    r"incidente|guasto|caduta|авария|сбой)\b|"
    r"事故|故障|転落|転倒|事故|고장|사고|추락|حادث|عطل",
    re.IGNORECASE,
)
_FATAL_DENIAL = re.compile(
    r"\bno\s+(?:reported\s+)?(?:deaths?|fatalities|casualties)\b|"
    r"\b(?:nobody|no\s+one)\s+(?:was\s+)?(?:killed|died)\b|"
    r"\b(?:not|never)\s+(?:killed|died|fatal)\b|"
    r"\b(?:risk|chance|possibility)\s+of\s+(?:death|dying|fatalit(?:y|ies))\b|"
    r"\b(?:avoided|prevented|averted|escaped)\s+(?:a\s+)?(?:death|deaths|fatality|fatalities)\b|"
    r"\bdeath\s+risk\b|"
    r"\bsin\s+(?:muertos?|fallecidos?)\b|"
    r"\bkeine\s+toten\b|死亡风险|死亡危險|사망\s*위험",
    re.IGNORECASE,
)
_INJURY_DENIAL = re.compile(
    r"\bno\s+(?:reported\s+)?injur(?:y|ies)\b|"
    r"\b(?:nobody|no\s+one)\s+(?:was\s+)?injured\b|"
    r"\b(?:not|never)\s+injured\b|"
    r"\b(?:unhurt|uninjured|escaped\s+unhurt)\b|"
    r"\b(?:avoided|prevented|averted|escaped)\s+(?:an?\s+)?injur(?:y|ies)\b|"
    r"\bsin\s+(?:heridos?|lesionados?)\b|"
    r"\bkeine\s+verletzten\b",
    re.IGNORECASE,
)
_TRAPPED_DENIAL = re.compile(
    r"\bno\s+(?:one|passengers?)\s+(?:was|were)\s+trapped\b|"
    r"\bwithout\s+(?:any\s+)?(?:rescue|entrapment)\b",
    re.IGNORECASE,
)
_OTHER_ACCIDENT_DENIAL = re.compile(
    r"\b(?:accident|incident)\s+prevention\b|"
    r"\bno\s+(?:accident|incident|malfunction)\s+(?:was\s+)?reported\b",
    re.IGNORECASE,
)
_HYPOTHETICAL = re.compile(r"\b(?:could|would|may|might|if|hypothetical|risk\s+of)\b", re.IGNORECASE)
_ALLEGATION = re.compile(r"\b(?:alleged(?:ly)?|unconfirmed|rumou?red|claimed\s+to)\b", re.IGNORECASE)
_HISTORICAL = re.compile(r"\b(?:years?\s+ago|last\s+year|previously|earlier\s+incident|in\s+20\d{2})\b", re.IGNORECASE)
_NON_REAL_CONTEXT = re.compile(
    r"\b(?:horror|ghost|haunted|fiction(?:al)?|prank|comedy|funny|memes?|"
    r"scary\s+stor(?:y|ies)|horror\s+stor(?:y|ies)|ghost\s+stor(?:y|ies)|"
    r"storytime|cartoon|animation|animated|roleplay|roblox|video\s+game|"
    r"gameplay|ai[\s-]*generated|(?:girl|ghost)\s+who\s+died|"
    r"died\s+\d+\s+years?\s+ago)\b|"
    r"#(?:horror(?:story|stories|shorts?)?|ghoststory|horrorstories|"
    r"prank|comedy|funny)\b|3d\s*cartoon|드라마|만화",
    re.IGNORECASE,
)


def _supported_evidence(text: str, pattern: re.Pattern, denial: re.Pattern, title: str) -> list[str]:
    accepted = []
    for sentence in _SENTENCE_SPLIT.split(text):
        clauses = re.split(r"[;]|\s+(?:but|however|although|whereas)\s+", sentence, flags=re.IGNORECASE)
        for clause in clauses:
            if not pattern.search(clause) or denial.search(clause):
                continue
            if _HYPOTHETICAL.search(clause) or _ALLEGATION.search(clause):
                continue
            if _HISTORICAL.search(clause) and not pattern.search(title or ""):
                continue
            accepted.append(clause.strip())
    return accepted


def classify_incident(
    title: str,
    text: str = "",
    provider_category: str = "",
    provider_full_text_match: bool = False,
    metadata: str = "",
) -> dict:
    corpus = f"{title or ''}. {text or ''}".strip()
    relevance = analyze_vertical_transportation_relevance(title or "", text or "", metadata)
    provider_search_evidence = [
        f"GDELT query targeted {provider_category}; this is discovery metadata, not report evidence."
    ] if provider_full_text_match and provider_category in {
        "fatal", "trapped_rescue", "injuries", "other_accident",
    } else []
    if not relevance["relevant"]:
        return {
            "fatal": False,
            "trapped_rescue": False,
            "injuries": False,
            "other_accident": False,
            "classification": "unconfirmed",
            "primary_category": "industry_news",
            "categories": ["industry_news"],
            "classification_basis": "not_relevant_or_insufficient_equipment_context",
            "fatal_evidence": [],
            "trapped_evidence": [],
            "injury_evidence": [],
            "other_accident_evidence": [],
            "subtypes": [],
            "subtype_evidence": {},
            "provider_evidence": provider_search_evidence,
        }
    is_non_real_content = bool(_NON_REAL_CONTEXT.search(corpus))
    fatal_evidence = [] if is_non_real_content else _supported_evidence(corpus, _FATAL, _FATAL_DENIAL, title or "")
    injury_evidence = [] if is_non_real_content else _supported_evidence(corpus, _INJURY, _INJURY_DENIAL, title or "")
    trapped_evidence = [] if is_non_real_content else _supported_evidence(corpus, _TRAPPED, _TRAPPED_DENIAL, title or "")
    other_accident_evidence = [] if is_non_real_content else _supported_evidence(corpus, _OTHER_ACCIDENT, _OTHER_ACCIDENT_DENIAL, title or "")
    subtype_evidence = {}
    subtype_patterns = {
        "entrapment": _ENTRAPMENT,
        "stranded": _STRANDED,
        "fall_or_slip": _FALL_SLIP,
        "door_incident": _DOOR_INCIDENT,
        "mechanical_failure": _MECHANICAL_FAILURE,
        "rescue": _RESCUE,
        "passenger_complaint": _PASSENGER_COMPLAINT,
    }
    if not is_non_real_content:
        for subtype, pattern in subtype_patterns.items():
            matches = [
                match.group(0).strip()
                for match in pattern.finditer(corpus)
                if match.group(0).strip()
            ]
            if matches:
                subtype_evidence[subtype] = matches[:5]

    categories = []
    if fatal_evidence:
        categories.append("fatal")
    if injury_evidence:
        categories.append("injuries")
    if trapped_evidence:
        categories.append("trapped_rescue")
    if other_accident_evidence and not categories:
        categories.append("other_accident")
    if not categories:
        categories.append("industry_news")

    primary_category = next(
        (category for category in ("fatal", "injuries", "trapped_rescue", "other_accident") if category in categories),
        "industry_news",
    )
    classification = (
        "fatal_and_injuries" if "fatal" in categories and "injuries" in categories
        else primary_category if primary_category != "industry_news"
        else "unconfirmed"
    )
    return {
        "fatal": bool(fatal_evidence),
        "trapped_rescue": bool(trapped_evidence),
        "injuries": bool(injury_evidence),
        "other_accident": "other_accident" in categories,
        "classification": classification,
        "primary_category": primary_category,
        "categories": categories,
        "classification_basis": "automated_keyword_match",
        "fatal_evidence": fatal_evidence,
        "trapped_evidence": trapped_evidence,
        "injury_evidence": injury_evidence,
        "other_accident_evidence": other_accident_evidence,
        "subtypes": sorted(subtype_evidence),
        "subtype_evidence": subtype_evidence,
        "provider_evidence": provider_search_evidence,
    }


def classify_facebook_incident(title: str, text: str = "", metadata: str = "") -> dict:
    incident = classify_incident(title, text, metadata=metadata)
    if incident["fatal_evidence"]:
        category = "fatal"
    elif incident["injury_evidence"]:
        category = "injuries"
    elif incident["trapped_evidence"]:
        category = "trapped_rescue"
    elif incident["other_accident_evidence"]:
        category = "other_accident"
    else:
        category = "industry_news"

    return {
        **incident,
        "fatal": category == "fatal",
        "injuries": category == "injuries",
        "trapped_rescue": category == "trapped_rescue",
        "other_accident": category == "other_accident",
        "classification": category if category != "industry_news" else "unconfirmed",
        "primary_category": category,
        "categories": [category],
    }
