"""
SOP Processor: PDF → chunks → embeddings → FAISS index (in-memory + DB)
Optimised for speed: embeddings cached, FAISS index rebuilt on demand.
"""
import json
import logging
import re
import time
from pathlib import Path

import numpy as np
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger('sops')

# ─── Lazy imports (avoid startup cost) ────────────────────────────────────────
_embed_model = None
_faiss = None


def get_embed_model():
    global _embed_model
    if _embed_model is None:
        from sentence_transformers import SentenceTransformer
        logger.info("Loading embedding model %s…", settings.SOP_EMBED_MODEL)
        _embed_model = SentenceTransformer(settings.SOP_EMBED_MODEL)
        logger.info("Embedding model loaded.")
    return _embed_model


def get_faiss():
    global _faiss
    if _faiss is None:
        import faiss as _f
        _faiss = _f
    return _faiss


# ─── PDF → text ───────────────────────────────────────────────────────────────

def extract_pdf_text(pdf_path: str) -> list[dict]:
    """Return list of {page, text} dicts."""
    pages = []
    try:
        import pdfplumber
        with pdfplumber.open(pdf_path) as pdf:
            for i, page in enumerate(pdf.pages, start=1):
                text = page.extract_text() or ''
                text = _clean_text(text)
                if text.strip():
                    pages.append({'page': i, 'text': text})
        logger.info("Extracted %d pages from %s", len(pages), pdf_path)
    except Exception as e:
        logger.error("pdfplumber failed: %s — trying PyPDF2", e)
        try:
            import PyPDF2
            with open(pdf_path, 'rb') as f:
                reader = PyPDF2.PdfReader(f)
                for i, page in enumerate(reader.pages, start=1):
                    text = _clean_text(page.extract_text() or '')
                    if text.strip():
                        pages.append({'page': i, 'text': text})
        except Exception as e2:
            logger.error("PyPDF2 also failed: %s", e2)
    return pages


def _clean_text(text: str) -> str:
    text = re.sub(r'\s+', ' ', text)
    text = re.sub(r'[^\x20-\x7E\n]', '', text)
    return text.strip()


# ─── Text → chunks ────────────────────────────────────────────────────────────

def chunk_pages(pages: list[dict]) -> list[dict]:
    """Split pages into overlapping word-level chunks."""
    chunk_size = settings.SOP_CHUNK_SIZE
    overlap = settings.SOP_CHUNK_OVERLAP
    chunks = []
    idx = 0

    for page_data in pages:
        words = page_data['text'].split()
        pos = 0
        while pos < len(words):
            end = min(pos + chunk_size, len(words))
            chunk_words = words[pos:end]
            chunks.append({
                'index': idx,
                'page': page_data['page'],
                'text': ' '.join(chunk_words),
                'word_count': len(chunk_words),
            })
            idx += 1
            if end == len(words):
                break
            pos += chunk_size - overlap

    logger.info("Created %d chunks", len(chunks))
    return chunks


# ─── Embeddings ───────────────────────────────────────────────────────────────

def embed_texts(texts: list[str]) -> np.ndarray:
    model = get_embed_model()
    t0 = time.time()
    vecs = model.encode(texts, batch_size=64, show_progress_bar=False, normalize_embeddings=True)
    logger.info("Embedded %d texts in %.2fs", len(texts), time.time() - t0)
    return vecs.astype('float32')


# ─── FAISS index (per-process, rebuilt from DB when needed) ──────────────────

_INDEX_CACHE: dict = {}  # sop_id -> {index, chunk_ids}


def build_index_for_sop(sop_id: int, force: bool = False) -> bool:
    """Build / rebuild FAISS index for one SOP from DB embeddings."""
    from sops.models import SOPChunk
    cache_key = f'faiss_index_{sop_id}'

    if not force and sop_id in _INDEX_CACHE:
        return True

    chunks = list(SOPChunk.objects.filter(sop_id=sop_id).exclude(embedding_json='').order_by('chunk_index'))
    if not chunks:
        return False

    vecs = []
    ids = []
    for c in chunks:
        emb = c.get_embedding()
        if emb:
            vecs.append(emb)
            ids.append(c.id)

    if not vecs:
        return False

    faiss = get_faiss()
    mat = np.array(vecs, dtype='float32')
    dim = mat.shape[1]
    index = faiss.IndexFlatIP(dim)  # Inner-product (cosine on normalised vecs)
    index.add(mat)

    _INDEX_CACHE[sop_id] = {'index': index, 'chunk_ids': ids}
    logger.info("Built FAISS index for SOP %d: %d vectors", sop_id, len(ids))
    return True


