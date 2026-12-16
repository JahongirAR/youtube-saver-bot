import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


from bot import YouTubeSaverBot as bot_app
from bot import db


class YoutubeUrlTests(unittest.TestCase):
    def test_only_youtube_hosts_are_accepted(self):
        valid = (
            "https://youtube.com/watch?v=abc",
            "https://www.youtube.com/playlist?list=x",
            "https://youtu.be/abc",
        )
        invalid = (
            "https://evil.test/youtube.com",
            "https://youtube.com.evil.test/watch",
            "https://youtube.com@evil.test/watch",
            "ftp://youtube.com/watch",
            "https://youtube.com:8080/watch",
        )

        for url in valid:
            self.assertTrue(bot_app._is_youtube(url))
        for url in invalid:
            self.assertFalse(bot_app._is_youtube(url))


class MiniAppPayloadTests(unittest.TestCase):
    def test_accepts_valid_video_request(self):
        payload = '{"url":"https://youtu.be/video-id","quality":"720"}'

        self.assertEqual(
            bot_app._parse_mini_app_payload(payload),
            ("https://youtu.be/video-id", "720"),
        )

    def test_rejects_invalid_json_url_quality_and_oversized_data(self):
        invalid_payloads = (
            "not json",
            '{"url":"https://example.com/video","quality":"720"}',
            '{"url":"https://youtube.com/watch?v=x","quality":"unlimited"}',
            '{"url":123,"quality":"audio"}',
            " " * 2049,
        )

        for payload in invalid_payloads:
            with self.subTest(payload=payload[:40]):
                self.assertIsNone(bot_app._parse_mini_app_payload(payload))

    def test_mini_app_button_is_added_only_with_configured_url(self):
        with patch.object(bot_app, "MINI_APP_URL", ""):
            without_app = bot_app.main_menu()
        self.assertEqual(len(without_app.keyboard), 2)

        with patch.object(bot_app, "MINI_APP_URL", "https://mini.example/app"):
            with_app = bot_app.main_menu()
        self.assertEqual(with_app.keyboard[0][0].web_app.url, "https://mini.example/app")

    def test_mini_app_url_requires_https(self):
        self.assertTrue(bot_app._is_https_url("https://mini.example/app"))
        self.assertFalse(bot_app._is_https_url("http://mini.example/app"))
        self.assertFalse(bot_app._is_https_url("https:///missing-host"))


class MiniAppHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_valid_request_reaches_download_flow_and_reports_success(self):
        status = object()
        message = SimpleNamespace(
            web_app_data=SimpleNamespace(
                data='{"url":"https://youtu.be/video-id","quality":"720"}'
            ),
            from_user=SimpleNamespace(id=123),
            answer=AsyncMock(return_value=status),
        )
        state = SimpleNamespace(clear=AsyncMock())

        with (
            patch.object(bot_app, "_send_one", new_callable=AsyncMock, return_value=True) as send_one,
            patch.object(bot_app, "_edit", new_callable=AsyncMock) as edit,
        ):
            await bot_app.mini_app_request(message, state)

        state.clear.assert_awaited_once_with()
        send_one.assert_awaited_once_with(
            message, status, 123, "https://youtu.be/video-id", "720"
        )
        edit.assert_awaited_once_with(status, "✅ Tayyor! Fayl shu chatga yuborildi.")

    async def test_invalid_request_is_rejected_without_download(self):
        message = SimpleNamespace(
            web_app_data=SimpleNamespace(data='{"url":"https://example.com","quality":"720"}'),
            answer=AsyncMock(),
        )
        state = SimpleNamespace(clear=AsyncMock())

        with patch.object(bot_app, "_send_one", new_callable=AsyncMock) as send_one:
            await bot_app.mini_app_request(message, state)

        state.clear.assert_awaited_once_with()
        message.answer.assert_awaited_once_with(
            "❌ So‘rov noto‘g‘ri. Mini App’ni qayta ochib, qayta urinib ko‘ring."
        )
        send_one.assert_not_awaited()


class SizeLimitedFormatTests(unittest.TestCase):
    @staticmethod
    def _info(video_size: int):
        mib = 1024 * 1024
        return {
            "duration": 100,
            "formats": [
                {
                    "format_id": "v1080",
                    "vcodec": "avc1",
                    "acodec": "none",
                    "height": 1080,
                    "filesize": 60 * mib,
                },
                {
                    "format_id": "v720",
                    "vcodec": "avc1",
                    "acodec": "none",
                    "height": 720,
                    "filesize": video_size,
                },
                {
                    "format_id": "a",
                    "vcodec": "none",
                    "acodec": "mp4a",
                    "ext": "m4a",
                    "abr": 128,
                    "filesize": 2 * mib,
                },
            ],
        }

    def test_selects_best_available_format_under_limit(self):
        with patch.object(bot_app, "YoutubeDL") as youtube_dl:
            youtube_dl.return_value.__enter__.return_value.extract_info.return_value = (
                self._info(20 * 1024 * 1024)
            )
            selected = bot_app._pick_format_under_limit("https://youtu.be/test")

        self.assertEqual(selected, "v720+a")

    def test_raises_when_no_format_fits_limit(self):
        with patch.object(bot_app, "YoutubeDL") as youtube_dl:
            youtube_dl.return_value.__enter__.return_value.extract_info.return_value = (
                self._info(60 * 1024 * 1024)
            )
            with self.assertRaises(RuntimeError):
                bot_app._pick_format_under_limit("https://youtu.be/test")


class DownloadReservationTests(unittest.TestCase):
    def test_reservation_uses_limit_guarded_upsert(self):
        class FakePool:
            result = None
            query = ""

            async def fetchrow(self, query, *_args):
                self.query = query
                return self.result

        previous_pool = db.pool
        fake_pool = FakePool()
        db.pool = fake_pool
        try:
            self.assertFalse(asyncio.run(db.reserve_download_slot(123, 10)))
            self.assertIn("ON CONFLICT (user_id, day) DO UPDATE", fake_pool.query)
            self.assertIn("WHERE daily_usage.count < $2", fake_pool.query)

            fake_pool.result = {"count": 1}
            self.assertTrue(asyncio.run(db.reserve_download_slot(123, 10)))
        finally:
            db.pool = previous_pool


if __name__ == "__main__":
    unittest.main()