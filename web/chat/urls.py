from django.urls import path

from . import views

urlpatterns = [
    path("", views.chat_page, name="chat"),
    path("api/onboard", views.OnboardView.as_view()),
    path("api/chat", views.ChatView.as_view()),
    path("api/recommendations", views.RecommendationsView.as_view()),
]
