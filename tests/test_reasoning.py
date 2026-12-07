import asyncio
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chat
from auth import Cancelled


class ReasoningTest(unittest.TestCase):
    def test_default_omits_reasoning_but_none_is_sent(self):
        auth = Mock()
        auth.access_token.return_value = 'test'
        text = '{"ja":"こんにちは。","zh":"你好。"}'
        with patch('core.instructions', return_value='角色设定'), patch('chat.stream_response', return_value=(text, 'model')) as stream:
            chat.reply(auth, 'demo', [], 'model', threading.Event())
            self.assertNotIn('reasoning', stream.call_args.args[1])
            chat.reply(auth, 'demo', [], 'model', threading.Event(), 'none')
            self.assertEqual(stream.call_args.args[1]['reasoning'], {'effort':'none'})
            with self.assertRaises(ValueError):
                chat.reply(auth, 'demo', [], 'model', threading.Event(), 'ultra')

    def test_cancel_interrupts_silent_reasoning_stream(self):
        closed = threading.Event()
        cancel = threading.Event()

        class SilentStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                await asyncio.sleep(60)
                yield b''

            async def aclose(self):
                closed.set()

        real_client = httpx.AsyncClient
        transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=SilentStream()))
        timer = threading.Timer(0.2, cancel.set)
        started = time.monotonic()
        timer.start()
        try:
            with patch('chat.httpx.AsyncClient', side_effect=lambda **kw: real_client(transport=transport, **kw)):
                with self.assertRaises(Cancelled):
                    asyncio.run(chat.stream_response('test', {}, cancel))
            self.assertLess(time.monotonic()-started, 2)
            self.assertTrue(closed.is_set())
        finally:
            timer.cancel()


if __name__ == '__main__':
    unittest.main()
