"""School news by language, including the last readable article when refresh fails."""

from fastapi import APIRouter, HTTPException, Depends, BackgroundTasks
from pathlib import Path
import httpx
import time
from typing import Optional
from .schemas import ErrorResponse, NewsResponse
from .common import current, logger, security


router = APIRouter()


def get_cache_file_path(lang: str) -> Path:
    """Get the cache file path for a specific language."""
    return current().NEWS_CACHE_DIR / f"{lang}.md"


def get_cache_timestamp_path(lang: str) -> Path:
    """Get the cache timestamp file path for a specific language."""
    return current().NEWS_CACHE_DIR / f"{lang}.timestamp"


def read_from_cache(lang: str) -> Optional[str]:
    """Read cached news content for a language."""
    cache_file = get_cache_file_path(lang)
    try:
        if cache_file.exists():
            logger.info(f"Reading cached news for language '{lang}'")
            return cache_file.read_text(encoding='utf-8')
    except Exception as e:
        logger.warning(f"Failed to read cache for language '{lang}': {e}")
    return None


def get_cache_age(lang: str) -> Optional[float]:
    """Get the age of cached content in seconds. Returns None if no cache exists."""
    timestamp_file = get_cache_timestamp_path(lang)
    try:
        if timestamp_file.exists():
            cache_time = float(timestamp_file.read_text(
                encoding='utf-8').strip())
            return time.time() - cache_time
    except Exception as e:
        logger.warning(
            f"Failed to read cache timestamp for language '{lang}': {e}")
    return None


def is_cache_fresh(lang: str) -> bool:
    """Check if cached content is fresh (less than refresh interval old)."""
    age = get_cache_age(lang)
    if age is None:
        return False
    return age < current().NEWS_CACHE_REFRESH_INTERVAL


def write_to_cache(lang: str, content: str) -> bool:
    """Write news content to cache for a language with timestamp."""
    try:
        current().NEWS_CACHE_DIR.mkdir(parents=True, exist_ok=True)

        # Write content
        cache_file = get_cache_file_path(lang)
        cache_file.write_text(content, encoding='utf-8')

        # Write timestamp
        timestamp_file = get_cache_timestamp_path(lang)
        timestamp_file.write_text(str(time.time()), encoding='utf-8')

        logger.info(f"Cached news for language '{lang}'")
        return True
    except Exception as e:
        logger.error(f"Failed to write cache for language '{lang}': {e}")
        return False


async def fetch_and_cache_news(lang: str) -> Optional[str]:
    """Fetch news from origin and cache it. Returns content or None on failure."""
    creator = current()
    try:
        news_url = f"{creator.LAMB_NEWS_HOME.rstrip('/')}/news_{lang}.md"
        logger.info(f"Fetching news from origin: {news_url}")

        async with httpx.AsyncClient(timeout=creator.NEWS_CACHE_TIMEOUT) as client:
            response = await client.get(news_url)

            if response.is_success and response.text and response.text.strip():
                content = response.text
                write_to_cache(lang, content)
                logger.info(
                    f"Successfully fetched and cached news for language '{lang}' ({len(content)} characters)")
                return content
            else:
                logger.warning(
                    f"Failed to fetch news for language '{lang}': HTTP {response.status_code}")
                return None

    except Exception as e:
        logger.warning(f"Error fetching news for language '{lang}': {e}")
        return None


async def refresh_news_cache_background():
    """Background task to refresh news cache for all supported languages."""
    creator = current()
    logger.info("Starting background news cache refresh")
    for lang in creator.NEWS_SUPPORTED_LANGUAGES:
        try:
            await creator.fetch_and_cache_news(lang)
        except Exception as e:
            logger.error(f"Error refreshing cache for language '{lang}': {e}")
    logger.info("Completed background news cache refresh")


@router.get(
    "/news/{lang}",
    tags=["News"],
    summary="Get News Content by Language",
    description="""Fetches news content from cache or remote markdown file based on the specified language.

Supported languages: en, es, ca, eu (and other language codes)

The content is fetched from: LAMB_NEWS_HOME/news_{lang}.md
Cache is refreshed automatically every hour in the background.

Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/news/es' \\
-H 'Authorization: Bearer <user_token>'
```

Example Success Response:
```json
{
  "success": true,
  "content": "# LAMB News\\n\\nWelcome to LAMB...",
  "lang": "es"
}
```
    """,
    dependencies=[Depends(security)],
    response_model=NewsResponse,
    responses={
        200: {"model": NewsResponse, "description": "News content retrieved successfully"},
        404: {"model": ErrorResponse, "description": "News file not found for specified language"},
        500: {"model": ErrorResponse, "description": "Server error while fetching news"},
    },
)
async def get_news(lang: str, background_tasks: BackgroundTasks):
    """Get news content for a specific language with cache-first strategy and background refresh"""
    try:
        # Validate language parameter (basic validation)
        if not lang or not lang.isalnum() or len(lang) > 10:
            raise HTTPException(
                status_code=400,
                detail="Invalid language code. Must be alphanumeric and max 10 characters."
            )

        # Check if we have fresh cached content
        if is_cache_fresh(lang):
            cached_content = read_from_cache(lang)
            if cached_content is not None:
                logger.info("Serving fresh cached news for language %s", lang)
                return {
                    "success": True,
                    "content": cached_content,
                    "lang": lang
                }

        # Cache is stale or doesn't exist - try to fetch from origin immediately
        logger.info(
            f"Cache is stale or missing for language '{lang}', fetching from origin")
        fresh_content = await current().fetch_and_cache_news(lang)

        if fresh_content is not None:
            # Successfully fetched fresh content
            return {
                "success": True,
                "content": fresh_content,
                "lang": lang
            }

        # Failed to fetch from origin, try to use stale cache
        cached_content = read_from_cache(lang)
        if cached_content is not None:
            logger.info("Using cached news for language %s after refresh failed", lang)
            return {
                "success": True,
                "content": cached_content,
                "lang": lang
            }

        # No cache and origin failed
        raise HTTPException(
            status_code=404,
            detail=f"News content not found for language '{lang}' and no cached version available."
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Unexpected error fetching news for language '{lang}': {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Internal server error while fetching news: {str(e)}"
        )
