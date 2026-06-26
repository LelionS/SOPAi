"""
SOP RAG Engine - SOP-ONLY mode.
Answers come exclusively from uploaded SOP documents.
If no SOPs are loaded, the user is told so — no general knowledge fallback.
"""
import json
import logging
import time
import hashlib
import math
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger('sops')


# ─── Embedding ────────────────────────────────────────────────────────────────

def get_embedding(text: str) -> list:
    """
    Get embedding via Ollama nomic-embed-text.
    Falls back to a TF-IDF-style bag-of-words vector ONLY if Ollama is
    unavailable — both query and chunks use the same fallback so similarity
    scores stay consistent.
    """
    cache_key = f"emb_{hashlib.md5(text.encode()).hexdigest()}"
    cached = cache.get(cache_key)
    if cached:
        return cached

    import requests
    try:
        resp = requests.post(
            f"{settings.OLLAMA_BASE_URL}/api/embeddings",
            json={"model": settings.OLLAMA_EMBED_MODEL, "prompt": text},
            timeout=15,
        )
        if resp.status_code == 200:
            embedding = resp.json().get("embedding", [])
            if embedding:
                cache.set(cache_key, embedding, 86400)
                return embedding
        logger.warning(f"Ollama embed returned {resp.status_code}, using fallback")
    except Exception as e:
        logger.warning(f"Ollama embed unreachable: {e} — using fallback")

    emb = _tfidf_embed(text)
    cache.set(cache_key, emb, 86400)
    return emb


def _tfidf_embed(text: str) -> list:
    """
    Deterministic 1024-dim bag-of-words embedding.
    Used consistently for both chunks (at index time) and queries (at search
    time) whenever Ollama's embed model is not available, so cosine scores
    remain valid comparisons.
    """
    dims = 1024
    vec = [0.0] * dims
    words = text.lower().split()
    total = len(words) or 1
    freq = {}
    for w in words:
        freq[w] = freq.get(w, 0) + 1
    for w, cnt in freq.items():
        h = int(hashlib.sha256(w.encode()).hexdigest(), 16)
        idx = h % dims
        vec[idx] += cnt / total          # TF weight
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


def cosine_similarity(a: list, b: list) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na  = math.sqrt(sum(x * x for x in a))
    nb  = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


# ─── PDF Processing ───────────────────────────────────────────────────────────

def extract_pdf_text(file_path: str) -> list:
    pages = []
    try:
        import fitz
        doc = fitz.open(file_path)
        for i in range(len(doc)):
            text = doc[i].get_text("text")
            if text.strip():
                pages.append({"page": i + 1, "text": text})
        doc.close()
        logger.info(f"PyMuPDF extracted {len(pages)} pages")
        return pages
    except ImportError:
        pass
    except Exception as e:
        logger.warning(f"PyMuPDF failed: {e}")

    try:
        from pypdf import PdfReader
        reader = PdfReader(file_path)
        for i, page in enumerate(reader.pages):
            text = page.extract_text() or ""
            if text.strip():
                pages.append({"page": i + 1, "text": text})
        logger.info(f"pypdf extracted {len(pages)} pages")
    except Exception as e:
        logger.error(f"PDF extraction completely failed: {e}")
    return pages


