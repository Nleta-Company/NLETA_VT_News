from django.test import SimpleTestCase

from news.services.incident_classifier import classify_incident
from news.services.relevance import (
    analyze_vertical_transportation_relevance,
    analyze_youtube_video_relevance,
    is_vertical_transportation_news,
)
from news.services.deduplicator import deduplicate_articles


class RelevanceTests(SimpleTestCase):
    def test_lift_safety_news_is_relevant(self):
        self.assertTrue(is_vertical_transportation_news("Lift inspection rules updated", "New elevator safety standards apply."))

    def test_lift_accident_is_relevant(self):
        self.assertTrue(is_vertical_transportation_news("Lift accident in a residential tower", "A resident was trapped in the lift cabin."))

    def test_equipment_mentioned_only_in_article_body_is_relevant(self):
        title = "Passengers rescued after sudden stoppage"
        body = "People were evacuated from a moving walkway after it stopped abruptly."
        self.assertTrue(is_vertical_transportation_news(title, body))
        incident = classify_incident(title, body)
        self.assertTrue(incident["trapped_rescue"])

    def test_equipment_near_miss_is_classified_as_other_accident_not_fatality(self):
        title = "Near miss after sudden stoppage at station"
        body = "A travelator stopped suddenly; passengers avoided injury."
        self.assertTrue(is_vertical_transportation_news(title, body))
        incident = classify_incident(title, body)
        self.assertTrue(incident["other_accident"])
        self.assertFalse(incident["fatal"])
        self.assertFalse(incident["injuries"])

    def test_verified_archived_escalator_headline_passes_relevance_and_injury_checks(self):
        title = "Delhi: Escalator at Metro station goes in reverse, 4 injured"
        self.assertTrue(is_vertical_transportation_news(title))
        self.assertTrue(classify_incident(title)["injuries"])

    def test_verified_hindu_walkalator_report_is_relevant_without_incident_classification(self):
        title = "Chennai Metro Rail\u2019s Phase II stations plagued by minor leakages"
        summary = "Chennai Metro Phase II faces minor leakages and information display glitches at several stations after rains, persisting from Phase I."
        article_body_context = "Minor leakages were reported in passenger footfall areas such as the walkalator, staircase, and ticketing areas."
        self.assertTrue(is_vertical_transportation_news(title, f"{summary} {article_body_context}"))
        incident = classify_incident(title, summary)
        self.assertFalse(incident["fatal"])
        self.assertFalse(incident["injuries"])

    def test_oem_announcement_needs_vertical_transportation_context(self):
        self.assertTrue(is_vertical_transportation_news(
            "KONE announces elevator modernization programme for installed base"
        ))
        self.assertFalse(is_vertical_transportation_news("KONE reports quarterly profit"))

    def test_escalator_project_is_relevant(self):
        self.assertTrue(is_vertical_transportation_news("Metro station adds new escalators"))

    def test_publisher_lift_and_funicular_access_project_is_relevant_industry_news(self):
        title = "Shimla: Lifts, funicular rail to ease access to The Ridge"
        article_body = (
            "A lift facility is being constructed from Lakkar Bazar bus stand "
            "to Rivoli Market as part of the Smart City project."
        )
        self.assertTrue(is_vertical_transportation_news(title, article_body))
        self.assertFalse(is_vertical_transportation_news(
            "Binance lifts withdrawal suspension after a crypto heist"
        ))

    def test_publisher_metadata_does_not_make_market_lift_headline_relevant(self):
        result = analyze_vertical_transportation_relevance(
            "FPI buying lifts markets to new highs",
            metadata="Business Standard",
        )

        self.assertFalse(result["relevant"])
        self.assertEqual(result["reason"], "no_incident_or_industry_context")

    def test_vertical_transportation_context_accepts_emergency_communication_reports(self):
        result = analyze_vertical_transportation_relevance(
            "Building owners urged to check lift emergency communications"
        )

        self.assertTrue(result["relevant"], result["reason"])

    def test_trade_publisher_vt_abbreviation_is_recognized_with_vertical_context(self):
        result = analyze_vertical_transportation_relevance(
            "Interview discusses new metro and railway project",
            "Providing VT for metro and railway projects.",
            metadata="Elevator World India",
        )

        self.assertTrue(result["relevant"], result["reason"])

    def test_vt_abbreviation_from_untrusted_metadata_is_not_equipment_evidence(self):
        result = analyze_vertical_transportation_relevance(
            "Interview discusses new metro and railway project",
            "Providing VT for metro and railway projects.",
            metadata="Local News",
        )

        self.assertFalse(result["relevant"])

    def test_defective_elevator_scandal_is_relevant_industry_news(self):
        result = analyze_vertical_transportation_relevance(
            "Hong Kong hospital faces lift scandal over defective equipment"
        )

        self.assertTrue(result["relevant"], result["reason"])

    def test_historic_elevator_repair_is_not_rejected_as_generic_history(self):
        result = analyze_vertical_transportation_relevance(
            "Hippodrome elevator, Florida's oldest, down for repairs"
        )

        self.assertTrue(result["relevant"], result["reason"])

    def test_gujarati_road_crash_without_vertical_transportation_is_irrelevant(self):
        result = analyze_vertical_transportation_relevance(
            "ઉત્તરાખંડમાં દર્દનાક અકસ્માત! 300 ફૂટ ઊંડી ખીણમાં વાહન પડતાં "
            "ડ્રાઈવર સહિત 8 મહિલાઓના મોત"
        )

        self.assertFalse(result["relevant"])

    def test_standalone_equipment_words_need_context(self):
        for title in (
            "Elevator",
            "Escalator",
            "مصعد",
            "エレベーター",
            "엘리베이터",
            "эскалатор",
            "एस्केलेटर",
            "લિફ્ટ",
        ):
            with self.subTest(title=title):
                result = analyze_vertical_transportation_relevance(title)
                self.assertFalse(result["relevant"], result["reason"])

    def test_gujarati_lift_incident_is_relevant(self):
        result = analyze_vertical_transportation_relevance(
            "સુરતમાં લિફ્ટમાં ખામી, મુસાફરો ફસાયા",
        )

        self.assertTrue(result["relevant"])
        self.assertIn("lift_elevator", result["equipment"])

    def test_railway_coach_lifting_is_not_vertical_transportation_news(self):
        self.assertFalse(is_vertical_transportation_news(
            "No need to lift railway coaches: firm develops split brake disc"
        ))
        self.assertTrue(is_vertical_transportation_news(
            "Railway station lift installed for passengers"
        ))

    def test_all_approved_equipment_groups_are_recognized_in_article_text(self):
        for text in (
            "A lift upgrade is announced.",
            "An elevator upgrade is announced.",
            "An escalator upgrade is announced.",
            "A travelator upgrade is announced.",
            "A moving walk upgrade is announced.",
            "A moving walkway upgrade is announced.",
            "A construction hoist upgrade is announced.",
        ):
            with self.subTest(text=text):
                self.assertTrue(is_vertical_transportation_news("Infrastructure update", text))

    def test_equipment_terms_in_multiple_languages_are_recognized(self):
        for text in (
            "Ascenseur en panne.",
            "Una escalera mecánica se detuvo.",
            "Rolltreppe wird modernisiert.",
            "مصعد معطل في محطة مترو.",
            "駅にエレベーターを設置。",
            "地铁电梯发生故障。",
        ):
            with self.subTest(text=text):
                self.assertTrue(is_vertical_transportation_news("Local report", text))

    def test_unrelated_construction_is_not_relevant(self):
        self.assertFalse(is_vertical_transportation_news("New office tower opens", "The building has a new lobby and parking garage."))

    def test_ambiguous_lift_usage_is_not_enough(self):
        self.assertFalse(is_vertical_transportation_news("Government lifts a ban on imports"))
        self.assertFalse(is_vertical_transportation_news("Lift economic growth accelerates"))
        self.assertFalse(is_vertical_transportation_news("Worker dies of electrocution"))

    def test_powerlifting_bike_jcb_and_restriction_false_positives_are_rejected(self):
        examples = (
            "Powerlifting championship: athlete lifts 250 kg",
            "Weightlifting world record attempt",
            "Woman gave a bike rider lift to the station",
            "JCB used to lift an overturned dumper after road collision",
            "Government lifts restrictions on mine operations",
            "बाइक पर लिफ्ट देकर महिला को...",
            "JCB से दुर्घटनाग्रस्त वाहन को लिफ्ट किया गया",
            "Firefighters and a front-end loader lift a trapped horse from a muddy ditch",
        )
        for title in examples:
            with self.subTest(title=title):
                self.assertFalse(is_vertical_transportation_news(title))

    def test_entertainment_and_unrelated_youtube_examples_are_rejected(self):
        examples = (
            ("At 11 PM, a Girl Who Died 5 Years Ago Entered the Lift! Team Ai", "", "Team Ai"),
            ("आधी रात की लिफ्ट ने खोला मौत का रहस्य! #HorrorStory #3DCartoon", "", "GRIM 3D JITENDRA"),
            ("We could have died in lift #prank #funny #comedyshorts", "", "Ashvlogs"),
            ("Why Jumping in a Falling Elevator GUARANTEES Fatality", "Physics explanation", "HostilePhysics"),
            ("Stair climbing lowers risk of death", "Elevator instead of stairs improves heart health; fitness workout", ""),
            ("The lift slab floor pancaked in a steel beam collapse", "A historical building-construction account.", ""),
            ("How Memes Killed The Normal Elevator", "A Roblox game explained.", "Count Remy"),
            ("The Machine That Killed People for 200 Years Before One Man Fixed It", "In 1945, an elevator operator fell inside the building.", "Construction Legends"),
            ("엘리베이터 대신 계단! 심혈관질환 사망 위험 39% 낮췄다", "", "중랑방송"),
            ("Immersive Elevator Art Installation at the Frist Art Museum", "", ""),
            ("The Town's Grain Elevator Died at Harvest", "A grain elevator broke down during harvest.", "Bitter Truth"),
            ("The AI Tried: Which Escalator Part Is Fake?", "We used a stock clip to fake escalator mechanics.", "The AI Tried"),
            ("Waluigi dies on a malfunctioning escalator", "Original game character compilation.", "ShiftaVerse"),
            ("Lift vs. Power: Fatal Mistake on Flight AI171", "Aviation analysis of the aircraft crash.", "Anh Hai Cu B"),
            ("Police stuck in elevator trolled.", "", "Purr Pop News"),
            ("Firefighters Troll Trapped Police Officers in Elevator! #Shorts #News #Entertainment #Trending #Viral", "", "Buzz Sphere"),
        )
        for title, summary, channel in examples:
            with self.subTest(title=title):
                self.assertFalse(is_vertical_transportation_news(title, summary, channel))
                incident = classify_incident(title, summary, metadata=channel)
                self.assertEqual(incident["primary_category"], "industry_news")
                self.assertFalse(incident["fatal"])
                self.assertFalse(incident["injuries"])
                self.assertFalse(incident["trapped_rescue"])

    def test_general_steel_beam_injury_is_not_classified_as_a_vt_incident(self):
        incident = classify_incident(
            "Worker injured by falling steel beam",
            "A worker was hospitalized after a steel beam fell at a construction site.",
        )
        self.assertEqual(incident["primary_category"], "industry_news")
        self.assertFalse(incident["injuries"])

    def test_forklift_and_steel_beam_workplace_injuries_are_not_vt_incidents(self):
        examples = (
            (
                "Bed springs company fined after worker injured in warehouse collision",
                "A ride-on pallet truck collided with a fork lift truck. A 20-year-old worker suffered fractures. Every year, workplace transport accidents result in people being killed.",
            ),
            (
                "Half-a-million pound fine after worker suffers 40 per cent burns",
                "A steel beam fell into molten zinc. Damaged chains used to lift the heavy steel beam caused the incident.",
            ),
        )
        for title, summary in examples:
            with self.subTest(title=title):
                self.assertFalse(is_vertical_transportation_news(title, summary))
                incident = classify_incident(title, summary)
                self.assertEqual(incident["primary_category"], "industry_news")
                self.assertFalse(incident["fatal"])
                self.assertFalse(incident["injuries"])

    def test_cached_goa_electrocution_title_is_not_fatal_without_death_evidence(self):
        incident = classify_incident(
            "Man electrocuted while installing new lift in Canacona CHC",
            "Man electrocuted while installing new lift in Canacona CHC.",
        )
        self.assertTrue(is_vertical_transportation_news(
            "Man electrocuted while installing new lift in Canacona CHC"
        ))
        self.assertFalse(incident["fatal"])
        self.assertEqual(incident["primary_category"], "other_accident")

    def test_genuine_japanese_fatal_report_and_trapped_rescue_are_retained(self):
        japanese_title = "エレベーターに挟まれ男性作業員（67）が死亡　奈良・天理市"
        japanese_summary = "男性がエレベーターと壁の間に体を挟まれて死亡しました。"
        self.assertTrue(is_vertical_transportation_news(japanese_title, japanese_summary))
        japanese_incident = classify_incident(japanese_title, japanese_summary)
        self.assertTrue(japanese_incident["fatal"])
        self.assertEqual(japanese_incident["primary_category"], "fatal")

        rescue_title = "Passengers trapped in a stalled escalator rescued by firefighters"
        self.assertTrue(is_vertical_transportation_news(rescue_title))
        rescue_incident = classify_incident(rescue_title)
        self.assertTrue(rescue_incident["trapped_rescue"])
        self.assertEqual(rescue_incident["primary_category"], "trapped_rescue")

    def test_genuine_gujarati_lift_fatality_is_classified_as_fatal(self):
        title = "Ahmedabad Narol Lift Accident LIVE | લીફ્ટમાં ચડતાં પહેલાં સાવધાન, બાળકનું મોત | 12 Year Old Boy"
        incident = classify_incident(title)
        self.assertTrue(incident["fatal"])
        self.assertEqual(incident["primary_category"], "fatal")

    def test_youtube_incidents_require_news_source_and_report_detail(self):
        examples = (
            (
                "エレベーターに挟まれ男性作業員（67）が死亡　奈良・天理市",
                "男性がエレベーターと壁の間に体を挟まれて死亡しました。",
                "ANNnewsCH",
            ),
            (
                "Passengers trapped in a stalled escalator rescued by firefighters",
                "Firefighters rescued passengers from a stalled escalator.",
                "Regional News",
            ),
            (
                "Man electrocuted while installing new lift in Canacona CHC",
                "Man electrocuted while installing new lift at Canacona Community Health Centre.",
                "In Goa 24x7",
            ),
        )
        for title, description, channel in examples:
            with self.subTest(title=title):
                result = analyze_youtube_video_relevance(title, description, channel)
                self.assertTrue(result["relevant"], result["reason"])
                self.assertTrue(any(
                    item.startswith(("reporting_channel:", "specific_report_detail:"))
                    for item in result["evidence"]
                ))
                self.assertTrue(any(item.startswith("report_detail:") for item in result["evidence"]))

        rejected_examples = (
            (
                "Trapped in an Elevator for 24 Hours. #Shorts",
                "What would you do for 24 hours stuck in an elevator?",
                "Chol Atem Juach",
            ),
            (
                "The Businessman Trapped in an Elevator With a Stranger Who Knew His Biggest Secret",
                "A fictional story about a businessman and a stranger.",
                "Drama Loom",
            ),
            (
                "MultiDrone Swarm Heavy Lift: Ideal for Emergency Rescue",
                "Heavy-lift drone technology for emergency logistics.",
                "TristaZhong-smartproducts",
            ),
            (
                "Firefighters rescue 70 year old man out of a stuck elevator",
                "",
                "F.T.B. Entertainment",
            ),
        )
        for title, description, channel in rejected_examples:
            with self.subTest(title=title):
                result = analyze_youtube_video_relevance(title, description, channel)
                self.assertFalse(result["relevant"])
                self.assertIn(
                    result["reason"],
                    {
                        "entertainment_or_fiction",
                        "non_vertical_use_of_lift",
                        "youtube_reporting_channel_not_verifiable",
                        "youtube_report_lacks_verifiable_incident_details",
                    },
                )

    def test_youtube_report_with_specific_official_corroboration_does_not_require_known_channel(self):
        result = analyze_youtube_video_relevance(
            "Worker injured after escalator stopped suddenly in Osaka",
            "Firefighters said the 34-year-old passenger was hospitalized.",
            "Channel 7",
        )
        self.assertTrue(result["relevant"], result["reason"])
        self.assertTrue(any(
            evidence.startswith("corroborating_report:Firefighters")
            for evidence in result["evidence"]
        ))
        self.assertIn("report_detail:injured", result["evidence"])

    def test_youtube_unverified_channel_without_official_corroboration_remains_rejected(self):
        result = analyze_youtube_video_relevance(
            "Worker injured after escalator stopped suddenly in Osaka",
            "A 34-year-old passenger was hospitalized.",
            "Channel 7",
        )
        self.assertFalse(result["relevant"])
        self.assertEqual(result["reason"], "youtube_reporting_channel_not_verifiable")

    def test_youtube_history_creator_channels_need_verifiable_reporting_identity(self):
        examples = (
            (
                "One Dropped Match Killed 31 People Under King's Cross Station",
                "A single dropped match on a wooden escalator sparked a fire that killed 31 people.",
                "Whenabouts",
            ),
            (
                "The Escalator That Wouldn't Stop (Moscow, 1982)",
                "An escalator at Aviamotornaya station ran away with about 100 people on it. 8 died.",
                "The Failure Record",
            ),
            (
                "The Elevator That Suddenly Fell From the 20th Floor",
                "The 1993 Java Road hoist disaster killed 12 people when a construction hoist fell.",
                "DeepWake",
            ),
        )
        for title, description, channel in examples:
            with self.subTest(channel=channel):
                result = analyze_youtube_video_relevance(title, description, channel)
                self.assertFalse(result["relevant"])
                self.assertEqual(result["reason"], "youtube_reporting_channel_not_verifiable")

    def test_ambiguous_lift_with_technical_context_is_relevant(self):
        self.assertTrue(is_vertical_transportation_news("Lift permit inspection delayed", "Safety checks at the shaft are pending."))

    def test_lifted_word_does_not_match(self):
        self.assertFalse(is_vertical_transportation_news("Team lifted the trophy in final"))

    def test_lifting_a_policy_restriction_does_not_match_unrelated_safety_text(self):
        self.assertFalse(is_vertical_transportation_news("Government lifts a ban on imports", "The policy included a safety review."))

    def test_verified_bangkok_freight_lift_fatal_lead_passes_relevance_and_fatal_classification(self):
        title = "Snapped Freight Lift Cable Results in Death for 49-Year-Old Worker in Bangkok"
        summary = "A freight lift cable snapped in Bangkok, fatally crushing a 49-year-old worker while a colleague suffered a broken leg."
        self.assertTrue(is_vertical_transportation_news(title, summary))
        incident = classify_incident(title, summary)
        self.assertTrue(incident["fatal"])
        self.assertTrue(incident["injuries"])
        self.assertEqual(incident["classification"], "fatal_and_injuries")

    def test_goa_electrocution_fatality_matches_lift_installation_context_outside_headline(self):
        title = "Worker dies of electrocution during electrical work at Canacona health centre"
        body = (
            "32-year-old Yeshwant Gaonkar reportedly died on October 30, 2026, "
            "during lift-installation and related electrical work at Canacona "
            "Community Health Centre in Goa."
        )
        self.assertTrue(is_vertical_transportation_news(title, body))
        incident = classify_incident(title, body)
        self.assertTrue(incident["fatal"])
        self.assertEqual(incident["primary_category"], "fatal")
        self.assertEqual(incident["classification_basis"], "automated_keyword_match")

    def test_provider_search_category_is_not_treated_as_article_evidence(self):
        incident = classify_incident(
            "Electrical work at Canacona health centre investigated",
            provider_category="fatal",
            provider_full_text_match=True,
        )
        self.assertFalse(incident["fatal"])
        self.assertEqual(incident["primary_category"], "industry_news")
        self.assertIn("discovery metadata, not report evidence", incident["provider_evidence"][0])

    def test_verified_cpsc_elevator_recall_lead_passes_relevance(self):
        title = "SUNS International Recalls Residential Elevator Interlock Switches Due to Fall and Crushing Hazard; Risk of Death or Serious Injury"
        summary = "The recall involves interlock switches used in residential elevators. No injuries have been reported."
        self.assertTrue(is_vertical_transportation_news(title, summary))
        incident = classify_incident(title, summary)
        self.assertFalse(incident["fatal"])
        self.assertFalse(incident["injuries"])

    def test_consumer_goods_imported_by_elevator_company_is_rejected(self):
        title = "NewCosplay Children's Sleepwear Recalled Due to Violation of Federal Flammability Standards and Burn Hazard; Imported by Shanghai Xunao Elevator"
        summary = "This recall involves children's sleepwear imported by Shanghai Xunao Elevator."
        self.assertFalse(is_vertical_transportation_news(title, summary))

    def test_leia_standards_announcement_is_relevant(self):
        title = "BSI publishes BS 8486-10:2026"
        summary = "BSI publishes new standard for examination and testing of evacuation lifts."
        self.assertTrue(is_vertical_transportation_news(title, summary))

    def test_cross_source_same_incident_is_consolidated_with_links_and_distinct_events_remain(self):
        first = {
            "source": "Regional Daily",
            "feed_source": "RSS",
            "title": "Canacona worker dies during lift installation",
            "summary": "A worker died during lift installation at Canacona Community Health Centre.",
            "url": "https://regional.example/goa/canacona-worker-dies?utm_source=rss",
            "published_on": "2026-10-30",
            "country": "India",
            "location": "Canacona",
            "incident": {"primary_category": "fatal", "fatal_evidence": ["worker died"]},
        }
        second = {
            "source": "Local TV",
            "feed_source": "YouTube Data API",
            "title": "Worker electrocuted while installing lift at Canacona health centre",
            "summary": "The lift installation electrocution happened at Canacona Community Health Centre.",
            "url": "https://www.youtube.com/watch?v=canacona-report",
            "video_id": "canacona-report",
            "published_on": "2026-10-29",
            "country": "India",
            "location": "Canacona",
            "incident": {"primary_category": "fatal", "fatal_evidence": ["worker died"]},
        }
        other_event = {
            **first,
            "source": "Metro News",
            "title": "Another worker dies in a lift accident at a Delhi hospital",
            "summary": "A worker died in a separate lift accident at a Delhi hospital.",
            "url": "https://metro.example/delhi/lift-accident",
            "location": "Delhi",
        }
        consolidated = deduplicate_articles([first, second, other_event])
        self.assertEqual(len(consolidated), 2)
        canacona = next(item for item in consolidated if "Canacona" in item["title"])
        self.assertEqual(len(canacona["related_sources"]), 2)
        self.assertEqual(
            {item["url"] for item in canacona["related_sources"]},
            {first["url"], second["url"]},
        )

    def test_youtube_coverage_with_conflicting_categories_consolidates_by_date_location_and_details(self):
        fatal_report = {
            "source": "Prudent Media Goa",
            "feed_source": "YouTube Data API",
            "title": "Fatal Electrocution At Canacona Health Centre",
            "summary": "A 33-year-old worker died during lift installation at Canacona Health Centre.",
            "url": "https://www.youtube.com/watch?v=goa-fatal-report",
            "video_id": "goa-fatal-report",
            "published_on": "2026-10-30",
            "incident": {"primary_category": "fatal", "fatal_evidence": ["worker died"]},
        }
        incident_report = {
            "source": "In Goa 24x7",
            "feed_source": "YouTube Data API",
            "title": "Man electrocuted while installing new lift in Canacona CHC",
            "summary": "Electrocution during lift installation work at Canacona CHC.",
            "url": "https://www.youtube.com/watch?v=goa-incident-report",
            "video_id": "goa-incident-report",
            "published_on": "2026-10-30",
            "incident": {"primary_category": "other_accident"},
        }
        consolidated = deduplicate_articles([fatal_report, incident_report])
        self.assertEqual(len(consolidated), 1)
        self.assertEqual(consolidated[0]["incident"]["primary_category"], "fatal")
        self.assertEqual(len(consolidated[0]["related_sources"]), 2)

    def test_similar_same_day_reports_without_shared_incident_evidence_stay_separate(self):
        first = {
            "source": "Regional Daily",
            "title": "Worker injured after lift falls at building floor 3",
            "url": "https://regional.example/incident/floor-3",
            "published_on": "2026-10-30",
            "incident": {"primary_category": "injuries"},
        }
        second = {
            "source": "Metro News",
            "title": "Another worker injured after lift drops at building floor 7",
            "url": "https://metro.example/incident/floor-7",
            "published_on": "2026-10-30",
            "incident": {"primary_category": "injuries"},
        }
        self.assertEqual(len(deduplicate_articles([first, second])), 2)
