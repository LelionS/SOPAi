from django.urls import path
from . import views

app_name = 'chat'

urlpatterns = [
    path('', views.ChatView.as_view(), name='chat'),
    path('api/ask/', views.ChatAPIView.as_view(), name='api_ask'),
    path('api/clear/', views.ClearChatView.as_view(), name='api_clear'),
    path('api/health/', views.HealthView.as_view(), name='health'),
]
