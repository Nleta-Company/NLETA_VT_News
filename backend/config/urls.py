from django.urls import include, path

urlpatterns = [path("api/news/", include("news.urls"))]
