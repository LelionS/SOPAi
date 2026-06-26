import json
import logging
import uuid

from django.http import JsonResponse, StreamingHttpResponse
from django.shortcuts import render
from django.views import View
from django.utils import timezone

from .models import ChatSession, ChatMessage
from .ollama_service import query_with_sop_context, check_ollama_health

logger = logging.getLogger('chat')


def _get_or_create_session(request) -> ChatSession:
    session_key = request.session.get('chat_session_key')
    if not session_key:
        session_key = str(uuid.uuid4())
        request.session['chat_session_key'] = session_key
        request.session.modified = True

    session, _ = ChatSession.objects.get_or_create(session_key=session_key)
    return session


class ChatView(View):
    def get(self, request):
        session = _get_or_create_session(request)
        messages = session.messages.select_related().prefetch_related('referenced_sops').order_by('created_at')[:100]
        return render(request, 'chat/chat.html', {
            'session': session,
            'messages': messages,
        })


class ChatAPIView(View):
    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({'error': 'Invalid JSON'}, status=400)

        query = data.get('query', '').strip()
        if not query:
            return JsonResponse({'error': 'Query is empty'}, status=400)
        if len(query) > 2000:
            return JsonResponse({'error': 'Query too long (max 2000 chars)'}, status=400)

        session = _get_or_create_session(request)

        # Save user message
        ChatMessage.objects.create(
            session=session,
            role='user',
            content=query,
        )
        session.message_count += 1
        session.save(update_fields=['message_count', 'last_active'])

        # Get answer
        result = query_with_sop_context(query)

        if result.get('error'):
            return JsonResponse({
                'error': result['error'],
                'response_time_ms': result.get('response_time_ms', 0),
            }, status=503)

        # Save assistant message
        msg = ChatMessage(
            session=session,
            role='assistant',
            content=result['answer'],
            response_time_ms=result.get('response_time_ms'),
            from_cache=result.get('from_cache', False),
            used_sop_context=result.get('has_sop_context', False),
        )
        msg.save()

        # Link referenced SOPs
        if result.get('references'):
            from sops.models import SOP
            sop_ids = list({r['sop_id'] for r in result['references']})
            msg.referenced_sops.set(SOP.objects.filter(id__in=sop_ids))
            msg.set_chunk_references(result['references'])
            msg.save(update_fields=['chunk_references_json'])

        session.message_count += 1
        session.save(update_fields=['message_count', 'last_active'])

        return JsonResponse({
            'answer': result['answer'],
            'references': result.get('references', []),
            'has_sop_context': result.get('has_sop_context', False),
            'from_cache': result.get('from_cache', False),
            'response_time_ms': result.get('response_time_ms', 0),
            'model': result.get('model', ''),
        })


class ClearChatView(View):
    def post(self, request):
        session = _get_or_create_session(request)
        session.messages.all().delete()
        session.message_count = 0
        session.save(update_fields=['message_count'])
        return JsonResponse({'message': 'Chat cleared'})


class HealthView(View):
    def get(self, request):
        ok, msg = check_ollama_health()
        from sops.models import SOP
        sop_count = SOP.objects.filter(status='ready').count()
        return JsonResponse({
            'ollama_ok': ok,
            'ollama_message': msg,
            'sops_ready': sop_count,
        })
