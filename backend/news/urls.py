from django.urls import path

from news import views

urlpatterns = [
    path("", views.news_list, name="news-list"),
    path("health/", views.news_health, name="news-health"),
    path("status/", views.news_status, name="news-status"),
    path("refresh/", views.news_refresh, name="news-refresh"),
]
