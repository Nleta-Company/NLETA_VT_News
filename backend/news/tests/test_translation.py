from unittest.mock import patch

from deep_translator.exceptions import TooManyRequests, TranslationNotFound
from django.test import SimpleTestCase

import news.services.translation as translation
from news.services.translation import (
    TranslationProviderError,
    _translation_cache_key,
    translate_article,
)


class TranslationTests(SimpleTestCase):
    def setUp(self):
        translation._translate_text.cache_clear()
        translation._translation_cooldown_until = 0.0
        translation._next_translation_request_at = 0.0
        for key in translation._translation_metrics:
            translation._translation_metrics[key] = 0
        if translation.TRANSLATION_CACHE_PATH.exists():
            translation.TRANSLATION_CACHE_PATH.unlink()

    def test_translation_cache_key_is_stable_and_language_pair_specific(self):
        first = _translation_cache_key("Lift accident", "hi", "en")
        second = _translation_cache_key("Lift accident", "hi", "en")
        gujarati = _translation_cache_key("Lift accident", "gu", "en")
        self.assertEqual(first, second)
        self.assertNotEqual(first, gujarati)

    def test_english_original_is_not_sent_for_duplicate_translation(self):
        article = {"title": "Elevator modernization", "summary": "Project update", "language": "en-IN"}
        with patch("news.services.translation.GoogleTranslator") as translator:
            result = translate_article(article)
        self.assertIsNone(result)
        translator.assert_not_called()

    def test_ascii_title_without_language_metadata_is_not_sent_for_translation(self):
        with patch("news.services.translation.GoogleTranslator") as translator:
            result = translate_article({
                "title": "Lift modernization\u2014open now 🚀",
            })
        self.assertIsNone(result)
        translator.assert_not_called()

    def test_non_english_translation_translates_only_the_title_and_preserves_summary(self):
        article = {
            "title": "लिफ्ट दुर्घटना में कर्मचारी की मौत",
            "summary": "स्थापना के दौरान हादसा हुआ।",
            "language": "Hindi",
        }
        with patch("news.services.translation.GoogleTranslator") as translator:
            translator.return_value.translate.side_effect = [
                "Worker dies in lift accident",
                "The accident occurred during installation.",
            ]
            translated = translate_article(article)

        assert translated is not None
        self.assertEqual(article["title"], "लिफ्ट दुर्घटना में कर्मचारी की मौत")
        self.assertEqual(article["summary"], "स्थापना के दौरान हादसा हुआ।")
        self.assertEqual(translated["translated_title"], "Worker dies in lift accident")
        self.assertEqual(
            translated["translated_summary"],
            "The accident occurred during installation.",
        )
        self.assertEqual(translated["translation_source_language"], "Hindi")
        self.assertEqual(translator.call_count, 2)
        self.assertEqual(
            [call.args[0] for call in translator.return_value.translate.call_args_list],
            [article["title"], article["summary"]],
        )

    def test_repeated_titles_use_the_translation_cache(self):
        article = {"title": "Escalator project announced", "language": "French"}
        translated_title = "Escalator project announced"
        with patch("news.services.translation.GoogleTranslator") as translator:
            translator.return_value.translate.return_value = translated_title
            translate_article(article)
            translate_article(article)
        translator.assert_called_once_with(source="auto", target="en")
        translator.return_value.translate.assert_called_once_with(article["title"])

    def test_translation_provider_errors_are_reported(self):
        with (
            patch("news.services.translation.GoogleTranslator") as translator,
        ):
            translator.return_value.translate.side_effect = TranslationNotFound("headline")
            with patch.object(
                translation._fallback_providers[0],
                "translate",
                side_effect=TranslationProviderError("MyMemory unavailable"),
            ):
                with self.assertRaisesRegex(
                    TranslationProviderError,
                    "Google Translate request failed|MyMemory",
                ):
                    translate_article({"title": "Titre en français", "language": "fr"})

    def test_google_rate_limit_pauses_requests_instead_of_retrying_each_title(self):
        with (
            patch("news.services.translation._translation_cooldown_until", 0.0),
            patch("news.services.translation._next_translation_request_at", 0.0),
            patch("news.services.translation.time.monotonic", return_value=1000.0),
            patch("news.services.translation.time.sleep"),
            patch("news.services.translation.GoogleTranslator") as translator,
        ):
            translator.return_value.translate.side_effect = TooManyRequests()
            with patch.object(
                translation._fallback_providers[0],
                "translate",
                return_value="English fallback",
            ) as fallback:
                result = translate_article({"title": "Titre limité", "language": "fr"})

        self.assertEqual(result["translated_title"], "English fallback")
        self.assertEqual(translator.return_value.translate.call_count, 1)
        fallback.assert_called_once_with("Titre limité", "fr")

    def test_google_requests_are_spaced_to_avoid_bursting_the_provider(self):
        with (
            patch("news.services.translation._translation_cooldown_until", 0.0),
            patch("news.services.translation._next_translation_request_at", 0.0),
            patch(
                "news.services.translation.time.monotonic",
                side_effect=(1000.0, 1000.0, 1000.25, 1000.25),
            ),
            patch("news.services.translation.time.sleep") as sleep,
            patch("news.services.translation.GoogleTranslator") as translator,
        ):
            translator.return_value.translate.return_value = "English title"
            translate_article({"title": "Titre un", "language": "fr"})
            translate_article({"title": "Titre deux", "language": "fr"})

        sleep.assert_called_once_with(0.75)
        self.assertEqual(translator.return_value.translate.call_count, 2)
