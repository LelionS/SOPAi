import json
import threading
import logging
from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse, FileResponse, Http404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.cache import cache
from django.conf import settings as django_settings

from .models import SOPDocument, SOPChunk, QueryLog
from .engine import process_document, answer_question, check_ollama_status

logger = logging.getLogger('sops')


# ─── Auth ──────────────────────────────────────────────────────────────────────

def login_view(request):
    error = None
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        user = authenticate(request, username=username, password=password)
        if user:
            login(request, user)
            return redirect(request.GET.get('next', '/'))
        error = 'Invalid username or password.'
    return render(request, 'sops/login.html', {'error': error})


def logout_view(request):
    logout(request)
    return redirect('/login/')


def register_view(request):
    error = None
    if request.method == 'POST':
        username  = request.POST.get('username', '').strip()
        password  = request.POST.get('password', '')
        password2 = request.POST.get('password2', '')
        if not username or not password:
            error = 'Username and password are required.'
        elif password != password2:
            error = 'Passwords do not match.'
        elif User.objects.filter(username=username).exists():
            error = 'Username already taken.'
        else:
            user = User.objects.create_user(username=username, password=password)
            login(request, user)
            return redirect('/')
    return render(request, 'sops/register.html', {'error': error})


# ─── Pages ─────────────────────────────────────────────────────────────────────

@login_required
def index(request):
    docs = SOPDocument.objects.all()
    ollama = check_ollama_status()
    return render(request, 'sops/index.html', {'docs': docs, 'ollama': ollama})


@login_required
def sop_list(request):
    docs = SOPDocument.objects.all()
    return render(request, 'sops/sop_list.html', {'docs': docs})


@login_required
def sop_detail(request, pk):
    doc = get_object_or_404(SOPDocument, pk=pk)
    chunks = doc.chunks.all()[:20]
    return render(request, 'sops/sop_detail.html', {'doc': doc, 'chunks': chunks})


from django.views.decorators.clickjacking import xframe_options_exempt

@login_required
@xframe_options_exempt
def serve_sop_pdf(request, pk):
    doc = get_object_or_404(SOPDocument, pk=pk)
    try:
        resp = FileResponse(open(doc.file.path, 'rb'), content_type='application/pdf')
        resp['Content-Disposition'] = f'inline; filename="{doc.filename}"'
        return resp
    except FileNotFoundError:
        raise Http404("PDF file not found")


@login_required
def query_history(request):
    logs = QueryLog.objects.filter(user=request.user)[:100]
    return render(request, 'sops/history.html', {'logs': logs})


# ─── API: Upload ────────────────────────────────────────────────────────────────

@login_required
@csrf_exempt
@require_http_methods(["POST"])
def upload_sop(request):
    if 'file' not in request.FILES:
        return JsonResponse({'error': 'No file provided'}, status=400)
    f = request.FILES['file']
    if not f.name.lower().endswith('.pdf'):
        return JsonResponse({'error': 'Only PDF files accepted'}, status=400)
    if f.size > 52428800:
        return JsonResponse({'error': 'File too large (max 50MB)'}, status=400)

    title    = request.POST.get('title', f.name.replace('.pdf','').replace('_',' ').title())
    doc = SOPDocument.objects.create(
        title=title,
        description=request.POST.get('description',''),
        file=f,
        category=request.POST.get('category',''),
        version=request.POST.get('version',''),
        status='pending',
    )
    threading.Thread(target=process_document, args=(doc.id,), daemon=True).start()
    return JsonResponse({'id': doc.id, 'title': doc.title, 'status': doc.status})


@login_required
@require_http_methods(["GET"])
def doc_status(request, pk):
    doc = get_object_or_404(SOPDocument, pk=pk)
    return JsonResponse({
        'id': doc.id, 'title': doc.title, 'status': doc.status,
        'page_count': doc.page_count, 'chunk_count': doc.chunk_count,
        'error_message': doc.error_message,
    })


@login_required
@csrf_exempt
@require_http_methods(["DELETE"])
def delete_sop(request, pk):
    doc = get_object_or_404(SOPDocument, pk=pk)
    title = doc.title
    try:
        doc.file.delete(save=False)
    except Exception:
        pass
    doc.delete()
    return JsonResponse({'message': f'"{title}" deleted.'})


# ─── API: Ask ───────────────────────────────────────────────────────────────────

@login_required
@csrf_exempt
@require_http_methods(["POST"])
def ask(request):
    try:
        body = json.loads(request.body)
        question = body.get('question', '').strip()
    except Exception:
        question = request.POST.get('question', '').strip()

    if not question:
        return JsonResponse({'error': 'Question required'}, status=400)
    if len(question) > 2000:
        return JsonResponse({'error': 'Question too long'}, status=400)

    result = answer_question(question)
    user   = request.user

    def save_log():
        try:
            QueryLog.objects.create(
                user=user,
                question=question,
                answer=result['answer'],
                sources=result['sources'],
                used_sop=result['used_sop'],
                response_time_ms=result['response_time_ms'],
                was_cached=result['was_cached'],
                model_used=result.get('model',''),
            )
        except Exception as e:
            logger.warning(f"Log save failed: {e}")

    threading.Thread(target=save_log, daemon=True).start()
    return JsonResponse(result)


# ─── API: History (per user) ─────────────────────────────────────────────────────

