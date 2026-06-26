from django.db import models
import json


class ChatSession(models.Model):
    session_key = models.CharField(max_length=100, unique=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_active = models.DateTimeField(auto_now=True)
    message_count = models.IntegerField(default=0)

    class Meta:
        ordering = ['-last_active']

    def __str__(self):
        return f"Session {self.session_key[:8]}… ({self.message_count} msgs)"


class ChatMessage(models.Model):
    ROLE_CHOICES = [('user', 'User'), ('assistant', 'Assistant')]

    session = models.ForeignKey(ChatSession, on_delete=models.CASCADE, related_name='messages')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    # Which SOPs were referenced in this answer
    referenced_sops = models.ManyToManyField('sops.SOP', blank=True, related_name='chat_references')
    # Chunks used (stored as JSON list of chunk IDs + page numbers)
    chunk_references_json = models.TextField(blank=True)

    # Performance metrics
    response_time_ms = models.IntegerField(null=True, blank=True)
    from_cache = models.BooleanField(default=False)
    used_sop_context = models.BooleanField(default=False)

    class Meta:
        ordering = ['created_at']
        indexes = [models.Index(fields=['session', 'created_at'])]

    def __str__(self):
        return f"[{self.role}] {self.content[:60]}…"

    def get_chunk_references(self):
        if self.chunk_references_json:
            return json.loads(self.chunk_references_json)
        return []

    def set_chunk_references(self, refs):
        self.chunk_references_json = json.dumps(refs)
