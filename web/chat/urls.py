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
    path("api/dashboard/checks", views.ChecksView.as_view()),
    path("api/dashboard/history", views.HistoryView.as_view()),
    path("api/dashboard/finding", views.FindingStateView.as_view()),
    path("api/dashboard/forecast", views.ForecastView.as_view()),
    path("api/dashboard/report", views.ReportView.as_view()),
    path("api/rule-settings", views.RuleSettingsView.as_view()),
    path("api/budgets", views.BudgetView.as_view()),
]