def build_global_index() -> bool:
    """Build a combined FAISS index across ALL ready SOPs."""
    from sops.models import SOP, SOPChunk
    cache_key = 'faiss_global_index'

    sop_ids = list(SOP.objects.filter(status='ready').values_list('id', flat=True))
    if not sop_ids:
        return False

    chunks = list(SOPChunk.objects.filter(sop_id__in=sop_ids).exclude(embedding_json='').order_by('sop_id', 'chunk_index'))
    if not chunks:
        return False

    vecs, ids = [], []
    for c in chunks:
        emb = c.get_embedding()
        if emb:
            vecs.append(emb)
            ids.append(c.id)

    faiss = get_faiss()
    mat = np.array(vecs, dtype='float32')
    index = faiss.IndexFlatIP(mat.shape[1])
    index.add(mat)

    _INDEX_CACHE['global'] = {'index': index, 'chunk_ids': ids}
    logger.info("Built global FAISS index: %d vectors across %d SOPs", len(ids), len(sop_ids))
    return True


def search_chunks(query: str, top_k: int = None, sop_id: int = None) -> list[dict]:
    """
    Embed query, search FAISS, return top-k chunks with metadata.
    Returns list of {chunk_id, sop_id, sop_title, page, text, score}.
    """
    from sops.models import SOPChunk
    if top_k is None:
        top_k = settings.SOP_TOP_K

    # Embed query
    cache_key = f'query_emb_{hash(query)}'
    q_vec = cache.get(cache_key)
    if q_vec is None:
        q_vec = embed_texts([query])[0]
        cache.set(cache_key, q_vec.tolist(), timeout=300)
    else:
        q_vec = np.array(q_vec, dtype='float32')

    q_mat = q_vec.reshape(1, -1)

    # Choose index
    index_key = sop_id if sop_id else 'global'
    if index_key not in _INDEX_CACHE:
        if sop_id:
            build_index_for_sop(sop_id)
        else:
            build_global_index()

    if index_key not in _INDEX_CACHE:
        return []

    idx_data = _INDEX_CACHE[index_key]
    faiss_index = idx_data['index']
    chunk_ids = idx_data['chunk_ids']

    k = min(top_k, faiss_index.ntotal)
    if k == 0:
        return []

    scores, indices = faiss_index.search(q_mat, k)

    results = []
    for score, i in zip(scores[0], indices[0]):
        if i < 0 or float(score) < 0.2:  # similarity threshold
            continue
        chunk_id = chunk_ids[i]
        try:
            chunk = SOPChunk.objects.select_related('sop').get(id=chunk_id)
            results.append({
                'chunk_id': chunk.id,
                'sop_id': chunk.sop_id,
                'sop_title': chunk.sop.title,
                'sop_file': chunk.sop.pdf_file.name,
                'page': chunk.page_number,
                'text': chunk.text,
                'score': float(score),
            })
        except SOPChunk.DoesNotExist:
            pass

    return results


# ─── Full SOP processing pipeline ────────────────────────────────────────────

def process_sop(sop_id: int):
    """Main pipeline: PDF → chunks → embeddings → DB. Called by Celery or sync."""
    from sops.models import SOP, SOPChunk

    sop = SOP.objects.get(id=sop_id)
    sop.status = 'processing'
    sop.save(update_fields=['status'])

    try:
        pdf_path = sop.pdf_file.path
        pages = extract_pdf_text(pdf_path)

        if not pages:
            raise ValueError("Could not extract any text from PDF")

        sop.page_count = max(p['page'] for p in pages)
        chunks = chunk_pages(pages)

        # Batch embed all chunks
        texts = [c['text'] for c in chunks]
        embeddings = embed_texts(texts)

        # Bulk-create chunks
        SOPChunk.objects.filter(sop=sop).delete()
        chunk_objs = []
        for c, emb in zip(chunks, embeddings):
            obj = SOPChunk(
                sop=sop,
                chunk_index=c['index'],
                page_number=c['page'],
                text=c['text'],
                token_count=c['word_count'],
            )
            obj.set_embedding(emb.tolist())
            chunk_objs.append(obj)

        SOPChunk.objects.bulk_create(chunk_objs, batch_size=100)

        sop.chunk_count = len(chunk_objs)
        sop.status = 'ready'
        sop.error_message = ''
        sop.save(update_fields=['status', 'chunk_count', 'page_count', 'error_message'])

        # Rebuild index
        build_index_for_sop(sop_id, force=True)
        # Invalidate global index so it rebuilds on next query
        _INDEX_CACHE.pop('global', None)

        logger.info("SOP %d processed: %d chunks", sop_id, len(chunk_objs))
        return True

    except Exception as e:
        logger.exception("Failed to process SOP %d", sop_id)
        sop.status = 'error'
        sop.error_message = str(e)
        sop.save(update_fields=['status', 'error_message'])
        return False
