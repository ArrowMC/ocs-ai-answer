import unittest
import httpx
from collections import Counter
from unittest.mock import AsyncMock, patch

from app import flash, pi_agent
from app.ai_client import query_ai
from app.router import _process_question


class Usage(unittest.TestCase):
    def test_auto_effort(self):
        for kind, title, image, retry, level in (
            ("single", "选择正确项", False, False, "low"),
            ("single", "电压为5V", False, False, "medium"),
            ("single", "选择正确项", True, False, "medium"),
            ("single", "选择正确项", False, True, "medium"),
            ("multiple", "选择正确项", False, False, "medium"),
        ):
            self.assertEqual(flash.select_effort("auto", title, "", kind, image, retry), level)
            self.assertEqual(flash.select_effort("medium", title, "", kind, image, retry), "medium")

    def test_split_labels(self):
        from app.prompt_builder import parse_ai_response, build_user_prompt
        from app.utils import compute_fingerprint, extract_option_map
        split = "A.\r\n甲\nB．\n乙\n（C）\n丙\nD、\n丁"
        self.assertEqual(extract_option_map(split)[1], dict(A="甲", B="乙", C="丙", D="丁"))
        self.assertEqual(parse_ai_response("B#D", "multiple", split), "乙#丁")
        self.assertEqual(parse_ai_response("B", "judgement", "A.\n对\nB.\n错"), "错误")
        self.assertNotIn("E.", build_user_prompt("题", "single", split))
        self.assertEqual(compute_fingerprint("题", "single", split),
                         compute_fingerprint("题", "single", "丁\n丙\n甲\n乙"))

    def test_medium(self):
        self.assertEqual(flash.thinking_options("medium"),
                         {"thinking": {"type": "enabled"}, "reasoning_effort": "medium"})

    def test_meter(self):
        with patch.object(flash, "_usage", Counter()):
            flash.record_usage(dict(prompt_cache_hit_tokens=100, prompt_cache_miss_tokens=31))
            flash.record_usage(dict(prompt_tokens=40, prompt_tokens_details={"cached_tokens": 30}))
            flash.record_usage({})
            self.assertEqual(flash.stats(), dict(responses=3, measured=2, hit_tokens=130,
                                                 miss_tokens=41, output_tokens=0))


@patch("app.ai_client.settings.ai_model", "deepseek-v4-flash")
@patch("app.ai_client.settings.ai_api_key", "mock")
@patch("app.ai_client.settings.web_search", True)
class Tools(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_cache(self):
        import hashlib
        old_key = hashlib.sha256("题|single|A.||B.||乙||甲".encode()).hexdigest()
        old = dict(title="题", options="A.\n甲\nB.\n乙", answer="乙", type="single")

        async def lookup(key):
            return old if key == old_key else None

        with patch("app.router.get_question", side_effect=lookup), \
             patch("app.router.query_ai", return_value="甲") as ai, patch("app.router.upsert_question"):
            self.assertEqual((await _process_question("题", "乙\n甲", "single")).data.answer, "乙")
            ai.assert_not_awaited()
            old["answer"] = "A."
            self.assertEqual((await _process_question("题", "乙\n甲", "single")).data.answer, "甲")
            ai.assert_awaited_once()

    async def test_ocs_round_trip(self):
        from app.main import app
        from app import database
        with patch.object(flash, "effort", "medium"), patch.object(database, "_db", None), \
             patch.object(database.settings, "database_path", ":memory:"), \
             patch.object(database.settings, "auth_token", "test"), \
             patch("app.pi_agent.search_web", return_value="[1] 资料\n答案为乙") as search, \
             patch("app.ai_client._call_ai", return_value=('{"answer":"B"}', 'stop', '')) as call:
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                             base_url="http://test", headers={"X-Token": "test"}) as client:
                    body = dict(question="根据教材选择", type=1, options=["甲", "乙"])
                    first = (await client.post("/query", json=body)).json()
                    self.assertEqual(first["data"], dict(question=body["question"], type="single", answer="乙"))
                    cached = (await client.get("/query", params=dict(
                        title=body["question"], type="single", options="乙\n甲"))).json()
                    self.assertEqual(first["data"], cached["data"])
                    call.assert_awaited_once()
                    search.assert_awaited_once()
                    self.assertEqual((await client.post("/reload", json=body)).json()["code"], 0)
                    self.assertEqual(call.await_count, 2)
                    db = await database.get_db()
                    rows = await (await db.execute("SELECT source,effort,correct FROM attempts ORDER BY id")).fetchall()
                    self.assertEqual([tuple(r) for r in rows], [(s, "medium", None) for s in ("ai", "cache", "ai")])
                    self.assertEqual(set((await client.get("/stats")).json()["data"]),
                                     {"total", "hit_count", "miss_count"})
            finally:
                await database.close_db()

    async def test_pi_real_runtime(self):
        sample = "[1] 标题 (score: 1.00)\n甲\n\n[2] 重复\n甲\n\n[3] 资料\n乙"
        with patch("app.pi_agent.search_web", return_value=sample) as search, \
             patch("app.pi_agent.compact_references", side_effect=AssertionError("Pi failed")):
            self.assertEqual(await pi_agent.references("题", ""), "标题 甲\n资料 乙")
            search.assert_awaited_once()

    async def test_fallback(self):
        with patch("app.pi_agent.shutil.which", return_value=None), \
             patch("app.pi_agent.search_web", return_value="资料") as search:
            self.assertEqual(await pi_agent.references("题", ""), "资料")
            search.assert_awaited_once()

    async def test_request(self):
        with patch("app.ai_client._call_ai", new_callable=AsyncMock) as call, \
             patch("app.pi_agent.references", return_value="资料") as search:
            call.side_effect = [('{"tool":"search"}', 'stop', ''), ('B', 'stop', '')]
            self.assertEqual(await query_ai("题", "甲\n乙", "single"), "乙")
            search.assert_awaited_once()
            first, second = [c.args for c in call.await_args_list]
            self.assertEqual(first[0], flash.SYSTEM + pi_agent.TOOL_RULE)
            self.assertEqual(first[0], second[0])
            self.assertTrue(second[1].startswith(first[1]))

    async def test_simple(self):
        with patch("app.ai_client._call_ai", return_value=("A", "stop", "")) as call, \
             patch("app.pi_agent.references") as search:
            self.assertEqual(await query_ai("1+1", "2\n3", "single"), "2")
            search.assert_not_awaited()
            call.assert_awaited_once()

    async def test_cached(self):
        cached = dict(title="题", type="single", answer="乙")
        with patch("app.router.get_question", return_value=cached), patch("app.router.query_ai") as ai:
            response = await _process_question("题", "甲\n乙", "single")
            self.assertEqual(response.data.answer, "乙")
            ai.assert_not_awaited()
