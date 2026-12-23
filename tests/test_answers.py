import unittest
from unittest.mock import AsyncMock, patch

from app.ai_client import query_ai
from app.prompt_builder import parse_ai_response as parse
from app.router import _process_question
from app.utils import compute_fingerprint


OPTIONS = "A. 甲\nB. 乙\nC. 丙"


class Answers(unittest.TestCase):
    def test_final_answer(self):
        self.assertEqual(parse('A 错误，B 正确\n答案：B', 'single', OPTIONS), '乙')
        self.assertEqual(parse('A 错误\n最终答案：正确', 'judgement'), '正确')
        self.assertEqual(parse('A', 'judgement', 'A. 不正确\nB. 正确'), '错误')
        self.assertEqual(parse('{"answer":false}', 'judgement'), '错误')

    def test_multiple(self):
        for response in ('答案：A、C', 'AC', '{"answer":["A","C","A"]}', '甲#丙'):
            self.assertEqual(parse(response, 'multiple', OPTIONS), '甲#丙')

    def test_invalid(self):
        for response in ('A#C', 'D', 'A 正确，B 错误', '{"answer":null}', '{"answer":"A"'):
            with self.assertRaises(ValueError):
                parse(response, 'single', OPTIONS)

    def test_completion(self):
        self.assertEqual(parse('{"answer":["维生素 A",0]}', 'completion'), '维生素 A#0')
        self.assertEqual(parse('维生素 A', 'completion'), '维生素 A')

    def test_cache_identity(self):
        def key(opts, **kw):
            return compute_fingerprint("题", "single", opts, **kw)
        self.assertEqual(key(OPTIONS), key("丙\n乙\n甲"))
        self.assertEqual(len({key(OPTIONS), key(OPTIONS, images=["1","2"]),
                              key(OPTIONS, images=["2","1"]),
                              key(OPTIONS, images=["1","2"], suggestion_title="图")}), 4)


@patch("app.ai_client.settings.web_search", False)
@patch("app.ai_client.settings.ai_api_key", "mock")
@patch("app.ai_client.asyncio.sleep", new_callable=AsyncMock)
@patch("app.ai_client._call_ai", new_callable=AsyncMock)
class Retries(unittest.IsolatedAsyncioTestCase):
    async def test_recover(self, call, sleep):
        call.side_effect = [('A', 'length', ''), ('D', 'stop', ''), ('B', 'stop', '')]
        self.assertEqual(await query_ai("题", OPTIONS, "single"), "乙")
        self.assertEqual(call.await_count, 3)

    async def test_no_bad_cache(self, call, sleep):
        with patch("app.router.upsert_question", new_callable=AsyncMock) as save:
            for finish, content in [('length', 'A'), ('stop', 'Z')]:
                call.return_value = (content, finish, '')
                result = await _process_question("题", OPTIONS, "single", force_refresh=True)
                self.assertNotEqual(result.code, 0)
                save.assert_not_awaited()
            self.assertEqual(call.await_count, 6)
