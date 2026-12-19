import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


from bot import YouTubeSaverBot as bot_app
from bot import db


class StartupConfigurationTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_bot_token_explains_how_to_configure_env_file(self):
        with patch.object(bot_app, "BOT_TOKEN", None):
            with self.assertRaisesRegex(RuntimeError, r"\.env\.example"):
                await bot_app.main()

    def test_dotenv_token_is_used_when_process_variable_is_empty(self):
        with (
            patch.dict("os.environ", {"BOT_TOKEN": ""}),
            patch("dotenv.load_dotenv"),
            patch("dotenv.dotenv_values", return_value={"BOT_TOKEN": "file-token"}),
        ):
            self.assertEqual(bot_app._load_bot_token(), "file-token")

    def test_process_token_takes_precedence_over_dotenv(self):
        with (
            patch.dict("os.environ", {"BOT_TOKEN": "process-token"}),
            patch("dotenv.load_dotenv"),
            patch("dotenv.dotenv_values") as dotenv_values,
        ):
            self.assertEqual(bot_app._load_bot_token(), "process-token")

        dotenv_values.assert_not_called()

    def test_database_url_is_optional_and_old_template_uses_sqlite(self):
        sqlite_path = Path("test-data.sqlite3")
        with patch.object(bot_app, "DATABASE_PATH", sqlite_path):
            self.assertEqual(bot_app._database_target(), sqlite_path)
            self.assertEqual(
                bot_app._database_target("postgresql://postgres@localhost:5432/ytbot"),
                sqlite_path,
            )

    def test_configured_postgresql_database_is_preserved(self):
        dsn = "postgresql://bot:password@db.example:5432/youtube"
        self.assertEqual(bot_app._database_target(dsn), dsn)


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


class DatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "bot.sqlite3"
        await db.init(self.database_path)
        await db.upsert_user(123, "tester", "Test User")

    async def asyncTearDown(self):
        await db.close()
        self.temp_dir.cleanup()

    async def test_daily_limit_is_atomic_and_failed_download_releases_slot(self):
        results = await asyncio.gather(
            *(db.reserve_download_slot(123, 3) for _ in range(20))
        )

        self.assertEqual(sum(results), 3)
        self.assertEqual(await db.used_today(123), 3)

        await db.release_download_slot(123)
        self.assertEqual(await db.used_today(123), 2)
        self.assertTrue(await db.reserve_download_slot(123, 3))
        self.assertFalse(await db.reserve_download_slot(123, 3))

    async def test_download_history_and_stats_are_recorded(self):
        await db.reserve_download_slot(123, 10)
        await db.add_download(123, "https://youtu.be/example", "720", "720", 12.5)

        stats = await db.stats()
        self.assertEqual(stats["users"], 1)
        self.assertEqual(stats["downloads_total"], 1)
        self.assertEqual(stats["downloads_today"], 1)

    async def test_database_works_without_postgresql_configuration(self):
        self.assertTrue(self.database_path.is_file())
        self.assertEqual(await db.used_today(123), 0)


class CaptionTests(unittest.TestCase):
    def test_long_html_title_is_truncated_before_escaping(self):
        caption = bot_app._make_caption("<video>" * 500, "", "audio", None, False)

        self.assertLessEqual(len(caption), 1024)
        self.assertTrue(caption.endswith("..."))


class PostgresReservationTests(unittest.TestCase):
    def test_postgresql_reservation_stays_atomic(self):
        class FakePool:
            async def fetchrow(self, query, *_args):
                self.query = query
                return None

        previous_pool = db.pool
        fake_pool = FakePool()
        db.pool = fake_pool
        try:
            self.assertFalse(asyncio.run(db.reserve_download_slot(123, 10)))
            self.assertIn("ON CONFLICT (user_id, day) DO UPDATE", fake_pool.query)
            self.assertIn("WHERE daily_usage.count < $2", fake_pool.query)
        finally:
            db.pool = previous_pool


if __name__ == "__main__":
    unittest.main()