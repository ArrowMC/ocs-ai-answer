"""Opt-in local evaluation for the standalone Flash instance."""
import logging
from collections import Counter
from functools import wraps

from app import flash
from app.database import get_db

SCHEMA = """CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
    title TEXT, options TEXT, answer TEXT, source TEXT, effort TEXT,
    calls INTEGER, measured INTEGER, hit INTEGER, miss INTEGER, output INTEGER,
    correct INTEGER DEFAULT NULL CHECK(correct IN (0,1))
)"""


def observe(fn):
    @wraps(fn)
    async def wrapper(title, options=None, *args, **kwargs):
        if flash.effort is None or not title.strip():
            return await fn(title, options, *args, **kwargs)
        count = Counter()
        token = flash.request_usage.set(count)
        try:
            response = await fn(title, options, *args, **kwargs)
            try:
                db = await get_db()
                await db.execute(SCHEMA)
                source = "error" if response.code else "cache" if "cached" in response.msg else "ai"
                await db.execute(
                    """INSERT INTO attempts(title,options,answer,source,effort,calls,measured,hit,miss,output)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (title, str(options or ""), response.data.answer if response.data else "",
                     source, count.get("effort", flash.effort), count["responses"], count["measured"],
                     count["hit_tokens"], count["miss_tokens"], count["output_tokens"]),
                )
                await db.commit()
            except Exception:
                logging.getLogger(__name__).exception("Could not record trial")
            return response
        finally:
            flash.request_usage.reset(token)
    return wrapper
