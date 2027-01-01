"""Private admin gateway checks without a live browser or Telegram token."""

import asyncio
import os
import unittest
from io import BytesIO
from unittest.mock import patch

from fastapi import Request
from fastapi.responses import Response


class AdminGatewayTests(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "collector worker requires Linux fcntl")
    def test_collector_sends_private_gateway_token(self):
        from app.collector.worker import api_call

        with patch.dict(os.environ, {"ADMIN_API_TOKEN": "test-internal-token"}), \
             patch("app.collector.worker.request.urlopen", return_value=BytesIO(b"{}")) as open_url:
            self.assertEqual(api_call("/v1/admin/suppliers"), {})
        request = open_url.call_args.args[0]
        self.assertEqual(request.get_header("X-stockhub-internal-token"), "test-internal-token")

    def test_admin_routes_require_gateway_token_and_write_header(self):
        from app.main import require_csrf_header

        async def call_next(_request):
            return Response(status_code=204)

        def response(path, method="GET", headers=()):
            scope = {"type": "http", "method": method, "path": path,
                     "headers": [(key.lower().encode(), value.encode()) for key, value in headers]}
            return asyncio.run(require_csrf_header(Request(scope), call_next))

        secret = "a" * 43
        with patch.dict(os.environ, {"ADMIN_API_TOKEN": secret}):
            self.assertEqual(response("/v1/admin/overview").status_code, 403)
            self.assertEqual(response("/v1/admin/overview", headers=[
                ("X-StockHub-Internal-Token", "incorrect")]).status_code, 403)
            trusted = [("X-StockHub-Internal-Token", secret)]
            self.assertEqual(response("/v1/admin/overview", headers=trusted).status_code, 204)
            self.assertEqual(response("/v1/admin/import", "POST", trusted).status_code, 403)
            self.assertEqual(response("/v1/admin/import", "POST", trusted + [
                ("X-StockHub-Request", "1")]).status_code, 204)
            self.assertEqual(response("/health/live").status_code, 204)
