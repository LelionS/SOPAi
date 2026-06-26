from django.contrib import admin
from .models import ChatSession, ChatMessage


@admin.register(ChatSession)
class ChatSessionAdmin(admin.ModelAdmin):
    list_display = ['session_key', 'message_count', 'created_at', 'last_active']
    readonly_fields = ['session_key', 'created_at', 'last_active']


@admin.register(ChatMessage)
class ChatMessageAdmin(admin.ModelAdmin):
    list_display = ['session', 'role', 'from_cache', 'response_time_ms', 'used_sop_context', 'created_at']
    list_filter = ['role', 'from_cache', 'used_sop_context']
    readonly_fields = ['created_at', 'response_time_ms']
