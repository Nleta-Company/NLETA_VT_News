import re


_EQUIPMENT_PATTERNS = {
    "lift_elevator": re.compile(
        r"\b(?:lifts?|elevators?|vertical\s+transportation|ascenseurs?|ascensor(?:es)?|"
        r"aufzug(?:e)?|aufzüge?|лифт(?:ы)?|लिफ्ट|लिफ़्ट|एलीवेटर|एलिवेटर)\b|"
        r"مصعد|مصاعد|エレベーター|昇降機|엘리베이터|电梯|લિફ્ટ|એલિવેટર|"
        r"లిఫ్ట్|లిఫ్ట్‌లో|ಲಿಫ್ಟ್|ಲಿಫ್ಟ್ನಲ್ಲಿ|लिफ्टचा|लिफ्टमध्ये",
        re.IGNORECASE,
    ),
    "escalator": re.compile(
        r"\b(?:escalators?|escalier\s+m[eé]canique|escalera\s+mec[aá]nica|rolltreppen?|"
        r"эскалатор(?:ы)?|سلم\s+كهربائي|एस्केलेटर)\b|エスカレーター|에스컬레이터|扶梯|自动扶梯|એસ્કેલેટર|"
        r"ఎస్కలేటర్|ఎస్కలేటర్‌లో|ఎస్కలేటర్‌కు|ಎಸ್ಕಲೇಟರ್|ಎಸ್ಕಲೇಟರ್‌ನಲ್ಲಿ|एस्कलेट",
        re.IGNORECASE,
    ),
    "travelator": re.compile(r"\b(?:travelators?|walkalators?)\b", re.IGNORECASE),
    "moving_walk": re.compile(
        r"\b(?:moving\s+walk(?:ways?)?)\b|動く歩道|自动人行道",
        re.IGNORECASE,
    ),
    "construction_hoist": re.compile(
        r"\b(?:construction\s+hoists?|builders?\s*['’]?\s*hoists?|"
        r"material\s+hoists?|personnel\s+hoists?|construction\s+lifts?|"
        r"bauaufzüge?|elevador(?:es)?\s+de\s+obra|बिल्डर\s+होइस्ट)\b",
        re.IGNORECASE,
    ),
}

_EXPLICIT_EQUIPMENT = re.compile(
    r"\b(?:elevators?|vertical\s+transportation|ascenseurs?|ascensor(?:es)?|aufzüge?|aufzug|"
    r"escalators?|escalier\s+m[eé]canique|escalera\s+mec[aá]nica|"
    r"rolltreppen?|travelators?|walkalators?|moving\s+walk(?:ways?)?|"
    r"construction\s+hoists?|builders?\s*['’]?\s*hoists?|material\s+hoists?|"
    r"personnel\s+hoists?|construction\s+lifts?|bauaufzüge?|"
    r"elevador(?:es)?\s+de\s+obra)\b|"
    r"مصعد|مصاعد|سلم\s+كهربائي|エレベーター|昇降機|лифт(?:ы)?|"
    r"эскалатор(?:ы)?|लिफ्ट|एस्केलेटर|エスカレーター|에스컬레이터|"
    r"엘리베이터|扶梯|自动扶梯|動く歩道|自动人行道|电梯|"
    r"ઉંચકયંત્ર|સિડીચાલક|એસ્કેલેટર|લિફ્ટ",
    re.IGNORECASE,
)

