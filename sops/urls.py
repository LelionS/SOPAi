from django.urls import path
from . import views

urlpatterns = [
    # Auth
    path('login/',    views.login_view,    name='login'),
    path('logout/',   views.logout_view,   name='logout'),
    path('register/', views.register_view, name='register'),

    # Pages
    path('',               views.index,         name='index'),
    path('sops/',          views.sop_list,       name='sop_list'),
    path('sops/<int:pk>/', views.sop_detail,     name='sop_detail'),
    path('sops/<int:pk>/pdf/', views.serve_sop_pdf, name='serve_sop_pdf'),
    path('history/',       views.query_history,  name='query_history'),

    # API
    path('api/upload/',               views.upload_sop,          name='upload_sop'),
    path('api/ask/',                  views.ask,                 name='ask'),
    path('api/ask/stream/',           views.ask_stream,          name='ask_stream'),
    path('api/status/<int:pk>/',      views.doc_status,          name='doc_status'),
    path('api/delete/<int:pk>/',      views.delete_sop,          name='delete_sop'),
    path('api/ollama/',               views.ollama_status,       name='ollama_status'),
    path('api/stats/',                views.api_stats,           name='api_stats'),
    path('api/history/',              views.api_history,         name='api_history'),
    path('api/history/<int:pk>/del/', views.delete_history_item, name='delete_history_item'),
    path('api/docs/',                 views.api_docs_list,       name='api_docs_list'),
]