@login_required
@require_http_methods(["GET"])
def api_history(request):
    logs = QueryLog.objects.filter(user=request.user).order_by('-created_at')[:200]
    return JsonResponse({'history': [{
        'id': l.id,
        'question': l.question,
        'answer': l.answer,
        'sources': l.sources,
        'used_sop': l.used_sop,
        'was_cached': l.was_cached,
        'response_time_ms': l.response_time_ms,
        'created_at': l.created_at.isoformat(),
    } for l in logs]})


@login_required
@csrf_exempt
@require_http_methods(["DELETE"])
def delete_history_item(request, pk):
    log = get_object_or_404(QueryLog, pk=pk, user=request.user)
    log.delete()
    return JsonResponse({'ok': True})


# ─── API: Docs list ──────────────────────────────────────────────────────────────

@login_required
@require_http_methods(["GET"])
def api_docs_list(request):
    docs = SOPDocument.objects.all()
    return JsonResponse({'docs': [{
        'id': d.id, 'title': d.title, 'category': d.category,
        'status': d.status, 'page_count': d.page_count,
        'chunk_count': d.chunk_count, 'uploaded_at': d.uploaded_at.isoformat(),
    } for d in docs]})


# ─── API: Ollama / Stats ──────────────────────────────────────────────────────────

@login_required
@require_http_methods(["GET"])
def ollama_status(request):
    cached = cache.get('ollama_status')
    if cached:
        return JsonResponse(cached)
    status = check_ollama_status()
    cache.set('ollama_status', status, 30)
    return JsonResponse(status)


@login_required
@require_http_methods(["GET"])
def api_stats(request):
    logs  = QueryLog.objects.filter(user=request.user)
    total = logs.count()
    nc    = logs.filter(was_cached=False)
    avg   = round(sum(q.response_time_ms for q in nc) / nc.count()) if nc.exists() else 0
    return JsonResponse({
        'total_queries': total,
        'cached_queries': logs.filter(was_cached=True).count(),
        'sop_queries': logs.filter(used_sop=True).count(),
        'avg_response_ms': avg,
        'total_docs': SOPDocument.objects.count(),
        'ready_docs': SOPDocument.objects.filter(status='ready').count(),
        'total_chunks': SOPChunk.objects.count(),
        'ollama_model': django_settings.OLLAMA_MODEL,
    })


# ─── Streaming Ask ───────────────────────────────────────────────────────────

@login_required
@csrf_exempt
@require_http_methods(["POST"])
def ask_stream(request):
    """
    SSE endpoint. Sends:
      data: {"type":"meta",  "sources":[...], "used_sop":bool}
      data: {"type":"token", "text":"..."}     (one per Ollama token)
      data: {"type":"done",  "response_time_ms": N}
      data: {"type":"cached","answer":"...", "sources":[...], ...}  (if cache hit)
    """
    import time as _time
    from django.http import StreamingHttpResponse
    from .engine import prepare_context, stream_ollama

    try:
        body     = json.loads(request.body)
        question = body.get('question', '').strip()
    except Exception:
        question = ''

    if not question:
        return JsonResponse({'error': 'Question required'}, status=400)

    user = request.user

    def event_stream():
        ctx = prepare_context(question)

        # ── Cache hit: send everything at once ──────────────────
        if ctx.get('cached'):
            c = ctx['cached']
            yield f"data: {json.dumps({'type':'cached','answer':c['answer'],'sources':c['sources'],'used_sop':c['used_sop'],'response_time_ms':c['response_time_ms'],'was_cached':True})}\n\n"

            def log_cached():
                try:
                    QueryLog.objects.create(
                        user=user, question=question, answer=c['answer'],
                        sources=c['sources'], used_sop=c['used_sop'],
                        response_time_ms=c['response_time_ms'], was_cached=True,
                        model_used=django_settings.OLLAMA_MODEL,
                    )
                except Exception: pass
            threading.Thread(target=log_cached, daemon=True).start()
            return

        # ── Send sources/meta first so UI can render references ─
        yield f"data: {json.dumps({'type':'meta','sources':ctx['sources'],'used_sop':ctx['used_sop']})}\n\n"

        # ── Stream tokens ───────────────────────────────────────
        full_answer = []
        t0 = ctx['t0']

        for token in stream_ollama(ctx['prompt']):
            full_answer.append(token)
            yield f"data: {json.dumps({'type':'token','text':token})}\n\n"

        answer_text = ''.join(full_answer).strip()
        elapsed     = int((_time.time() - t0) * 1000)

        yield f"data: {json.dumps({'type':'done','response_time_ms':elapsed})}\n\n"

        # ── Cache + log ─────────────────────────────────────────
        result = {
            'answer': answer_text, 'sources': ctx['sources'],
            'used_sop': ctx['used_sop'], 'response_time_ms': elapsed,
            'was_cached': False, 'model': django_settings.OLLAMA_MODEL,
        }
        from django.core.cache import cache as _cache
        _cache.set(ctx['cache_key'], result, 600)

        def save_log():
            try:
                QueryLog.objects.create(
                    user=user, question=question, answer=answer_text,
                    sources=ctx['sources'], used_sop=ctx['used_sop'],
                    response_time_ms=elapsed, was_cached=False,
                    model_used=django_settings.OLLAMA_MODEL,
                )
            except Exception as e:
                logger.warning(f"Log save failed: {e}")
        threading.Thread(target=save_log, daemon=True).start()

    response = StreamingHttpResponse(event_stream(), content_type='text/event-stream')
    response['Cache-Control']     = 'no-cache'
    response['X-Accel-Buffering'] = 'no'   # disable nginx buffering
    return response
