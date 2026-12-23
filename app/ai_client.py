import asyncio
import logging

import httpx
from app import flash, pi_agent
from app.config import settings
from app.prompt_builder import (
    SYSTEM_PROMPT_DEEP,
    build_user_content,
    build_user_prompt,
    parse_ai_response,
)

logger = logging.getLogger(__name__)

_client: httpx.AsyncClient | None = None


def get_client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=settings.ai_timeout,
            proxy=settings.proxy_url or None,
        )
    return _client


async def close_client() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def _resolve_model_config(has_images: bool) -> tuple[str, str, str]:
    """Return (base_url, api_key, model) for text or vision requests."""
    if has_images:
        base_url = (settings.vision_base_url or settings.ai_base_url).rstrip("/")
        api_key = settings.vision_api_key or settings.ai_api_key
        model = settings.vision_model or settings.ai_model
        return base_url, api_key, model
    return settings.ai_base_url.rstrip("/"), settings.ai_api_key, settings.ai_model


async def _call_ai(
    system_prompt: str,
    user_content: str | list[dict],
    max_tokens: int,
    base_url: str,
    api_key: str,
    model: str,
    effort: str | None = None,
) -> tuple[str, str, str]:
    """Single AI call, returns (content, finish_reason, reasoning_content). Raises on failure."""
    client = get_client()

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": settings.ai_temperature,
        "max_tokens": max_tokens,
    }

    if flash.is_flash(model) and effort:
        payload.update(flash.thinking_options(effort))
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    resp = await client.post(
        f"{base_url}/chat/completions",
        json=payload,
        headers=headers,
    )
    resp.raise_for_status()
    data = resp.json()
    if flash.is_flash(model) and isinstance(data, dict):
        flash.record_usage(data.get("usage"))
    try:
        choice = data["choices"][0]
        message = choice["message"]
        content = (message.get("content") or "").strip()
        reasoning = (message.get("reasoning_content") or "").strip()
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid AI response structure") from exc
    finish = choice.get("finish_reason", "unknown")

    logger.info(
        "AI raw response (model=%s, content=%d chars, reasoning=%d chars, finish=%s): %s",
        model,
        len(content),
        len(reasoning),
        finish,
        content[:300],
    )
    if settings.debug:
        if reasoning:
            logger.debug("AI reasoning:\n%s", reasoning)
        logger.debug("AI full response:\n%s", content)

    return content, finish, reasoning


async def query_ai(
    title: str,
    options: str,
    qtype: str,
    images: list[str] | None = None,
    suggestion_title: str = "",
    suggestion_options: str = "",
) -> str:
    """Send question to AI with deep reasoning, optional web search, and multimodal image support."""
    active_images = (images or [])[: settings.vision_max_images]
    has_images = len(active_images) > 0
    base_url, api_key, model = _resolve_model_config(has_images)

    if not api_key:
        raise RuntimeError("AI_API_KEY is not configured")

    # Build search context for first encounter using DeepSeek Search API
    search_context = ""
    search_title = suggestion_title or title
    search_opts = suggestion_options or options
    searched = settings.web_search and flash.needs_reference(search_title, qtype, search_opts)
    if searched:
        search_context = await pi_agent.references(search_title, search_opts) or "已检索，无可用资料"

    user_prompt = build_user_prompt(
        title=title,
        qtype=qtype,
        options=options,
        search_context=search_context,
        suggestion_title=suggestion_title if has_images else "",
        suggestion_options=suggestion_options if has_images else "",
        image_count=len(active_images),
    )
    user_content = build_user_content(user_prompt, active_images if has_images else None)

    logger.info(
        "AI query (deep): model=%s, title=%s, type=%s, images=%d, search=%s",
        model,
        search_title.split("data:image/")[0][:80],
        qtype,
        len(active_images),
        "yes" if search_context else "no",
    )
    logger.debug("User prompt:\n%s", user_prompt)

    current_max_tokens = settings.ai_max_tokens_deep

    for attempt in range(3):
        try:
            level = flash.select_effort(flash.effort, title, options, qtype, has_images, attempt > 0)
            usage = flash.request_usage.get()
            if usage is not None:
                usage["effort"] = level
            content, finish, reasoning = await _call_ai(
                (flash.SYSTEM if flash.is_flash(model) else SYSTEM_PROMPT_DEEP)
                + (pi_agent.TOOL_RULE if settings.web_search else ""),
                user_content,
                current_max_tokens,
                base_url=base_url,
                api_key=api_key,
                model=model,
                effort=level,
            )

            if finish == "length":
                if attempt == 2:
                    raise RuntimeError("AI response repeatedly truncated")
                current_max_tokens = max(current_max_tokens, min(current_max_tokens * 2, 16384))
                continue
            if not content or finish == "content_filter":
                raise ValueError("No usable AI content")
            if pi_agent.wants_search(content):
                if not settings.web_search or searched or attempt == 2:
                    raise ValueError("Search unavailable or already used")
                searched = True
                search_context = await pi_agent.references(search_title, search_opts)
                user_prompt += "\n已检索，参考资料：\n" + (search_context or "无可用资料")
                user_content = build_user_content(user_prompt, active_images if has_images else None)
                continue
            return parse_ai_response(content, qtype=qtype, options=options)

        except ValueError as exc:
            logger.warning("Invalid AI answer (attempt %d/3): %s", attempt + 1, exc)
            if attempt == 2:
                raise
            user_prompt += '\n请重新核对题目，严格按题型只返回 {"answer":"..."}，选项字母必须存在。'
            user_content = build_user_content(user_prompt, active_images if has_images else None)
            await asyncio.sleep(attempt + 1)
        except httpx.HTTPStatusError as e:
            body_preview = e.response.text[:500]
            logger.error(
                "AI API error (attempt %d/3): status=%d, model=%s, body=%s",
                attempt + 1,
                e.response.status_code,
                model,
                body_preview,
            )
            # Graceful fallback when current model doesn't support multimodal image_url (HTTP 400)
            if has_images and e.response.status_code == 400 and attempt < 2:
                logger.warning(
                    "Model '%s' rejected multimodal image payload (HTTP 400). "
                    "Falling back to text-only mode. Set VISION_MODEL/VISION_BASE_URL/VISION_API_KEY "
                    "to a vision-capable model for full image/formula support.",
                    model,
                )
                has_images = False
                base_url, api_key, model = _resolve_model_config(False)
                user_prompt = build_user_prompt(
                    title=title,
                    qtype=qtype,
                    options=options,
                    search_context=search_context,
                )
                user_content = user_prompt
                continue

            if attempt < 2 and (e.response.status_code >= 500 or e.response.status_code in (408, 429)):
                await asyncio.sleep((attempt + 1) * 2)
            else:
                raise RuntimeError(
                    f"AI API error (status {e.response.status_code}): {e.response.text[:300]}"
                )
        except httpx.TransportError as e:
            logger.error("AI API connection error (attempt %d/3): %s", attempt + 1, e)
            if attempt < 2:
                await asyncio.sleep((attempt + 1) * 2)
            else:
                raise RuntimeError(f"AI API connection error: {e}")

    raise RuntimeError("AI API: max retries exceeded (empty responses)")