_OPERATIONAL_CONTEXT = re.compile(
    r"\b(?:sudden\s+jerk|cable\s+snapped|complained|frequent\s+sudden\s+stops|malfunctioning|broken\s+down)\b|"
    r"\b(?:accident|incident|malfunctions?|breakdown|failure|defect(?:s|ive)?|scandals?|collision|crash|collapse|"
    r"near[-\s]?miss(?:es)?|stoppage|sudden\s+stop|"
    r"trapped|stuck|stranded|entrapped|rescued|rescue|evacuated|freed|stopped|"
    r"injur(?:y|ies|ed)|hurt|wounded|crushed|caught|fell|fall|died|dies|dead|"
    r"killed|fatal|death|electrocut(?:e|ed|ion)|electric\s+shock|"
    r"install(?:ed|ation|ing)?|commission(?:ed|ing)?|moderni[sz](?:e|ed|ation|ing)|"
    r"modernisier(?:t|ung)?|detuvo|detuvieron|"
    r"maint(?:ain|enance)|repair(?:ed|s|ing)?|inspect(?:ion|ed|or|ing)?|"
    r"upgrade(?:d|s|ing)?|replacement|replace(?:d|ment)?|project|contract|"
    r"standard|regulation|recall|problem|plagued|glitch(?:es)?|leakage|"
    r"funicular(?:\s+rail)?|"
    r"safety\s+(?:alert|notice|standard|inspection)|"
    r"emergency\s+(?:communications?|phones?|telephones?)|"
    r"product\s+launch|new\s+(?:lifts?|elevators?|escalators?)|"
    r"en\s+panne|accident|rescatad[oa]s?|atrapad[oa]s?|herid[oa]s?|"
    r"instalaci[oó]n|mantenimiento|aver[ií]a|accidente|mur[ií][oó]|falleci[oó]|"
    r"lesionad[oa]s?|herid[oa]s?|unfall|störung|وفاة|توفي|قتل|"
    r"eingeschlossen|gerettet|wartung|installation|maintenance|"
    r"погиб|застрял|спасен|травмирован|故障|事故|被困|救助|負傷|死亡|設置|"
    r"고장|사고|갇혔|구조|부상|사망|स्थापना|रखरखाव|फंसे|बचाए|घायल|मौत|"
    r"معطل|تعطل|مصاب|محاصر)\b|"
    r"事故|故障|被困|救助|負傷|死亡|設置|고장|사고|갇혔|구조|부상|사망|معطل|تعطل|مصاب|محاصر|وفاة|توفي|قتل|"
    r"અકસ્મા|દુર્ઘટના|ફસાયા|ફસાયેલ|અટવાયા|અટવાયેલ|બચાવ|મોત|મૃત્યુ|ઇજા|ઘાયલ|ખામી|બંધ પડી|"
    r"સલામતી|નિયમ|પ્રોજેક્ટ|બાંધકામ|સ્થાપન|જાળવણી|મરામત",
    re.IGNORECASE,
)

_ENTERTAINMENT_CONTEXT = re.compile(
    r"\b(?:horror|ghost|haunted|fiction(?:al)?|prank|comedy|funny|jokes?|memes?|"
    r"scary\s+stor(?:y|ies)|horror\s+stor(?:y|ies)|ghost\s+stor(?:y|ies)|"
    r"storytime|story\s+time|cartoon|animation|animated|roleplay|roblox|"
    r"video\s+game|gameplay|ai[\s-]*generated|fictional\s+death|"
    r"parody|satire|deepfake|"
    r"waluigi|manga|anime|lyrics?\s+video|"
    r"fake\s+(?:escalator|elevator|lift)\s+(?:mechanics?|part)|"
    r"ai\s+pretend(?:s|ed)?|stock\s+clip\s+to\s+fake|"
    r"pov|"
    r"vampire\s+king|mafia\s+boss|with\s+(?:my|his|her)\s+(?:crush|boss|rival)|"
    r"what\s+would\s+you\s+do|"
    r"(?:girl|ghost)\s+who\s+died|died\s+\d+\s+years?\s+ago)\b|"
    r"#(?:horror(?:story|stories|shorts?)?|ghoststory|horrorstories|"
    r"prank|comedy|funny)\b|3d\s*cartoon",
    re.IGNORECASE,
)
_ENTERTAINMENT_CHANNEL = re.compile(
    r"\b(?:story|stories|toons?|cartoons?|animation|gaming|gameplay|"
    r"ai\s+(?:story|stories|video|videos)|comedy|prank|memes?|entertainment|"
    r"drama|narratives?)\b|드라마|만화",
    re.IGNORECASE,
)
_TROLLED_TRAPPED_TITLE = re.compile(
    r"\b(?:troll(?:ed|s|ing)?)\b.{0,80}\b(?:trapped|stuck|stranded|rescued|rescue)\b|"
    r"\b(?:trapped|stuck|stranded|rescued|rescue)\b.{0,80}\b(?:troll(?:ed|s|ing)?)\b",
    re.IGNORECASE,
)

_GENERIC_EDUCATION = re.compile(
    r"\b(?:physics|science\s+experiment|explained|explanation|how\s+(?:does|do|to)|"
    r"mythbusters?|myth\s+or\s+fact|what\s+happens\s+if|"
    r"jump(?:ing)?\s+(?:in|inside|into)\s+(?:a\s+)?(?:falling|broken)?\s*"
    r"(?:lift|elevator)|stairs?\s+(?:climb(?:ing)?|exercise|workout)|"
    r"stair\s+climb(?:ing)?|fitness|heart\s+health|cardio|workout|"
    r"histor(?:y|ical)|documentary|years?\s+ago|in\s+19\d{2}|200\s+years?)\b",
    re.IGNORECASE,
)

