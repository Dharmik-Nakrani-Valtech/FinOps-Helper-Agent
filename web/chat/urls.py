from django.urls import path

from . import views

urlpatterns = [
    path("", views.chat_page, name="chat"),
    path("api/onboard", views.OnboardView.as_view()),
    path("api/chat", views.ChatView.as_view()),
    path("api/recommendations", views.RecommendationsView.as_view()),
    path("api/dashboard/spend", views.SpendView.as_view()),
    path("api/dashboard/trend", views.TrendView.as_view()),
    path("api/dashboard/resources", views.ResourcesView.as_view()),
    path("api/dashboard/inventory", views.InventoryView.as_view()),
    path("api/dashboard/metrics", views.MetricsView.as_view()),
]
