from datetime import datetime

from django.utils import timezone
from rest_framework import serializers


class IncidentSerializer(serializers.Serializer):
    fatal = serializers.BooleanField()
    injuries = serializers.BooleanField()
    classification = serializers.CharField()
    fatal_evidence = serializers.ListField(child=serializers.CharField())
    injury_evidence = serializers.ListField(child=serializers.CharField())
    trapped_rescue = serializers.BooleanField(required=False)
    other_accident = serializers.BooleanField(required=False)
    primary_category = serializers.CharField(required=False)
    categories = serializers.ListField(child=serializers.CharField(), required=False)
    classification_basis = serializers.CharField(required=False)
    trapped_evidence = serializers.ListField(child=serializers.CharField(), required=False)
    other_accident_evidence = serializers.ListField(child=serializers.CharField(), required=False)
    provider_evidence = serializers.ListField(child=serializers.CharField(), required=False)
    subtypes = serializers.ListField(child=serializers.CharField(), required=False)
    subtype_evidence = serializers.DictField(required=False)


class ArticleSerializer(serializers.Serializer):
    source = serializers.CharField()
    feed_source = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    title = serializers.CharField()
    url = serializers.URLField()
    published_at = serializers.DateTimeField(allow_null=True)
    source_seen_at = serializers.DateTimeField(allow_null=True, required=False)
    date_basis = serializers.CharField(required=False)
    published_on = serializers.SerializerMethodField()
    publication_precision = serializers.SerializerMethodField()
    summary = serializers.CharField(allow_blank=True)
    body = serializers.CharField(allow_blank=True, required=False)
    retrieved_at = serializers.DateTimeField()
    image_url = serializers.URLField(allow_blank=True, required=False)
    image_urls = serializers.ListField(
        child=serializers.URLField(),
        required=False,
    )
    video_url = serializers.URLField(allow_blank=True, required=False)
    video_type = serializers.CharField(allow_blank=True, required=False)
    video_id = serializers.CharField(allow_blank=True, required=False)
    channel_name = serializers.CharField(allow_blank=True, required=False)
    language = serializers.CharField(allow_blank=True, required=False)
    translated_title = serializers.CharField(allow_blank=True, required=False)
    translated_summary = serializers.CharField(allow_blank=True, required=False)
    translation_source_language = serializers.CharField(allow_blank=True, required=False)
    translation_target_language = serializers.CharField(allow_blank=True, required=False)
    translation_provider = serializers.CharField(allow_blank=True, required=False)
    country = serializers.CharField(allow_blank=True, required=False)
    location = serializers.CharField(allow_blank=True, required=False)
    verification_status = serializers.CharField(
        allow_blank=True,
        required=False,
    )
    relevance_evidence = serializers.ListField(child=serializers.CharField(), required=False)
    related_sources = serializers.ListField(child=serializers.DictField(), required=False)
    discovery_provider = serializers.CharField(allow_blank=True, required=False)
    incident = IncidentSerializer()

    def get_published_on(self, article):
        if article.get("published_on"):
            return article["published_on"]
        published_at = datetime.fromisoformat(article["published_at"])
        return timezone.localtime(published_at).date().isoformat()

    def get_publication_precision(self, article):
        if article.get("date_basis") == "source_seen_at":
            return "source_seen_date"
        return "time" if article.get("published_at") else "date"


class SourceStatusSerializer(serializers.Serializer):
    name = serializers.CharField()
    domain = serializers.CharField(allow_null=True)
    endpoint = serializers.CharField(allow_null=True)
    enabled = serializers.BooleanField()
    method = serializers.CharField()
    status = serializers.CharField()
    limitation = serializers.CharField(allow_blank=True)
    last_attempt_at = serializers.DateTimeField(allow_null=True)
    last_success_at = serializers.DateTimeField(allow_null=True)
    last_http_status = serializers.IntegerField(allow_null=True)
    parsed_successfully = serializers.BooleanField(allow_null=True)
    discovered_count = serializers.IntegerField()
    eligible_count = serializers.IntegerField()
    diagnostics = serializers.DictField(required=False, allow_null=True)
    rejected_reasons = serializers.DictField(child=serializers.IntegerField(), required=False, allow_null=True)
    diagnostics_updated_at = serializers.DateTimeField(allow_null=True, required=False)
    diagnostics_scope = serializers.CharField(required=False)
    error = serializers.CharField(allow_blank=True)