_NON_EQUIPMENT_LIFT = re.compile(
    r"\b(?:heavy\s+lift|lift\s+hill|lift\s+irrigation|roller\s+coasters?|heavy[- ]lift\s+drones?)\b|"
    r"\b(?:trapped\s+)?(?:horse|mare|cow|cattle|animal|livestock)\b|"
    r"\b(?:horse|mare|cow|cattle|animal|livestock)\b.{0,60}"
    r"\b(?:lift(?:ed|ing)?|lift|front[- ]end\s+loader|crane)\b|"
    r"बाइक.{0,60}लिफ्ट|लिफ्ट.{0,60}बाइक|"
    r"JCB.{0,60}लिफ्ट|लिफ्ट.{0,60}JCB|"
    r"\b(?:powerlifting|weightlifting|weightlifting?\s+championship|lifting\s+weights?|"
    r"crane|jcb)\b.{0,40}\b(?:lift(?:ed|ing)?|lift)\b|"
    r"\b(?:lift(?:ed|ing)?|lift)\b.{0,40}\b(?:crane|jcb|dumper|vehicle|truck)\b|"
    r"\b(?:bike|bicycle|motorbike|motorcycle|scooter)\b.{0,50}\b(?:lift|lifted|lifting)\b|"
    r"\b(?:bicycle|bike|motorcycle|scooter)\b.{0,50}लिफ्ट\b|"
    r"JCB.{0,50}लिफ्ट|लिफ्ट.{0,50}JCB|"
    r"\blift(?:ing)?\b.{0,50}\b(?:dumper|truck|vehicle|crane|jcb|bus)\b|"
    r"\b(?:dumper|truck|vehicle|crane|jcb|bus)\b.{0,50}\blift(?:ed|ing)?\b|"
    r"\bfork[\s-]*lifts?\b(?:\s+trucks?)?\b|"
    r"\bgrain\s+elevators?\b|"
    r"\b(?:lift|lifting)\s+(?:railway|railroad|train)\s+coaches?\b|"
    r"\b(?:railway|railroad|train)\s+coaches?\b.{0,80}\b(?:lift|lifting|lifted)\b|"
    r"\b(?:lift|elevator)\b.{0,60}\b(?:aircraft|airplane|plane|flight|pilot|airfoil|aerodynamic)\b|"
    r"\b(?:aircraft|airplane|plane|flight|pilot|airfoil|aerodynamic)\b.{0,60}\b(?:lift|elevator)\b|"
    r"\blift\s+me\s+up\b|"
    r"\b(?:bed|slab|steel\s+beam|weight|weights|trophy)\s+lifts?\b|"
    r"\b(?:lift|lifts)\s+(?:hill|irrigation|facility|systems?)\b.{0,80}"
    r"\b(?:smart\s+city|public\s+access|bus\s+stand|passenger|pedestrian)\b|"
    r"\b(?:lift|lifting)\s+(?:a\s+)?(?:ban|restriction|slab|floor|steel\s+beam|weights?)\b|"
    r"\b(?:chains?|slings?)\s+used\s+to\s+lift\s+(?:the\s+)?(?:heavy\s+)?(?:steel\s+)?beam\b|"
    r"\b(?:slab|floor|steel\s+beam)\s+(?:was\s+)?lifted\b",
    re.IGNORECASE,
)
_UNRELATED_PRODUCT_CONTEXT = re.compile(
    r"\b(?:sleepwear|pajamas?|pyjamas?|clothing|apparel|costumes?|sweaters?|"
    r"dresses?|shoes?|toys?|blankets?)\b",
    re.IGNORECASE,
)
_UNRELATED_ART_CONTEXT = re.compile(
    r"\b(?:art\s+installation|immersive\s+elevator\s+art|museum\s+exhibit)\b",
    re.IGNORECASE,
)
_UNRELATED_FITNESS_CONTEXT = re.compile(
    r"엘리베이터\s*대신\s*계단|계단.{0,30}(?:심혈관|건강|운동|사망\s*위험)|"
    r"楼梯.{0,30}(?:健康|运动|心脏|死亡风险降低)",
    re.IGNORECASE,
)

