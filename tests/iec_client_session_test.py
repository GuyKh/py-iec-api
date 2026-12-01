import unittest

import aiohttp

from iec_api.iec_client import IecClient


class IecClientSessionTest(unittest.IsolatedAsyncioTestCase):
    async def test_trace_config_not_duplicated_on_shared_session(self):
        async with aiohttp.ClientSession() as session:
            for _ in range(3):
                IecClient(123456782, session=session)
            self.assertEqual(len(session.trace_configs), 1)


if __name__ == "__main__":
    unittest.main()
