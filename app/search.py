import logging
import re

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

_search_client: httpx.AsyncClient | None = None

# Leading question tags/numbers like "【单选题】", "(多选题)", "1."
_LEADING_TAG_RE = re.compile(
    r"^\s*(?:[\[【\(（]\s*(?:单选|多选|判断|填空|简答|问答|不定项)题?\s*[\]】\)）]|\d+\s*[\.\、\)\）])\s*"
)
_IMG_PLACEHOLDER_RE = re.compile(r"\[图片\d+\]")
_URL_RE = re.compile(r"https?://\S+")
_WHITESPACE_RE = re.compile(r"\s+")

# DeepSeek Search API enforces 1..128 Unicode characters for `query`
_MAX_QUERY_LEN = 128
_MAX_ORI_QUESTION_LEN = 500
_MAX_CONTENT_SNIPPET = 1200


def get_search_client() -> httpx.AsyncClient:
    global _search_client
    if _search_client is None:
        _search_client = httpx.AsyncClient(
            timeout=settings.deepseek_search_timeout,
            proxy=settings.proxy_url or None,
        )
    return _search_client


async def close_search_client() -> None:
    global _search_client
    if _search_client is not None:
        await _search_client.aclose()
        _search_client = None


def _resolve_api_key() -> str:
    """Resolve DeepSeek Search API key.

    Uses DEEPSEEK_SEARCH_API_KEY if set; otherwise automatically reuses AI_API_KEY
    when AI_BASE_URL points to DeepSeek.
    """
    if settings.deepseek_search_api_key.strip():
        return settings.deepseek_search_api_key.strip()
    if "deepseek" in settings.ai_base_url.lower() and settings.ai_api_key.strip():
        return settings.ai_api_key.strip()
    return ""


def _build_search_query(question: str) -> str:
    """Clean question text (removing image placeholders/URLs) and fit DeepSeek's 128-char limit."""
    cleaned = _LEADING_TAG_RE.sub("", question.strip())
    cleaned = _IMG_PLACEHOLDER_RE.sub(" ", cleaned)
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) < 2:
        return ""
    if len(cleaned) <= _MAX_QUERY_LEN:
        return cleaned
    return cleaned[:_MAX_QUERY_LEN].rstrip()


async def search_web(
    question: str,
    options: str = "",
    max_results: int | None = None,
) -> str:
    """Query DeepSeek official Search API and return formatted LLM reference context."""
    api_key = _resolve_api_key()
    if not api_key:
        logger.warning(
            "DeepSeek web search skipped: set DEEPSEEK_SEARCH_API_KEY "
            "(or use DeepSeek as AI_BASE_URL with AI_API_KEY)"
        )
        return ""

    query = _build_search_query(question)
    if not query:
        return ""

    count = max(1, min(50, max_results or settings.deepseek_search_count))
    ori_question = question.strip()
    if options:
        ori_question = f"{ori_question}\n{options.strip()}"
    ori_question = ori_question[:_MAX_ORI_QUESTION_LEN]

    payload = {
        "query": query,
        "count": count,
        "ori_question": ori_question,
        "need_content": settings.deepseek_search_need_content,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    logger.info("DeepSeek search: query=%s (count=%d)", query, count)

    try:
        client = get_search_client()
        resp = await client.post(
            settings.deepseek_search_base_url,
            json=payload,
            headers=headers,
        )
        resp.raise_for_status()
        data = resp.json()
    except httpx.HTTPStatusError as e:
        logger.warning(
            "DeepSeek search HTTP error (status=%d): %s",
            e.response.status_code,
            e.response.text[:300],
        )
        return ""
    except (httpx.TimeoutException, httpx.ConnectError) as e:
        logger.warning("DeepSeek search network error: %s", e)
        return ""
    except Exception as e:
        logger.warning("DeepSeek search unexpected error: %s", e)
        return ""

    raw_results = data.get("results") or []
    if not raw_results:
        logger.info("DeepSeek search: 0 results")
        return ""

    # Sort by rerank_score descending (DeepSeek score range: 0..3, >=1.5 high quality)
    sorted_results = sorted(
        raw_results,
        key=lambda r: float(r.get("rerank_score") or 0.0),
        reverse=True,
    )

    filtered = [
        r for r in sorted_results
        if float(r.get("rerank_score") or 0.0) >= settings.deepseek_search_min_score
    ]
    selected = filtered if filtered else sorted_results[:2]
    selected = selected[:count]

    formatted: list[str] = []
    for idx, item in enumerate(selected, start=1):
        title = (item.get("title") or "").strip()
        summary = (item.get("summary") or item.get("snippet") or "").strip()
        content = (item.get("content") or "").strip() if settings.deepseek_search_need_content else ""
        score = item.get("rerank_score")

        if not title and not summary and not content:
            continue

        header = f"[{idx}] {title}" if title else f"[{idx}]"
        if score is not None:
            header += f" (score: {float(score):.2f})"

        body = summary
        if content:
            body = f"{summary}\n{content[:_MAX_CONTENT_SNIPPET]}" if summary else content[:_MAX_CONTENT_SNIPPET]

        formatted.append(f"{header}\n{body}")

    if not formatted:
        logger.info("DeepSeek search: no usable results after filtering")
        return ""

    result_text = "\n\n".join(formatted)
    logger.info("DeepSeek search: %d usable results (%d chars)", len(formatted), len(result_text))
    if settings.debug:
        logger.debug("DeepSeek search context:\n%s", result_text)
    return result_text