_HYPOTHETICAL_ONLY = re.compile(
    r"\b(?:could|would|might|may)\s+have\s+(?:killed|died|caused\s+(?:a\s+)?fatality)\b|"
    r"\b(?:risk|chance|possibility)\s+of\s+(?:death|dying|fatalit(?:y|ies))\b|"
    r"\bdeath\s+risk\b|死亡风险|死亡危險|사망\s*위험",
    re.IGNORECASE,
)
_YOUTUBE_REPORTING_CHANNEL = re.compile(
    r"news|"
    r"\b(?:newsroom|media|press|broadcast|television|express|zee|"
    r"24\s*[xX]\s*7|tv|police|fire(?:fighters?| department)?|"
    r"rescue\s+(?:service|department)|government|authority|department)\b|"
    r"ニュース|新聞|뉴스|समाचार|न्यूज़|اخبار|新闻|新聞",
    re.IGNORECASE,
)
_YOUTUBE_REPORTING_DETAIL = re.compile(
    r"\b(?:according\s+to|reported|reports?|police|firefighters?|fire\s+department|"
    r"rescue\s+(?:service|team|operation)|officials?\s+(?:said|confirmed|reported)|"
    r"authorities\s+(?:said|confirmed|reported)|"
    r"\d{1,3}\s*[- ]?year[- ]old|"
    r"injur(?:y|ies|ed)|died|dies|killed|fatal|electrocut(?:ed|ion)|"
    r"installation\s+(?:site|work)|maintenance\s+work)\b|"
    r"\d+\s*歳|警察|消防|死亡|事故報告|소방|경찰|당국|"
    r"पुलिस|प्रशासन|وفاة|شرطة|警方",
    re.IGNORECASE,
)
_YOUTUBE_SPECIFIC_REPORT_DETAIL = re.compile(
    r"\b(?:in|at|near)\s+(?:the\s+)?(?-i:[A-Z][A-Za-z0-9'’.-]*)"
    r"(?:\s+(?-i:[A-Z][A-Za-z0-9'’.-]*)){0,3}\b|"
    r"(?:^|[\s(])(?-i:[A-Z][A-Za-z0-9'’.-]*)\s*,\s*(?:19|20)\d{2}\b|"
    r"\b\d+\s+(?:people|passengers|workers|children|injured|dead|killed)\b|"
    r"\b(?:in|at|near)\s+(?-i:[A-Z][A-Za-z0-9'’.-]*(?:\s+[A-Z][A-Za-z0-9'’.-]*){0,3})"
    r"\s+(?:station|airport|hospital|mall|residency|community\s+health\s+cent(?:er|re))\b|"
    r"\d+\s*歳|(?:市|区|県|町|郡)|警察|消防|病院|당국|प्रशासन",
    re.IGNORECASE,
)
_YOUTUBE_CORROBORATING_REPORT = re.compile(
    r"\b(?:according\s+to|reported\s+by|police|firefighters?|fire\s+department|"
    r"rescue\s+(?:service|team|operation)|officials?\s+(?:said|confirmed|reported)|"
    r"authorities\s+(?:said|confirmed|reported))\b|警察|消防|警方|당국|पुलिस|प्रशासन|شرطة",
    re.IGNORECASE,
)


