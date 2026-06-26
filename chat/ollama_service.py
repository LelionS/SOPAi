"""
Ollama integration — fully offline, streaming-ready.
"""
import hashlib
import json
import logging
import time
from typing import Generator

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger('chat')

OLLAMA_URL = settings.OLLAMA_BASE_URL.rstrip('/')
MODEL = settings.OLLAMA_MODEL
TIMEOUT = settings.OLLAMA_TIMEOUT


def _cache_key(prompt: str) -> str:
    return f"ollama_resp_{hashlib.sha256(prompt.encode()).hexdigest()[:32]}"


def check_ollama_health() -> tuple[bool, str]:
    """Quick health check — returns (ok, message)."""
    try:
        r = requests.get(f"{OLLAMA_URL}/api/tags", timeout=3)
        if r.status_code == 200:
            models = [m['name'] for m in r.json().get('models', [])]
            if any(MODEL in m for m in models):
                return True, f"Model '{MODEL}' ready"
            return False, f"Model '{MODEL}' not found. Available: {models}"
        return False, f"Ollama HTTP {r.status_code}"
    except requests.exceptions.ConnectionError:
        return False, "Ollama not running. Start with: ollama serve"
    except Exception as e:
        return False, str(e)


def build_prompt(query: str, context_chunks: list[dict]) -> str:
    """Construct a tight, fast prompt."""
    if not context_chunks:
        return f"""You are a helpful assistant. Answer the user's question using your general knowledge.
At the end, clearly note that no SOP was found for this topic.

Question: {query}

Answer:"""

    context_parts = []
    for i, chunk in enumerate(context_chunks, 1):
        context_parts.append(
            f"[SOP: {chunk['sop_title']}, Page {chunk['page']}]\n{chunk['text']}"
        )

    context_text = '\n\n---\n\n'.join(context_parts)

    return f"""You are an expert assistant answering questions using Standard Operating Procedures (SOPs).

INSTRUCTIONS:
- Answer ONLY based on the SOP context provided below.
- Be concise and precise.
- If the answer is not in the SOPs, say so clearly, then provide a general knowledge answer.
- Always cite which SOP and page you used (e.g. "Per [SOP Name], p.3:").

SOP CONTEXT:
{context_text}

QUESTION: {query}

ANSWER:"""


def query_ollama(prompt: str, use_cache: bool = True) -> dict:
    """
    Send prompt to Ollama. Returns:
    {answer, from_cache, response_time_ms, model, error}
    """
    t0 = time.time()

    # Cache check (exact prompt hash)
    if use_cache:
        ck = _cache_key(prompt)
        cached = cache.get(ck)
        if cached:
            logger.info("Cache HIT for prompt hash")
            return {**cached, 'from_cache': True, 'response_time_ms': int((time.time() - t0) * 1000)}

    try:
        payload = {
            'model': MODEL,
            'prompt': prompt,
            'stream': False,
            'options': {
                'temperature': 0.2,    # low temp = faster, more deterministic
                'top_p': 0.9,
                'num_predict': 600,    # cap output length for speed
                'num_ctx': 2048,
            }
        }
        r = requests.post(
            f"{OLLAMA_URL}/api/generate",
            json=payload,
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        data = r.json()
        answer = data.get('response', '').strip()
        elapsed = int((time.time() - t0) * 1000)

        result = {
            'answer': answer,
            'from_cache': False,
            'response_time_ms': elapsed,
            'model': MODEL,
            'error': None,
        }

        # Cache successful responses
        if use_cache and answer:
            cache.set(_cache_key(prompt), result, timeout=1800)

        return result

    except requests.exceptions.Timeout:
        return {'answer': '', 'from_cache': False, 'response_time_ms': TIMEOUT * 1000,
                'model': MODEL, 'error': 'Ollama timed out. Try a shorter question or restart Ollama.'}
    except requests.exceptions.ConnectionError:
        return {'answer': '', 'from_cache': False, 'response_time_ms': 0,
                'model': MODEL, 'error': 'Cannot connect to Ollama. Run: ollama serve'}
    except Exception as e:
        logger.exception("Ollama error")
        return {'answer': '', 'from_cache': False, 'response_time_ms': 0,
                'model': MODEL, 'error': str(e)}


def query_with_sop_context(query: str, use_cache: bool = True) -> dict:
    """
    Full pipeline:
    1. Search SOP chunks for relevant context
    2. Build prompt
    3. Query Ollama
    4. Return enriched response with references
    """
    from sops.processor import search_chunks

    t0 = time.time()

    # Check query-level cache (query text hash, not prompt hash)
    qk = f"qa_{hashlib.sha256(query.encode()).hexdigest()[:32]}"
    if use_cache:
        cached = cache.get(qk)
        if cached:
            logger.info("Query cache HIT")
            cached['from_cache'] = True
            return cached

    # Retrieve relevant chunks
    chunks = search_chunks(query, top_k=settings.SOP_TOP_K)
    has_sop_context = bool(chunks)

    # Build and send prompt
    prompt = build_prompt(query, chunks)
    llm_result = query_ollama(prompt, use_cache=False)  # don't double-cache

    if llm_result['error']:
        return llm_result

    answer = llm_result['answer']

    # Deduplicate references
    refs = {}
    for c in chunks:
        key = (c['sop_id'], c['page'])
        if key not in refs:
            refs[key] = {
                'sop_id': c['sop_id'],
                'sop_title': c['sop_title'],
                'sop_file': c['sop_file'],
                'page': c['page'],
                'score': round(c['score'], 3),
                'chunk_id': c['chunk_id'],
            }

    result = {
        'answer': answer,
        'references': list(refs.values()),
        'has_sop_context': has_sop_context,
        'from_cache': False,
        'response_time_ms': int((time.time() - t0) * 1000),
        'model': MODEL,
        'error': None,
    }

    if use_cache and answer:
        cache.set(qk, result, timeout=900)  # 15 min

    return result
