from django.test import SimpleTestCase

from news.services.incident_classifier import classify_incident


class IncidentClassifierTests(SimpleTestCase):
    def test_incident_subtypes_capture_human_safety_scenarios(self):
        cases = (
            ("Passenger trapped with hand caught in lift door", "entrapment"),
            ("Passengers stranded inside stopped elevator", "stranded"),
            ("Passenger fell after losing balance on escalator", "fall_or_slip"),
            ("Worker crushed by closing lift door", "door_incident"),
            ("Elevator made sudden jerk and cable snapped", "mechanical_failure"),
            ("Firefighters rescued passengers from stalled lift", "rescue"),
            ("Lift passengers complained about frequent sudden stops", "passenger_complaint"),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                incident = classify_incident(text)
                self.assertIn(expected, incident["subtypes"])
    def test_supported_fatal_evidence(self):
        result = classify_incident("Lift worker dies after fall")
        self.assertTrue(result["fatal"])
        self.assertEqual(result["classification"], "fatal")
        self.assertTrue(result["fatal_evidence"])

    def test_supported_injury_evidence(self):
        result = classify_incident("Two passengers injured in escalator accident")
        self.assertTrue(result["injuries"])
        self.assertEqual(result["classification"], "injuries")

    def test_both_types_are_preserved(self):
        result = classify_incident("Lift accident kills one and injures two")
        self.assertTrue(result["fatal"])
        self.assertTrue(result["injuries"])
        self.assertEqual(result["classification"], "fatal_and_injuries")

    def test_common_lift_accident_injury_phrases_are_preserved(self):
        examples = (
            "Passenger suffered a cut in a lift accident",
            "A visitor lost balance and fell inside the lift",
            "Escalator fall left a child bleeding",
        )
        for text in examples:
            with self.subTest(text=text):
                result = classify_incident(text)
                self.assertTrue(result["injuries"])

    def test_entrapment_alone_is_a_rescue_category_not_an_injury_or_fatality(self):
        result = classify_incident("Passengers trapped in lift for 20 minutes")
        self.assertFalse(result["fatal"])
        self.assertFalse(result["injuries"])
        self.assertEqual(result["classification"], "trapped_rescue")

    def test_negated_injury_does_not_cancel_fatal_evidence(self):
        result = classify_incident("Passenger dies in lift accident", "No injuries were reported, but one passenger died.")
        self.assertTrue(result["fatal"])
        self.assertFalse(result["injuries"])

    def test_negated_and_hypothetical_language_is_not_classified(self):
        for text in ("No one was killed.", "The failure could have killed someone.", "A death was alleged but remains unconfirmed."):
            with self.subTest(text=text):
                self.assertEqual(classify_incident("Lift safety report", text)["classification"], "unconfirmed")

    def test_historical_incident_is_not_misattributed_to_a_new_update(self):
        result = classify_incident("New lift safety rules published", "The rules follow a fatal incident several years ago.")
        self.assertEqual(result["classification"], "unconfirmed")

    def test_trapped_rescue_is_a_distinct_category(self):
        result = classify_incident("Passengers trapped in elevator", "Firefighters rescued both passengers.")
        self.assertTrue(result["trapped_rescue"])
        self.assertIn("trapped_rescue", result["categories"])
        self.assertEqual(result["primary_category"], "trapped_rescue")

    def test_injuries_take_priority_over_trapped_when_both_are_reported(self):
        result = classify_incident(
            "Passengers trapped in elevator; two passengers injured",
            "Rescuers freed both passengers, and two passengers were hospitalized.",
        )
        self.assertEqual(result["primary_category"], "injuries")
        self.assertEqual(result["categories"][:2], ["injuries", "trapped_rescue"])

    def test_other_accident_and_non_accident_industry_news_are_distinguished(self):
        accident = classify_incident("Escalator malfunctions at station")
        industry = classify_incident("New lift modernization contract announced")
        self.assertEqual(accident["primary_category"], "other_accident")
        self.assertTrue(accident["other_accident"])
        self.assertEqual(industry["primary_category"], "industry_news")

    def test_multilingual_incident_terms_are_classified(self):
        fatal = classify_incident("Un hombre murió en un ascensor")
        trapped = classify_incident("Personen im Aufzug eingeschlossen")
        injured = classify_incident("Una mujer resultó herida en la escalera mecánica")
        hindi_fatal = classify_incident("लिफ्ट हादसे में मौत")
        arabic_fatal = classify_incident("مصعد تسبب في وفاة عامل")
        self.assertEqual(fatal["primary_category"], "fatal")
        self.assertEqual(trapped["primary_category"], "trapped_rescue")
        self.assertEqual(injured["primary_category"], "injuries")
        self.assertEqual(hindi_fatal["primary_category"], "fatal")
        self.assertEqual(arabic_fatal["primary_category"], "fatal")
