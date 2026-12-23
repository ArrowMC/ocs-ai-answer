import asyncio
import json
import logging
import os
import shutil
from pathlib import Path

from app.config import settings
from app.flash import compact_references
from app.search import search_web

logger = logging.getLogger(__name__)
SCRIPT = Path(__file__).with_name("pi-tool.mjs")
TOOL_RULE = '\n若缺少必要事实且尚未检索，可只输出 {"tool":"search"} 请求一次检索。已检索后必须直接给出答案。'
_slots = asyncio.Semaphore(3)


def wants_search(text: str) -> bool:
    try:
        return json.loads(text) == {"tool": "search"}
    except ValueError:
        return False


async def references(title: str, options: str) -> str:
    # Never repeat a paid search if the child fails after receiving the results.
    raw = None
    proc = None

    async def fetch():
        nonlocal raw
        if raw is None:
            raw = ""
            try:
                raw = await search_web(title, options=options) or ""
            except Exception as exc:
                logger.warning("Search unavailable: %s", exc)
        return raw

    async def exchange():
        nonlocal proc
        node = shutil.which("node")
        if not node:
            raise FileNotFoundError("node")
        proc = await asyncio.create_subprocess_exec(
            node, str(SCRIPT), stdin=asyncio.subprocess.PIPE,
            env={k: v for k, v in os.environ.items()
                 if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR"}},
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        proc.stdin.write(b'{"tool":"search"}\n')
        await proc.stdin.drain()
        if json.loads(await proc.stdout.readline()) != {"request": "search"}:
            raise ValueError("Unexpected Pi tool")
        payload = json.dumps({"context": await fetch()}, ensure_ascii=False)
        output, _ = await proc.communicate((payload + "\n").encode())
        result = json.loads(output).get("result")
        if not isinstance(result, str):
            raise ValueError("Invalid Pi result")
        return result

    async with _slots:
        try:
            return await asyncio.wait_for(exchange(), settings.deepseek_search_timeout + 4)
        except (OSError, ValueError, NotImplementedError, asyncio.TimeoutError) as exc:
            logger.warning("Pi unavailable, using local search fallback: %s", exc)
        finally:
            if proc and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
    return compact_references(await fetch())
