import asyncio
import weakref

from fastapi import APIRouter, Body, Query

from app.ai_client import query_ai
from app import flash
from app.trial import observe
from app.database import get_question, get_stats, upsert_question
from app.models import QueryData, QueryRequest, QueryResponse, StatsData, StatsResponse
from app.utils import (
    compute_fingerprint,
    compute_options_hash,
    extract_option_map,
    legacy_split_key,
    normalize,
    normalize_images,
    normalize_options,
    normalize_type,
)

router = APIRouter()

# Statistics (in-process counters)
_cache_hits = 0
_cache_misses = 0

# Per-fingerprint locks to deduplicate concurrent identical OCS requests
_inflight_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()


def _get_lock(fingerprint: str) -> asyncio.Lock:
    lock = _inflight_locks.get(fingerprint)
    if lock is None:
        lock = asyncio.Lock()
        _inflight_locks[fingerprint] = lock
    return lock


def _extract_params(
    body: QueryRequest | None = None,
    title_q: str | None = None,
    question_q: str | None = None,
    options_q: str | None = None,
    type_q: str | None = None,
) -> tuple[
    str,
    str | list[str] | None,
    str | int | None,
    list[str] | str | None,
    str | None,
    str | list[str] | None,
]:
    """Extract params from JSON body first, fall back to query string."""
    if body:
        body_title = body.resolved_title()
        if body_title:
            return (
                body_title,
                body.options if body.options is not None else options_q,
                body.type if body.type is not None else type_q,
                body.images,
                body.suggestion_title,
                body.suggestion_options,
            )
    return (title_q or question_q or ""), options_q, type_q, None, None, None


@observe
async def _process_question(
    title: str,
    options: str | list[str] | None = None,
    qtype: str | int | None = None,
    images: list[str] | str | None = None,
    suggestion_title: str | None = None,
    suggestion_options: str | list[str] | None = None,
    force_refresh: bool = False,
) -> QueryResponse:
    global _cache_hits, _cache_misses

    norm_title = normalize(title)
    norm_type = normalize_type(qtype)
    norm_options = normalize_options(options)
    norm_images = normalize_images(images)
    norm_suggestion_title = normalize(suggestion_title)
    norm_suggestion_options = normalize_options(suggestion_options)

    if not norm_title:
        return QueryResponse(code=4, msg="Title is required")

    fingerprint = compute_fingerprint(
        norm_title, norm_type, norm_options, images=norm_images,
        suggestion_title=norm_suggestion_title, suggestion_options=norm_suggestion_options,
    )
    opts_hash = compute_options_hash(norm_options)

    async def lookup():
        cached = await get_question(fingerprint)
        if cached is not None or norm_images or norm_type not in ("single", "multiple", "judgement"):
            return cached
        legacy = legacy_split_key(norm_title, norm_type, norm_options)
        if not legacy:
            return None
        old = await get_question(legacy)
        if not old:
            return None
        # Never reuse an old bare label or a result from a different option set.
        _, current = extract_option_map(norm_options)
        _, previous = extract_option_map(old["options"])
        if sorted(current.values()) != sorted(previous.values()):
            return None
        if norm_type == "judgement":
            return old if old["answer"] in ("正确", "错误") else None
        parts = old["answer"].split("#") if norm_type == "multiple" else [old["answer"]]
        return old if all(p in current.values() for p in parts) else None

    # Fast-path cache check without lock
    if not force_refresh:
        cached = await lookup()
        if cached is not None:
            _cache_hits += 1
            return QueryResponse(
                code=0,
                data=QueryData(
                    question=cached["title"],
                    answer=cached["answer"],
                    type=cached["type"],
                ),
                msg="success (cached)",
            )

    # Deduplicate concurrent misses for the exact same question
    lock = _get_lock(fingerprint)
    async with lock:
        if not force_refresh:
            cached = await lookup()
            if cached is not None:
                _cache_hits += 1
                return QueryResponse(
                    code=0,
                    data=QueryData(
                        question=cached["title"],
                        answer=cached["answer"],
                        type=cached["type"],
                    ),
                    msg="success (cached)",
                )

        _cache_misses += 1

        try:
            answer = await query_ai(
                norm_title,
                norm_options,
                norm_type,
                images=norm_images,
                suggestion_title=norm_suggestion_title,
                suggestion_options=norm_suggestion_options,
            )
        except RuntimeError as e:
            return QueryResponse(code=2, msg=str(e))
        except ValueError as e:
            return QueryResponse(code=3, msg=str(e))

        await upsert_question(
            fingerprint, norm_title, norm_options, norm_type, answer, opts_hash
        )

        return QueryResponse(
            code=0,
            data=QueryData(question=norm_title, answer=answer, type=norm_type),
            msg="success (ai)",
        )


@router.get("/query")
async def query_get(
    title: str = Query(""),
    question: str = Query(""),
    options: str | None = Query(None),
    type: str | None = Query(None),
):
    return await _process_question(title or question, options, type)


@router.post("/query")
async def query_post(
    body: QueryRequest | None = Body(None),
    title: str = Query(""),
    question: str = Query(""),
    options: str | None = Query(None),
    type: str | None = Query(None),
):
    t, o, ty, imgs, st, so = _extract_params(body, title, question, options, type)
    return await _process_question(
        t, o, ty, images=imgs, suggestion_title=st, suggestion_options=so
    )


@router.get("/reload")
async def reload_get(
    title: str = Query(""),
    question: str = Query(""),
    options: str | None = Query(None),
    type: str | None = Query(None),
):
    return await _process_question(title or question, options, type, force_refresh=True)


@router.post("/reload")
async def reload_post(
    body: QueryRequest | None = Body(None),
    title: str = Query(""),
    question: str = Query(""),
    options: str | None = Query(None),
    type: str | None = Query(None),
):
    t, o, ty, imgs, st, so = _extract_params(body, title, question, options, type)
    return await _process_question(
        t, o, ty, images=imgs, suggestion_title=st, suggestion_options=so, force_refresh=True
    )


@router.get("/stats")
async def stats():
    global _cache_hits, _cache_misses
    db_stats = await get_stats()
    return StatsResponse(
        data=StatsData(
            total=db_stats["total"],
            hit_count=_cache_hits,
            miss_count=_cache_misses,
        ),
    )


@router.get("/flash-stats")
async def flash_stats():
    return flash.stats()


@router.get("/")
@router.head("/")
async def root():
    return {"service": "OCS AI Question Bank", "version": "2.0.0"}


@router.get("/health")
@router.head("/health")
async def health():
    return {"status": "ok"}