def chunk_text(pages: list, chunk_size: int = None, overlap: int = None) -> list:
    """
    Paragraph-aware chunking with overlap.
    Smaller chunks (400 chars) produce more precise retrieval hits.
    """
    chunk_size = chunk_size or settings.SOP_CHUNK_SIZE
    overlap    = overlap    or settings.SOP_CHUNK_OVERLAP
    chunks = []
    idx = 0

    for page_data in pages:
        page_num = page_data["page"]
        paragraphs = [p.strip() for p in page_data["text"].split('\n\n') if p.strip()]

        current = ""
        for para in paragraphs:
            if len(current) + len(para) + 1 < chunk_size:
                current = (current + " " + para).strip() if current else para
            else:
                if current:
                    chunks.append({
                        "content": current,
                        "page": page_num,
                        "index": idx,
                        "section": _detect_section(current),
                    })
                    idx += 1
                    # carry overlap words into the next chunk
                    words = current.split()
                    tail  = " ".join(words[-(overlap // 5):]) if len(words) >= overlap // 5 else ""
                    current = (tail + " " + para).strip() if tail else para
                else:
                    current = para

        if current:
            chunks.append({
                "content": current,
                "page": page_num,
                "index": idx,
                "section": _detect_section(current),
            })
            idx += 1

    return chunks


def _detect_section(text: str) -> str:
    for line in text.strip().split('\n')[:3]:
        line = line.strip()
        if line and len(line) < 100 and (
            line.isupper() or line.endswith(':') or len(line.split()) <= 8
        ):
            return line
    return ""


# ─── Document Processing ──────────────────────────────────────────────────────

def process_document(doc_id: int):
    from sops.models import SOPDocument, SOPChunk

    try:
        doc = SOPDocument.objects.get(id=doc_id)
        doc.status = 'processing'
        doc.save(update_fields=['status'])

        logger.info(f"Processing: {doc.title}")
        pages = extract_pdf_text(doc.file.path)
        if not pages:
            raise ValueError("No text could be extracted from this PDF")

        doc.page_count = len(pages)
        chunks = chunk_text(pages)
        logger.info(f"{len(chunks)} chunks from {len(pages)} pages")

        SOPChunk.objects.filter(document=doc).delete()

        batch, batch_size = [], 20
        for chunk_data in chunks:
            obj = SOPChunk(
                document=doc,
                content=chunk_data["content"],
                page_number=chunk_data["page"],
                chunk_index=chunk_data["index"],
                section_title=chunk_data.get("section", ""),
            )
            obj.set_embedding(get_embedding(chunk_data["content"]))
            batch.append(obj)
            if len(batch) >= batch_size:
                SOPChunk.objects.bulk_create(batch)
                batch = []

        if batch:
            SOPChunk.objects.bulk_create(batch)

        doc.chunk_count = len(chunks)
        doc.status = 'ready'
        doc.error_message = ''
        doc.save(update_fields=['status', 'page_count', 'chunk_count', 'error_message'])
        logger.info(f"Done processing: {doc.title}")

    except Exception as e:
        logger.error(f"Processing failed for doc {doc_id}: {e}", exc_info=True)
        try:
            doc = SOPDocument.objects.get(id=doc_id)
            doc.status = 'error'
            doc.error_message = str(e)
            doc.save(update_fields=['status', 'error_message'])
        except Exception:
            pass


# ─── Retrieval ────────────────────────────────────────────────────────────────

def search_chunks(query: str, top_k: int = None) -> list:
    """
    Always returns the top-K most relevant chunks from SOPs.
    No threshold cut-off — we rank and pick the best, then let the
    prompt judge relevance. This ensures we never silently drop content.
    """
    from sops.models import SOPChunk

    top_k = top_k or settings.SOP_TOP_K

    cache_key = f"srch_{hashlib.md5(query.encode()).hexdigest()}_{top_k}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    # Check there are any ready docs at all
    chunks_qs = SOPChunk.objects.filter(
        document__status='ready'
    ).values(
        'id', 'content', 'page_number', 'chunk_index', 'section_title',
        'embedding_json', 'document__id', 'document__title', 'document__file'
    )

    if not chunks_qs.exists():
        cache.set(cache_key, [], 60)
        return []

    query_embed = get_embedding(query)
    scored = []

    for chunk in chunks_qs:
        if not chunk['embedding_json']:
            continue
        try:
            emb   = json.loads(chunk['embedding_json'])
            score = cosine_similarity(query_embed, emb)
            scored.append({
                'score':     score,
                'content':   chunk['content'],
                'page':      chunk['page_number'],
                'section':   chunk['section_title'],
                'doc_id':    chunk['document__id'],
                'doc_title': chunk['document__title'],
                'doc_file':  chunk['document__file'],
                'chunk_idx': chunk['chunk_index'],
            })
        except Exception:
            continue

    scored.sort(key=lambda x: x['score'], reverse=True)

    # Apply a loose minimum threshold (0.05) only to filter out
    # truly zero-similarity noise, not meaningful content
    threshold = max(settings.SOP_SIMILARITY_THRESHOLD, 0.05)
    results   = [c for c in scored[:top_k] if c['score'] >= threshold]

    # If filtering removed everything, fall back to raw top-k
    # so we always provide *something* from the SOPs
    if not results and scored:
        results = scored[:top_k]

    cache.set(cache_key, results, 300)
    logger.debug(f"search_chunks: {len(results)} results, top score={results[0]['score']:.3f}" if results else "search_chunks: 0 results")
    return results


# ─── Generation ───────────────────────────────────────────────────────────────

def _has_ready_docs() -> bool:
    from sops.models import SOPDocument
    return SOPDocument.objects.filter(status='ready').exists()


def build_prompt(question: str, chunks: list) -> str:
    """
    SOP-ONLY prompt. Three cases:
    1. No SOPs uploaded at all → tell user to upload first.
    2. SOPs exist but nothing relevant found → say not found in SOPs, do NOT guess.
    3. Chunks found → answer strictly from context.
    """
    if not _has_ready_docs():
        return (
            "SYSTEM: No SOP documents have been uploaded and indexed yet.\n\n"
            f"USER QUESTION: {question}\n\n"
            "INSTRUCTIONS: Tell the user that no SOP documents are loaded. "
            "Ask them to upload a PDF SOP first using the upload panel. "
            "Do NOT answer from general knowledge."
        )

    if not chunks:
        return (
            "SYSTEM: SOP documents are loaded but none of them contain information relevant to this question.\n\n"
            f"USER QUESTION: {question}\n\n"
            "INSTRUCTIONS: Tell the user clearly that this topic was not found in any of the loaded SOP documents. "
            "Do NOT answer from general knowledge. "
            "Suggest they check whether the right SOP has been uploaded, or rephrase their question."
        )

    context_parts = []
    for i, c in enumerate(chunks, 1):
        header = f"[Source {i}: {c['doc_title']}, Page {c['page']}"
        if c['section']:
            header += f", Section: {c['section']}"
        header += f", Relevance: {round(c['score'] * 100)}%]"
        context_parts.append(f"{header}\n{c['content']}")

    context = "\n\n---\n\n".join(context_parts)

    return f"""You are a strict SOP assistant. You answer ONLY from the SOP context provided below.

RULES:
- Use ONLY the information in the SOP CONTEXT. Do not use any outside knowledge.
- If the context fully answers the question, answer clearly and cite the [Source N] labels.
- If the context is only partially relevant, state what you found and what is missing.
- Do NOT speculate, invent steps, or add information not present in the context.
- End your answer with a "References:" section listing the [Source N] items you used.

SOP CONTEXT:
{context}

QUESTION: {question}

ANSWER (from SOPs only):"""


def ask_ollama(prompt: str) -> str | None:
    import requests
    payload = {
        "model": settings.OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {
            "temperature": 0.0,   # fully deterministic — no hallucination drift
            "top_p": 0.85,
            "num_predict": 600,
        },
    }
    try:
        resp = requests.post(
            f"{settings.OLLAMA_BASE_URL}/api/generate",
            json=payload,
            timeout=90,
        )
        if resp.status_code == 200:
            return resp.json().get("response", "").strip()
        logger.error(f"Ollama {resp.status_code}: {resp.text[:200]}")
        return None
    except requests.exceptions.ConnectionError:
        return None
    except Exception as e:
        logger.error(f"Ollama request failed: {e}")
        return None


def answer_question(question: str) -> dict:
    t0 = time.time()

    cache_key = f"ans_{hashlib.md5(question.strip().lower().encode()).hexdigest()}"
    cached = cache.get(cache_key)
    if cached:
        cached['was_cached'] = True
        cached['response_time_ms'] = int((time.time() - t0) * 1000)
        return cached

    chunks   = search_chunks(question)
    used_sop = bool(chunks)
    prompt   = build_prompt(question, chunks)

    answer_text = ask_ollama(prompt)
    if answer_text is None:
        answer_text = (
            f"⚠️ Ollama is not responding. Make sure it is running (`ollama serve`) "
            f"and the model '{settings.OLLAMA_MODEL}' is pulled (`ollama pull {settings.OLLAMA_MODEL}`)."
        )

    # Deduplicated source list
    sources, seen = [], set()
    for c in chunks:
        key = (c['doc_id'], c['page'])
        if key not in seen:
            seen.add(key)
            sources.append({
                'doc_id':    c['doc_id'],
                'doc_title': c['doc_title'],
                'page':      c['page'],
                'section':   c['section'],
                'score':     round(c['score'], 3),
                'file_url': f"/sops/{c['doc_id']}/pdf/",
                'snippet':   c['content'][:220] + ('...' if len(c['content']) > 220 else ''),
            })

    elapsed = int((time.time() - t0) * 1000)
    result  = {
        'answer':           answer_text,
        'sources':          sources,
        'used_sop':         used_sop,
        'response_time_ms': elapsed,
        'was_cached':       False,
        'model':            settings.OLLAMA_MODEL,
    }
    cache.set(cache_key, result, 600)
    return result


def check_ollama_status() -> dict:
    import requests
    try:
        resp = requests.get(f"{settings.OLLAMA_BASE_URL}/api/tags", timeout=5)
        if resp.status_code == 200:
            models = [m['name'] for m in resp.json().get('models', [])]
            return {'online': True, 'models': models}
    except Exception:
        pass
    return {'online': False, 'models': []}


# ─── Streaming ────────────────────────────────────────────────────────────────

def stream_ollama(prompt: str):
    """Generator that yields text tokens from Ollama one by one."""
    import requests
    payload = {
        "model": settings.OLLAMA_MODEL,
        "prompt": prompt,
        "stream": True,
        "options": {
            "temperature": 0.0,
            "top_p": 0.85,
            "num_predict": 600,
        },
    }
    try:
        resp = requests.post(
            f"{settings.OLLAMA_BASE_URL}/api/generate",
            json=payload,
            timeout=120,
            stream=True,
        )
        for line in resp.iter_lines():
            if not line:
                continue
            try:
                chunk = json.loads(line.decode('utf-8'))
                token = chunk.get('response', '')
                if token:
                    yield token
                if chunk.get('done', False):
                    break
            except Exception:
                continue
    except requests.exceptions.ConnectionError:
        yield "\n\n⚠️ Ollama is not responding. Make sure it is running (`ollama serve`)."
    except Exception as e:
        logger.error(f"stream_ollama error: {e}")
        yield f"\n\n⚠️ Error: {e}"


def prepare_context(question: str) -> dict:
    """
    Do the retrieval (search + build prompt) without calling Ollama.
    Returns everything needed to start a streaming response.
    """
    import time as _time
    t0 = time.time()

    # Check answer cache first (for non-streaming cached hits)
    cache_key = f"ans_{hashlib.md5(question.strip().lower().encode()).hexdigest()}"
    cached = cache.get(cache_key)
    if cached:
        cached['was_cached'] = True
        cached['response_time_ms'] = int((_time.time() - t0) * 1000)
        return {'cached': cached}

    chunks   = search_chunks(question)
    used_sop = bool(chunks)
    prompt   = build_prompt(question, chunks)

    sources, seen = [], set()
    for c in chunks:
        key = (c['doc_id'], c['page'])
        if key not in seen:
            seen.add(key)
            sources.append({
                'doc_id':    c['doc_id'],
                'doc_title': c['doc_title'],
                'page':      c['page'],
                'section':   c['section'],
                'score':     round(c['score'], 3),
                'file_url':  f"/media/{c['doc_file']}",
                'snippet':   c['content'][:220] + ('...' if len(c['content']) > 220 else ''),
            })

    return {
        'cached':   None,
        'prompt':   prompt,
        'sources':  sources,
        'used_sop': used_sop,
        'cache_key': cache_key,
        't0':       t0,
    }
