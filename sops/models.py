from django.db import models
from django.contrib.auth.models import User
import json


class SOPDocument(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('ready', 'Ready'),
        ('error', 'Error'),
    ]

    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    file = models.FileField(upload_to='sops/')
    uploaded_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    page_count = models.IntegerField(default=0)
    chunk_count = models.IntegerField(default=0)
    error_message = models.TextField(blank=True)
    category = models.CharField(max_length=100, blank=True)
    version = models.CharField(max_length=50, blank=True)

    class Meta:
        ordering = ['-uploaded_at']

    def __str__(self):
        return self.title

    @property
    def filename(self):
        return self.file.name.split('/')[-1] if self.file else ''


class SOPChunk(models.Model):
    document = models.ForeignKey(SOPDocument, on_delete=models.CASCADE, related_name='chunks')
    content = models.TextField()
    page_number = models.IntegerField(default=0)
    chunk_index = models.IntegerField(default=0)
    section_title = models.CharField(max_length=255, blank=True)
    embedding_json = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['document', 'chunk_index']

    def __str__(self):
        return f"{self.document.title} - Chunk {self.chunk_index}"

    def get_embedding(self):
        return json.loads(self.embedding_json) if self.embedding_json else None

    def set_embedding(self, embedding):
        self.embedding_json = json.dumps(embedding)


class QueryLog(models.Model):
    # user=None means anonymous (legacy), user set = per-user history
    user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='query_logs')
    question = models.TextField()
    answer = models.TextField()
    sources = models.JSONField(default=list)
    used_sop = models.BooleanField(default=False)
    response_time_ms = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    was_cached = models.BooleanField(default=False)
    model_used = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Q ({self.user}): {self.question[:60]}"
