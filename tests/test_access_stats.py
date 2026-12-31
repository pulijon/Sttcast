"""Registro de accesos del cliente RAG.

Ejecutar con: python tests/test_access_stats.py
"""
import asyncio
import sys
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rag" / "client"))

import access_stats as a  # noqa: E402

CHROME = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/143.0 Safari/537.36"


class ClassifyTest(unittest.TestCase):
    def section(self, method, path):
        access = a.classify_request(method, path)
        return access and access.section

    def test_known_parts(self):
        for method, path, section in (
            ("GET", "/", "home"), ("POST", "/api/ask", "ask"),
            ("POST", "/api/speaker_stats", "speakers"), ("GET", "/api/faq", "faq"),
            ("GET", "/savedquery/abc", "savedquery"), ("GET", "/api/savedquery/abc", "savedquery"),
            ("GET", "/queries/map", "map"), ("GET", "/queries/city/León", "geo"),
            ("GET", "/transcripts/gr020_whisper_es.html", "transcript"),
            ("GET", "/transcripts/gr020.mp3", "audio"), ("POST", "/api/vote/abc", "vote"),
        ):
            self.assertEqual(self.section(method, path), section, path)
            self.assertIn(section, a.SECTIONS)

    def test_ignored(self):
        for method, path in (
            ("GET", "/pgv/clave"), ("GET", "/.env"), ("GET", "/admin"), ("HEAD", "/"),
            ("GET", "/static/js/admin.js"), ("POST", "/api/context_filters"),
            ("POST", "/api/gen_stats"), ("GET", "/api/ask"), ("GET", "/transcripts/.env"),
            ("GET", "/api/admin/queries"),
        ):
            self.assertIsNone(self.section(method, path), path)

    def test_only_files_requested_in_chunks_count_once_a_day(self):
        self.assertTrue(a.classify_request("GET", "/transcripts/a.mp3").once_a_day)
        self.assertTrue(a.classify_request("GET", "/transcripts/a.pdf").once_a_day)
        self.assertFalse(a.classify_request("GET", "/transcripts/a.html").once_a_day)

    def test_bots(self):
        for ua in ("", None, "Mozilla/5.0", "curl/8.1", "Googlebot/2.1",
                   "facebookexternalhit/1.1", "python-requests/2.32"):
            self.assertTrue(a.is_bot(ua), ua)
        for ua in (CHROME, "Mozilla/5.0 (Linux; Android 12; CUBOT NOTE 20) Chrome/120 Safari/537.36"):
            self.assertFalse(a.is_bot(ua), ua)

    def test_forged_ip_is_discarded(self):
        self.assertEqual(a.valid_ip(" 1.2.3.4 "), "1.2.3.4")
        self.assertEqual(a.valid_ip("2001:DB8::1"), "2001:db8::1")
        for ip in ("<script>", "unknown", "", None):
            self.assertIsNone(a.valid_ip(ip))


class MiddlewareTest(unittest.TestCase):
    def call(self, path="/", status=200, session=None):
        recorder = mock.Mock()

        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": status, "headers": []})
            await send({"type": "http.response.body", "body": b"a", "more_body": True})
            await send({"type": "http.response.body", "body": b"b"})

        sent = []

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "method": "GET", "path": path, "session": session or {},
                 "headers": [(b"user-agent", CHROME.encode())]}
        middleware = a.AccessLogMiddleware(app, recorder, lambda request: "1.2.3.4")
        asyncio.run(middleware(scope, None, send))
        self.assertEqual([m.get("body") for m in sent], [None, b"a", b"b"])
        return recorder.record

    def test_records_once(self):
        self.call().assert_called_once_with(a.Access("home"), "1.2.3.4", CHROME)

    def test_not_recorded(self):
        self.call(path="/pgv/clave").assert_not_called()
        self.call(path="/savedquery/x", status=404).assert_not_called()
        self.call(session={"is_admin": True}).assert_not_called()


class RecorderTest(unittest.TestCase):
    def test_database_errors_do_not_stop_recording(self):
        saved = []

        class Conn:
            async def execute(self, sql, *args):
                if "INSERT" not in sql:
                    return "DELETE 0"
                if args[1] == "ask":
                    raise RuntimeError("fallo")
                saved.append((args[1], args[3], args[5]))
                return "INSERT 0 1"

        class Database:
            is_available = True

            @asynccontextmanager
            async def get_connection(self):
                yield Conn()

        async def run():
            recorder = a.AccessRecorder(Database(), lambda ip: {"country": "España"})
            recorder.record(a.Access("home"), "1.2.3.4", CHROME)  # sin arrancar: se ignora
            await recorder.start("Podcast")
            for section in ("home", "ask", "faq"):
                recorder.record(a.Access(section), "1.2.3.4", CHROME)
            await recorder.stop()

        with self.assertLogs(a.logger, "ERROR"):
            asyncio.run(run())
        self.assertEqual(saved, [("home", "1.2.3.4", "España"), ("faq", "1.2.3.4", "España")])


if __name__ == "__main__":
    unittest.main()
