from django.contrib import admin
from .models import SOPDocument, SOPChunk, QueryLog


@admin.register(SOPDocument)
class SOPDocumentAdmin(admin.ModelAdmin):
    list_display = ['title', 'category', 'status', 'page_count', 'chunk_count', 'uploaded_at']
    list_filter = ['status', 'category']
    search_fields = ['title', 'description']
    readonly_fields = ['page_count', 'chunk_count', 'uploaded_at', 'updated_at', 'error_message']


@admin.register(SOPChunk)
class SOPChunkAdmin(admin.ModelAdmin):
    list_display = ['document', 'chunk_index', 'page_number', 'section_title']
    list_filter = ['document']
    search_fields = ['content', 'section_title']


@admin.register(QueryLog)
class QueryLogAdmin(admin.ModelAdmin):
    list_display = ['question_short', 'used_sop', 'was_cached', 'response_time_ms', 'created_at']
    list_filter = ['used_sop', 'was_cached']
    readonly_fields = ['question', 'answer', 'sources', 'response_time_ms', 'created_at']

    def question_short(self, obj):
        return obj.question[:80]
    question_short.short_description = 'Question'