def analyze_vertical_transportation_relevance(title: str, text: str = "", metadata: str = "") -> dict:
    corpus = " ".join(str(value or "") for value in (title, text))
    normalized = " ".join(corpus.split())
    if not normalized:
        return {"relevant": False, "reason": "empty_content", "equipment": [], "evidence": []}

    entertainment_match = _ENTERTAINMENT_CONTEXT.search(normalized)
    if (
        entertainment_match
        or _TROLLED_TRAPPED_TITLE.search(str(title or ""))
        or _ENTERTAINMENT_CHANNEL.search(str(metadata or ""))
    ):
        return {
            "relevant": False,
            "reason": "entertainment_or_fiction",
            "equipment": [],
            "evidence": [],
        }
    genuine_lift_project = bool(
        re.search(r"\b(?:funicular|lift\s+facility|lift\s+project|lifts?\s+for\s+passengers)\b", normalized, re.IGNORECASE)
        and re.search(r"\b(?:construct(?:ed|ion|ing)?|project|smart\s+city|access|passengers?|transpor(?:t|tation))\b", normalized, re.IGNORECASE)
    )
    if _NON_EQUIPMENT_LIFT.search(normalized) and not genuine_lift_project:
        return {
            "relevant": False,
            "reason": "non_vertical_use_of_lift",
            "equipment": [],
            "evidence": [],
        }
    if _UNRELATED_PRODUCT_CONTEXT.search(normalized):
        return {
            "relevant": False,
            "reason": "unrelated_consumer_product",
            "equipment": [],
            "evidence": [],
        }
    if _UNRELATED_ART_CONTEXT.search(normalized):
        return {
            "relevant": False,
            "reason": "unrelated_art_or_exhibit",
            "equipment": [],
            "evidence": [],
        }
    if _UNRELATED_FITNESS_CONTEXT.search(normalized):
        return {
            "relevant": False,
            "reason": "unrelated_fitness_or_health_content",
            "equipment": [],
            "evidence": [],
        }

    equipment = [
        group for group, pattern in _EQUIPMENT_PATTERNS.items()
        if pattern.search(normalized)
    ]
    if (
        "lift_elevator" not in equipment
        and re.search(r"\bVT\b", normalized, re.IGNORECASE)
        and re.search(r"\belevator\s+world\b", str(metadata or ""), re.IGNORECASE)
    ):
        equipment.append("lift_elevator")
    if not equipment:
        return {
            "relevant": False,
            "reason": "no_approved_equipment_evidence",
            "equipment": [],
            "evidence": [],
        }

    context = _OPERATIONAL_CONTEXT.search(normalized)
    if not context:
        return {
            "relevant": False,
            "reason": "no_incident_or_industry_context",
            "equipment": equipment,
            "evidence": [],
        }
    if _GENERIC_EDUCATION.search(normalized) and not re.search(
        r"\b(?:news|reported|official|investigation|incident|accident|"
        r"installation|maintenance|inspection|standard|regulation|"
        r"safety\s+alert|project|contract|recall|repair(?:ed|s|ing)?|closed)\b|事故|故障|事故報告|事件",
        normalized,
        re.IGNORECASE,
    ):
        return {
            "relevant": False,
            "reason": "generic_educational_or_fitness_content",
            "equipment": equipment,
            "evidence": [],
        }
    if _HYPOTHETICAL_ONLY.search(normalized) and not re.search(
        r"\b(?:confirmed|reported|died|dies|killed|injured|trapped|rescued|"
        r"accident|incident|investigation|police|firefighters?)\b|死亡|事故|事件|救助|負傷",
        normalized,
        re.IGNORECASE,
    ):
        return {
            "relevant": False,
            "reason": "hypothetical_not_reported_incident",
            "equipment": equipment,
            "evidence": [],
        }

    evidence = [f"approved_equipment:{group}" for group in equipment]
    if context:
        evidence.append(f"incident_or_industry_context:{context.group(0)}")
    else:
        evidence.append("explicit_equipment_without_context")
    return {
        "relevant": True,
        "reason": "equipment_and_context_confirmed",
        "equipment": equipment,
        "evidence": evidence,
    }


def analyze_youtube_video_relevance(title: str, text: str = "", channel_name: str = "") -> dict:
    result = analyze_vertical_transportation_relevance(title, text, channel_name)
    if not result["relevant"]:
        return result
    corpus = " ".join(str(value or "") for value in (title, text))
    reporting_detail = _YOUTUBE_REPORTING_DETAIL.search(corpus)
    reporting_channel = _YOUTUBE_REPORTING_CHANNEL.search(channel_name or "")
    specific_detail = _YOUTUBE_SPECIFIC_REPORT_DETAIL.search(corpus)
    corroborating_report = _YOUTUBE_CORROBORATING_REPORT.search(corpus)
    if not reporting_channel and not (specific_detail and corroborating_report):
        return {
            **result,
            "relevant": False,
            "reason": "youtube_reporting_channel_not_verifiable",
            "evidence": [],
        }
    if not reporting_detail:
        return {
            **result,
            "relevant": False,
            "reason": "youtube_report_lacks_verifiable_incident_details",
            "evidence": [],
        }
    return {
        **result,
        "evidence": [
            *result["evidence"],
            *(
                [f"reporting_channel:{channel_name.strip()}"]
                if reporting_channel and channel_name.strip()
                else []
            ),
            *(
                [f"corroborating_report:{corroborating_report.group(0)}"]
                if corroborating_report and not reporting_channel
                else []
            ),
            *(
                [f"specific_report_detail:{specific_detail.group(0)}"]
                if specific_detail
                else []
            ),
            f"report_detail:{reporting_detail.group(0)}",
        ],
    }


def is_vertical_transportation_news(title: str, text: str = "", metadata: str = "") -> bool:
    return analyze_vertical_transportation_relevance(title, text, metadata)["relevant"]
