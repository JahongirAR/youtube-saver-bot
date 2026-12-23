import asyncio
import hashlib
import hmac
import html
import json
import logging
import mimetypes
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from aiohttp import web
from aiohttp.helpers import content_disposition_header
import static_ffmpeg

static_ffmpeg.add_paths()

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from yt_dlp import YoutubeDL

if __package__:
    from . import db
else:
    import db


def _load_bot_token():
    try:
        from dotenv import dotenv_values, load_dotenv
    except ImportError:
        return os.getenv("BOT_TOKEN")

    env_path = Path(__file__).resolve().parents[1] / ".env"
    load_dotenv(dotenv_path=env_path)
    token = os.getenv("BOT_TOKEN") or dotenv_values(env_path).get("BOT_TOKEN")
    return token.strip() if isinstance(token, str) and token.strip() else None


# ---------- Sozlamalar ----------
BOT_TOKEN = _load_bot_token()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
MINI_APP_URL = os.getenv("MINI_APP_URL", "").strip()
DEVICE_DOWNLOAD_HOST = os.getenv("DEVICE_DOWNLOAD_HOST", "127.0.0.1").strip()
DEVICE_DOWNLOAD_PORT = int(os.getenv("DEVICE_DOWNLOAD_PORT", "8080"))
DEVICE_MAX_MB = int(os.getenv("DEVICE_MAX_MB", "2000"))

# Lokal server ishlatilsa True, aks holda standart Telegram API ishlaydi
USE_LOCAL_API = os.getenv("USE_LOCAL_API", "False").lower() in ("true", "1")
LOCAL_API_URL = os.getenv("LOCAL_API_URL", "http://localhost:8081")

DAILY_LIMIT = 10
ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("ADMIN_IDS", "").split(",")
    if value.strip().isdigit()
}

# Standart Telegram API uchun cheklov 50 MB, lokal serverda esa 2000 MB gacha mumkin
MAX_MB = 2000 if USE_LOCAL_API else 50
PLAYLIST_LIMIT = 15
FFMPEG_LOCATION = None
QUALITY_LADDER = [1080, 720, 480, 360]
PROGRESS_INTERVAL = 2.5
MAX_PARALLEL_DOWNLOADS = 2

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOWNLOAD_DIR = PROJECT_ROOT / "downloads"
DATABASE_PATH = PROJECT_ROOT / "data" / "youtube_saver.sqlite3"
_LEGACY_DATABASE_URL = "postgresql://postgres@localhost:5432/ytbot"


def _database_target(database_url: str | None = None) -> str | Path:
    value = (database_url or "").strip()
    if not value or value == _LEGACY_DATABASE_URL:
        return DATABASE_PATH
    if value.startswith(("postgresql://", "postgres://")):
        return value
    raise ValueError("DATABASE_URL postgresql:// manzili bo'lishi yoki bo'sh qolishi kerak")


DATABASE_TARGET = _database_target(DATABASE_URL)
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

DOWNLOAD_SEM = asyncio.Semaphore(MAX_PARALLEL_DOWNLOADS)

router = Router()


class Flow(StatesGroup):
    video = State()
    playlist = State()
    range = State()
    quality = State()


# ---------- Middleware ----------
class UserMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        u = data.get("event_from_user")
        if u and not u.is_bot:
            try:
                await db.upsert_user(u.id, u.username, u.full_name)
            except Exception:
                logging.exception("upsert_user xato")
        return await handler(event, data)


router.message.outer_middleware(UserMiddleware())
router.callback_query.outer_middleware(UserMiddleware())


# ---------- Klaviaturalar ----------
def main_menu() -> ReplyKeyboardMarkup:
    keyboard = [
        [KeyboardButton(text="🎬 Video yuklash")],
        [KeyboardButton(text="📃 Playlist yuklash")],
    ]
    if MINI_APP_URL:
        keyboard.insert(
            0,
            [KeyboardButton(text="🌐 Mini App", web_app=WebAppInfo(url=MINI_APP_URL))],
        )
    return ReplyKeyboardMarkup(keyboard=keyboard, resize_keyboard=True)


def quality_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="360p", callback_data="q:360"),
                InlineKeyboardButton(text="480p", callback_data="q:480"),
            ],
            [
                InlineKeyboardButton(text="720p", callback_data="q:720"),
                InlineKeyboardButton(text="1080p", callback_data="q:1080"),
            ],
            [InlineKeyboardButton(text="🏆 Maksimal sifat", callback_data="q:max")],
            [InlineKeyboardButton(text="📦 50 MB gacha (eng yaxshi)", callback_data="q:50mb")],
            [InlineKeyboardButton(text="🎵 Audio (MP3)", callback_data="q:audio")],
            [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="q:cancel")],
        ]
    )


def range_kb(total: int) -> InlineKeyboardMarkup:
    rows, row = [], []
    for s in list(range(1, total + 1, PLAYLIST_LIMIT))[:8]:
        e = min(s + PLAYLIST_LIMIT - 1, total)
        row.append(InlineKeyboardButton(text=f"{s}-{e}", callback_data=f"r:{s}-{e}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(text="❌ Bekor qilish", callback_data="r:cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ---------- Yordamchilar ----------
def _bar(pct: float, width: int = 10) -> str:
    filled = int(width * pct / 100)
    return "▓" * filled + "░" * (width - filled)


async def _edit(msg: Message, text: str) -> None:
    try:
        await msg.edit_text(text)
    except Exception:
        pass


def _parse_range(text: str, total: int):
    m = re.fullmatch(r"\s*(\d+)\s*(?:[-–—:\s]\s*(\d+))?\s*", text or "")
    if not m:
        return None, None, "❌ Format noto'g'ri. Masalan: 1-15 yoki 16-30"
    s = int(m.group(1))
    e = int(m.group(2)) if m.group(2) else s
    if s < 1 or s > total:
        return None, None, f"❌ Boshlanish 1 dan {total} gacha bo'lishi kerak."
    if e < s:
        return None, None, "❌ Oxirgi raqam boshlanishdan kichik bo'lmasligi kerak."
    e = min(e, total)
    if e - s + 1 > PLAYLIST_LIMIT:
        return None, None, f"❌ Bir martada ko'pi bilan {PLAYLIST_LIMIT} ta video. Masalan: {s}-{s + PLAYLIST_LIMIT - 1}"
    return s, e, None


def _make_caption(title: str, head: str, quality: str, height: int | None, downgraded: bool) -> str:
    suffix = ""
    if quality != "audio" and height:
        suffix = f"\n📺 {height}p"
        if downgraded:
            suffix += f" (hajm {MAX_MB} MB dan oshgani uchun pasaytirildi)"
        elif quality.isdigit() and height < int(quality):
            suffix += " (maksimal mavjud sifat)"

    escaped_head = html.escape(head)
    title = str(title)
    title_limit = max(0, 1024 - len(escaped_head) - len(suffix))
    escaped_title = []
    used = 0
    for character in title:
        escaped_character = html.escape(character)
        if used + len(escaped_character) > title_limit:
            break
        escaped_title.append(escaped_character)
        used += len(escaped_character)
    if len(escaped_title) < len(title) and title_limit >= 3:
        while escaped_title and used + 3 > title_limit:
            used -= len(escaped_title.pop())
        escaped_title.append("...")
    return f"{escaped_head}{''.join(escaped_title)}{suffix}"


def _make_hooks(loop: asyncio.AbstractEventLoop, cb, head: str, audio: bool):
    st = {"last": 0.0, "file": None, "stage": 0}
    stages = 1 if audio else 2

    def send(text: str):
        if cb is not None:
            asyncio.run_coroutine_threadsafe(cb(text), loop)

    def progress_hook(d):
        if d["status"] != "downloading":
            return
        fn = d.get("filename")
        if fn != st["file"]:
            st["file"] = fn
            st["stage"] += 1
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        if not total:
            return
        pct = min(d["downloaded_bytes"] / total * 100, 100)
        now = time.monotonic()
        if now - st["last"] < PROGRESS_INTERVAL and pct < 99.9:
            return
        st["last"] = now
        speed = d.get("speed")
        sp = f" • {speed / 1024 / 1024:.1f} MB/s" if speed else ""
        stage = f" [{min(st['stage'], stages)}/{stages}]" if stages > 1 else ""
        send(f"{head}⏬ Yuklanmoqda{stage}\n{_bar(pct)} {pct:.0f}%{sp}")

    def pp_hook(d):
        if d["status"] == "started":
            send(f"{head}⚙️ Qayta ishlanmoqda (birlashtirish / konvertatsiya)...")

    return progress_hook, pp_hook


# ---------- yt-dlp ----------
def _info(url: str, playlist: bool) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": not playlist,
        "extract_flat": "in_playlist" if playlist else False,
        "ffmpeg_location": FFMPEG_LOCATION,
    }
    with YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)


def _pick_format_under_limit(url: str, limit_mb: int = 50) -> str:
    limit = (limit_mb - 1) * 1024 * 1024
    with YoutubeDL(
        {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "skip_download": True,
            "ffmpeg_location": FFMPEG_LOCATION,
        }
    ) as ydl:
        info = ydl.extract_info(url, download=False)

    duration = info.get("duration") or 0

    def size(fmt: dict) -> float:
        value = fmt.get("filesize") or fmt.get("filesize_approx")
        if not value and fmt.get("tbr") and duration:
            value = fmt["tbr"] * 1000 / 8 * duration
        return value or 0

    formats = info.get("formats") or []
    audios = [
        fmt
        for fmt in formats
        if fmt.get("vcodec") == "none" and fmt.get("acodec") not in (None, "none")
    ]
    videos = [
        fmt
        for fmt in formats
        if fmt.get("vcodec") not in (None, "none") and fmt.get("height")
    ]
    audio_options = sorted(
        audios,
        key=lambda audio: (audio.get("ext") == "m4a", audio.get("abr") or 0),
        reverse=True,
    )
    videos.sort(
        key=lambda video: (
            video.get("height") or 0,
            str(video.get("vcodec", "")).startswith("avc1"),
            video.get("tbr") or 0,
        ),
        reverse=True,
    )

    for video in videos:
        video_size = size(video)
        if not video_size:
            continue
        if video.get("acodec") not in (None, "none") and video_size <= limit:
            return video["format_id"]
        if video.get("acodec") == "none":
            for audio in audio_options:
                audio_size = size(audio)
                if audio_size and video_size + audio_size <= limit:
                    return f"{video['format_id']}+{audio['format_id']}"

    raise RuntimeError(f"{limit_mb} MB limit ichida video formati topilmadi")


def _download(url: str, quality: str, out_dir: Path, hooks):
    progress_hook, pp_hook = hooks
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "outtmpl": str(out_dir / "%(title).80s [%(id)s].%(ext)s"),
        "ffmpeg_location": FFMPEG_LOCATION,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [pp_hook],
    }
    if quality == "audio":
        opts.update(
            {
                "format": "bestaudio/best",
                "postprocessors": [
                    {
                        "key": "FFmpegExtractAudio",
                        "preferredcodec": "mp3",
                        "preferredquality": "192",
                    }
                ],
            }
        )
    elif quality == "50mb":
        opts.update(
            {
                "format": _pick_format_under_limit(url),
                "merge_output_format": "mp4",
            }
        )
    elif quality == "max":
        opts.update(
            {
                "format": "bestvideo+bestaudio/best",
                "merge_output_format": "mp4",
            }
        )
    else:
        h = int(quality)
        opts.update(
            {
                "format": (
                    f"bestvideo[height<={h}][vcodec^=avc1]+bestaudio[ext=m4a]"
                    f"/bestvideo[height<={h}]+bestaudio"
                    f"/best[height<={h}]"
                ),
                "merge_output_format": "mp4",
            }
        )
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)

    files = [p for p in out_dir.iterdir() if p.is_file()]
    if not files:
        raise RuntimeError("Fayl topilmadi")
    path = max(files, key=lambda p: p.stat().st_mtime)
    return path, (info or {}).get("height"), (info or {}).get("title") or path.stem


async def _send_one(
    msg: Message,
    status: Message,
    user_id: int,
    url: str,
    quality: str,
    head: str = "",
) -> bool | None:
    loop = asyncio.get_running_loop()

    is_admin = user_id in ADMIN_IDS
    try:
        reserved = await db.reserve_download_slot(
            user_id, None if is_admin else DAILY_LIMIT
        )
    except Exception:
        logging.exception("Kunlik limitni band qilishda xato")
        await msg.answer("❌ Kunlik limit tekshirilayotganda xatolik yuz berdi.")
        return False
    if not reserved:
        await msg.answer(
            f"⛔ Kunlik limit ({DAILY_LIMIT} ta fayl) tugadi. Ertaga qayta urinib ko'ring."
        )
        return None

    slot_reserved = not is_admin
    delivered = False
    out_dir = DOWNLOAD_DIR / uuid.uuid4().hex
    response = None

    async def cb(text: str):
        await _edit(status, text)

    try:
        out_dir.mkdir(parents=True)
        if quality == "audio":
            ladder = ["audio"]
        elif quality == "50mb":
            ladder = ["50mb"]
        elif quality == "max":
            ladder = ["max"] + [str(q) for q in QUALITY_LADDER]
        else:
            ladder = [str(q) for q in QUALITY_LADDER if q <= int(quality)] or [quality]

        downgraded = False
        attempt = 0
        while ladder:
            q = ladder.pop(0)
            attempt += 1
            attempt_dir = out_dir / f"attempt-{attempt}"
            attempt_dir.mkdir()
            hooks = _make_hooks(loop, cb, head, audio=(q == "audio"))
            async with DOWNLOAD_SEM:
                path, height, title = await asyncio.to_thread(
                    _download, url, q, attempt_dir, hooks
                )
            size_mb = path.stat().st_size / 1024 / 1024

            if size_mb > MAX_MB:
                if q == "50mb":
                    ladder = []
                elif q == "max":
                    ladder = [x for x in ladder if x.isdigit() and (not height or int(x) < height)]
                elif q != "audio" and height:
                    ladder = [x for x in ladder if int(x) < height]
                if not ladder:
                    await msg.answer(
                        f"⚠️ {head}Eng past sifatda ham fayl {size_mb:.0f} MB — "
                        f"limit ({MAX_MB} MB) dan katta. Audio (MP3) tanlab ko'ring."
                    )
                    return False
                downgraded = True
                await _edit(
                    status,
                    f"{head}⚠️ Fayl {size_mb:.0f} MB (> {MAX_MB} MB). "
                    f"Pastroq sifat ({ladder[0]}p) bilan qayta yuklanmoqda...",
                )
                continue

            caption = _make_caption(title, head, quality, height, downgraded)

            await _edit(status, f"{head}📤 Telegram'ga yuborilmoqda...")
            file = FSInputFile(path)
            if q == "audio":
                await msg.answer_audio(file, caption=caption)
            else:
                await msg.answer_video(file, caption=caption, supports_streaming=True)
            delivered = True

            try:
                await db.add_download(user_id, url, quality, q, size_mb)
            except Exception:
                logging.exception("Yuklash tarixiga yozishda xato")
            return True
        return False
    except Exception as e:
        logging.exception("Yuklashda xato")
        await msg.answer(f"❌ {head}Yuklab bo'lmadi: {html.escape(str(e)[:200])}")
        return False
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)
        if slot_reserved and not delivered:
            try:
                await db.release_download_slot(user_id)
            except Exception:
                logging.exception("Kunlik limit bandini qaytarishda xato")


def _is_youtube(text: str | None) -> bool:
    try:
        parsed = urlsplit((text or "").strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        return (
            parsed.scheme.lower() in {"http", "https"}
            and host in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 80, 443)
        )
    except ValueError:
        return False


def _is_https_url(value: str) -> bool:
    try:
        parsed = urlsplit(value.strip())
        return (
            parsed.scheme.lower() == "https"
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def _parse_mini_app_payload(raw: str) -> tuple[str, str] | None:
    if not isinstance(raw, str) or len(raw) > 2048:
        return None
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None

    url = payload.get("url")
    quality = payload.get("quality")
    allowed_qualities = {"360", "480", "720", "1080", "max", "50mb", "audio"}
    if not isinstance(url, str) or not isinstance(quality, str):
        return None
    url = url.strip()
    if not _is_youtube(url) or quality not in allowed_qualities:
        return None
    return url, quality


def _telegram_web_app_user_id(init_data: str, bot_token: str) -> int | None:
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
        values = dict(pairs)
        supplied_hash = values.pop("hash")
        auth_date = int(values["auth_date"])
        user = json.loads(values["user"])
        user_id = user["id"]
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None

    if (
        len(values) != len(pairs) - 1
        or not isinstance(user_id, int)
        or isinstance(user_id, bool)
        or user_id < 1
    ):
        return None
    if auth_date > int(time.time()) + 60 or int(time.time()) - auth_date > 86400:
        return None

    data_check_string = "\n".join(
        f"{key}={value}" for key, value in sorted(values.items())
    )
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected_hash = hmac.new(
        secret_key, data_check_string.encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(supplied_hash, expected_hash):
        return None
    return user_id


async def device_download(request: web.Request) -> web.StreamResponse:
    origin = request.headers.get("Origin")
    if origin and MINI_APP_URL:
        app_url = urlsplit(MINI_APP_URL)
        if origin != f"{app_url.scheme}://{app_url.netloc}":
            raise web.HTTPForbidden(text="Mini App manzili tasdiqlanmadi.")

    try:
        form = await request.post()
    except web.HTTPRequestEntityTooLarge:
        raise
    payload = json.dumps({"url": form.get("url"), "quality": form.get("quality")})
    parsed = _parse_mini_app_payload(payload)
    user_id = _telegram_web_app_user_id(form.get("init_data", ""), BOT_TOKEN or "")
    if not parsed or not user_id:
        raise web.HTTPBadRequest(text="So‘rov yoki Telegram sessiyasi yaroqsiz.")

    url, quality = parsed
    is_admin = user_id in ADMIN_IDS
    try:
        reserved = await db.reserve_download_slot(
            user_id, None if is_admin else DAILY_LIMIT
        )
    except Exception:
        logging.exception("Qurilmaga yuklash limitini tekshirishda xato")
        raise web.HTTPInternalServerError(text="Yuklash limiti tekshirilmadi.")
    if not reserved:
        raise web.HTTPTooManyRequests(
            text=f"Kunlik limit ({DAILY_LIMIT} ta fayl) tugadi."
        )

    slot_reserved = not is_admin
    delivered = False
    out_dir = DOWNLOAD_DIR / uuid.uuid4().hex
    try:
        out_dir.mkdir(parents=True)
        if quality == "audio":
            ladder = ["audio"]
        elif quality == "50mb":
            ladder = ["50mb"]
        elif quality == "max":
            ladder = ["max"] + [str(q) for q in QUALITY_LADDER]
        else:
            ladder = [str(q) for q in QUALITY_LADDER if q <= int(quality)] or [quality]

        attempt = 0
        while ladder:
            current_quality = ladder.pop(0)
            attempt += 1
            attempt_dir = out_dir / f"attempt-{attempt}"
            attempt_dir.mkdir()
            hooks = _make_hooks(
                asyncio.get_running_loop(), None, "", audio=quality == "audio"
            )
            async with DOWNLOAD_SEM:
                path, height, _title = await asyncio.to_thread(
                    _download, url, current_quality, attempt_dir, hooks
                )
            size_mb = path.stat().st_size / 1024 / 1024

            if size_mb > DEVICE_MAX_MB:
                if current_quality == "50mb":
                    ladder = []
                elif current_quality == "max":
                    ladder = [
                        item for item in ladder
                        if item.isdigit() and (not height or int(item) < height)
                    ]
                elif current_quality != "audio" and height:
                    ladder = [item for item in ladder if int(item) < height]
                if not ladder:
                    raise web.HTTPUnprocessableEntity(
                        text=f"Fayl {DEVICE_MAX_MB} MB limitidan katta.",
                    )
                continue

            content_type = (
                "audio/mpeg"
                if current_quality == "audio"
                else mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            )
            response = web.StreamResponse(
                headers={
                    "Content-Type": content_type,
                    "Content-Disposition": content_disposition_header(
                        "attachment", filename=path.name
                    ),
                    "Content-Length": str(path.stat().st_size),
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                }
            )
            await response.prepare(request)
            with path.open("rb") as media_file:
                while chunk := media_file.read(64 * 1024):
                    await response.write(chunk)
            await response.write_eof()
            delivered = True
            try:
                await db.add_download(
                    user_id, url, quality, current_quality, size_mb
                )
            except Exception:
                logging.exception("Qurilmaga yuklash tarixiga yozishda xato")
            return response

        raise web.HTTPBadRequest(text="Tanlangan formatda fayl tayyorlanmadi.")
    except web.HTTPException:
        raise
    except Exception as error:
        logging.exception("Qurilmaga fayl yuklashda xato")
        if response is not None and response.prepared:
            raise
        raise web.HTTPInternalServerError(
            text=f"Fayl yuklanmadi: {str(error)[:200]}"
        ) from error
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)
        if slot_reserved and not delivered:
            try:
                await db.release_download_slot(user_id)
            except Exception:
                logging.exception("Qurilmaga yuklash limitini qaytarishda xato")


def create_device_download_app() -> web.Application:
    app = web.Application(client_max_size=8192)
    app.router.add_post("/download", device_download)
    return app


async def _go_back_to_section(state: FSMContext, section: str):
    await state.set_state(Flow.video if section == "video" else Flow.playlist)
    await state.update_data(url=None, urls=None, all_urls=None)


async def _remaining(user_id: int) -> int:
    if user_id in ADMIN_IDS:
        return 10**9
    return max(DAILY_LIMIT - await db.used_today(user_id), 0)


async def _select_range(state: FSMContext, s: int, e: int) -> str:
    data = await state.get_data()
    all_urls = data["all_urls"]
    await state.update_data(urls=all_urls[s - 1:e], offset=s)
    await state.set_state(Flow.quality)
    return (
        f"📃 {html.escape(str(data.get('title', 'Playlist')))}\n"
        f"Tanlangan oraliq: {s}-{e} ({e - s + 1} ta video)\n\nFormatni tanlang:"
    )


# ---------- Buyruqlar ----------
@router.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(
        "Salom! Men YouTube'dan video va audio yuklab beraman.\n"
        f"Kunlik limit: {DAILY_LIMIT} ta fayl. Holatni /me orqali ko'ring.\n"
        "Bo'limni tanlang 👇",
        reply_markup=main_menu(),
    )


@router.message(Command("me"))
async def me(m: Message):
    if m.from_user.id in ADMIN_IDS:
        return await m.answer("👑 Siz adminsiz — limit yo'q.")
    used = await db.used_today(m.from_user.id)
    await m.answer(
        f"📊 Bugun: {used}/{DAILY_LIMIT} ta fayl\n"
        f"Qoldi: {max(DAILY_LIMIT - used, 0)} ta (limit har kuni 00:00 da yangilanadi)"
    )


@router.message(Command("stats"))
async def stats(m: Message):
    if m.from_user.id not in ADMIN_IDS:
        return
    s = await db.stats()
    await m.answer(
        f"👥 Foydalanuvchilar: {s['users']}\n"
        f"🟢 So'nggi 24 soatda faol: {s['active_24h']}\n"
        f"⬇️ Bugun yuklangan: {s['downloads_today']}\n"
        f"📦 Jami yuklangan: {s['downloads_total']}"
    )


# ---------- Menyu ----------
@router.message(F.text == "🎬 Video yuklash")
async def video_section(m: Message, state: FSMContext):
    await state.set_state(Flow.video)
    await state.update_data(section="video")
    await m.answer("🎬 Video bo'limi.\nYouTube video havolasini yuboring:")


@router.message(F.text == "📃 Playlist yuklash")
async def playlist_section(m: Message, state: FSMContext):
    await state.set_state(Flow.playlist)
    await state.update_data(section="playlist")
    await m.answer(
        f"📃 Playlist bo'limi.\nYouTube playlist havolasini yuboring.\n"
        f"Bir martada {PLAYLIST_LIMIT} tagacha video yuklab beriladi."
    )


# ---------- Havolalarni qabul qilish ----------
@router.message(F.text.func(_is_youtube))
async def got_url(m: Message, state: FSMContext):
    if await _remaining(m.from_user.id) <= 0:
        return await m.answer(
            f"⛔ Kunlik limit ({DAILY_LIMIT} ta fayl) tugadi. Ertaga qayta urinib ko'ring."
        )

    url = m.text.strip()
    section = (await state.get_data()).get("section", "video")

    wait = await m.answer("🔎 Ma'lumot olinmoqda...")
    try:
        info = await asyncio.to_thread(_info, url, section == "playlist")
    except Exception:
        logging.exception("info xato")
        return await wait.edit_text("❌ Topib bo'lmadi. Havolani tekshirib, qayta yuboring.")

    if section == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        urls = [f"https://www.youtube.com/watch?v={e['id']}" for e in entries if e.get("id")]
        if not urls:
            return await wait.edit_text("❌ Playlist bo'sh yoki yopiq.")
        total = len(urls)
        title = info.get("title", "Playlist")
        await state.update_data(all_urls=urls, title=title, section=section)

        if total <= PLAYLIST_LIMIT:
            text = await _select_range(state, 1, total)
            return await wait.edit_text(text, reply_markup=quality_kb())

        await state.set_state(Flow.range)
        return await wait.edit_text(
            f"📃 {html.escape(str(title))}\nJami videolar: {total}\n\n"
            f"Qaysi oraliqni yuklaymiz? Tugmani bosing yoki raqam yozing:\n",
            reply_markup=range_kb(total),
        )

    dur = int(info.get("duration") or 0)
    await state.update_data(url=url, section=section)
    await state.set_state(Flow.quality)
    await wait.edit_text(
        f"🎬 {html.escape(str(info.get('title', 'Video')))}\n⏱ {dur // 60}:{dur % 60:02d}\n\n"
        f"Formatni tanlang:",
        reply_markup=quality_kb(),
    )


# ---------- Playlist oralig'i ----------
@router.callback_query(Flow.range, F.data.startswith("r:"))
async def range_button(c: CallbackQuery, state: FSMContext):
    await c.answer()
    val = c.data.split(":", 1)[1]
    if val == "cancel":
        await state.set_state(Flow.playlist)
        return await c.message.edit_text("Bekor qilindi. Yangi playlist havolasini yuborishingiz mumkin.")

    total = len((await state.get_data()).get("all_urls") or [])
    s, e, err = _parse_range(val, total)
    if err:
        return await c.message.answer(err)
    text = await _select_range(state, s, e)
    await c.message.edit_text(text, reply_markup=quality_kb())


@router.message(Flow.range, F.text)
async def range_text(m: Message, state: FSMContext):
    total = len((await state.get_data()).get("all_urls") or [])
    s, e, err = _parse_range(m.text, total)
    if err:
        return await m.answer(err)
    text = await _select_range(state, s, e)
    await m.answer(text, reply_markup=quality_kb())


# ---------- Sifat tanlash ----------
@router.callback_query(Flow.quality, F.data.startswith("q:"))
async def chosen_quality(c: CallbackQuery, state: FSMContext):
    quality = c.data.split(":")[1]
    data = await state.get_data()
    section = data.get("section", "video")
    user_id = c.from_user.id
    await c.answer()

    await _go_back_to_section(state, section)

    if quality == "cancel":
        return await c.message.edit_text("Bekor qilindi. Yangi havola yuborishingiz mumkin.")

    remaining = await _remaining(user_id)
    if remaining <= 0:
        return await c.message.edit_text(
            f"⛔ Kunlik limit ({DAILY_LIMIT} ta fayl) tugadi. Ertaga qayta urinib ko'ring."
        )

    status = c.message
    await _edit(status, "⏬ Yuklash boshlanmoqda...")

    if section == "video":
        ok = await _send_one(c.message, status, user_id, data["url"], quality)
        if ok:
            await status.answer("✅ Tayyor! Yana havola yuborishingiz mumkin.")
        elif ok is None:
            await _edit(status, "Yuklash limit sababli boshlanmadi.")
        else:
            await _edit(status, "Yuklash yakunlanmadi.")
    else:
        urls = data["urls"]
        offset = data.get("offset", 1)
        total_all = len(data.get("all_urls") or urls)
        note = ""
        if len(urls) > remaining:
            note = f"\n⚠️ Limit tufayli faqat {remaining} ta video yuklanadi."
            urls = urls[:remaining]
        done = 0
        processed = 0
        for i, u in enumerate(urls, 1):
            head = f"[{offset + i - 1}/{total_all}] "
            sent = await _send_one(c.message, status, user_id, u, quality, head=head)
            if sent is None:
                note += "\n⚠️ Parallel yuklash sababli kunlik limit tugadi."
                break
            processed += 1
            if sent:
                done += 1
        last = offset + processed - 1
        await _edit(status, f"Playlist yuklash tugadi.{note}")
        next_hint = ""
        if last < total_all:
            n_s = last + 1
            n_e = min(n_s + PLAYLIST_LIMIT - 1, total_all)
            next_hint = f"\n➡️ Keyingi oraliq: {n_s}-{n_e} (playlist havolasini qayta yuboring)."
        completed_range = f"{offset}-{last}" if processed else "hech biri"
        await c.message.answer(
            f"✅ Tugadi: {done}/{processed} ta fayl yuborildi ({completed_range}).{note}{next_hint}\n"
            f"Yana playlist havolasini yuborishingiz mumkin."
        )


@router.message(F.web_app_data)
async def mini_app_request(m: Message, state: FSMContext):
    await state.clear()
    request = _parse_mini_app_payload(m.web_app_data.data)
    if not request:
        return await m.answer("❌ So‘rov noto‘g‘ri. Mini App’ni qayta ochib, qayta urinib ko‘ring.")

    url, quality = request
    status = await m.answer("⏬ Mini App so‘rovi qabul qilindi. Yuklash boshlanmoqda...")
    result = await _send_one(m, status, m.from_user.id, url, quality)
    if result:
        await _edit(status, "✅ Tayyor! Fayl shu chatga yuborildi.")
    elif result is None:
        await _edit(status, "Yuklash kunlik limit sababli boshlanmadi.")
    else:
        await _edit(status, "Yuklash yakunlanmadi.")


@router.callback_query(F.data.startswith(("q:", "r:")))
async def stale_button(c: CallbackQuery):
    await c.answer("Bu tugma eskirgan. Havolani qayta yuboring.", show_alert=True)


@router.message(StateFilter(Flow.video, Flow.playlist, Flow.range, Flow.quality))
async def not_a_link(m: Message):
    await m.answer("Iltimos, YouTube havolasini yuboring yoki menyudan bo'limni tanlang.")


@router.message()
async def fallback(m: Message):
    await m.answer("Bo'limni tanlang 👇", reply_markup=main_menu())


# ---------- Asosiy ishga tushirish funksiyasi ----------
async def main():
    logging.basicConfig(level=logging.INFO)
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN topilmadi. Loyiha ildizida .env faylini .env.example nusxasidan yarating "
            "va BOT_TOKEN qiymatini kiriting."
        )
    if MINI_APP_URL and not _is_https_url(MINI_APP_URL):
        raise RuntimeError("MINI_APP_URL ommaviy HTTPS manzili bo'lishi kerak")
    await db.init(DATABASE_TARGET)
    session = None
    bot = None
    download_runner = None
    try:
        if USE_LOCAL_API:
            session = AiohttpSession(
                api=TelegramAPIServer.from_base(LOCAL_API_URL, is_local=True),
                timeout=1800,
            )

        bot = Bot(
            token=BOT_TOKEN,
            session=session,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        dp = Dispatcher(storage=MemoryStorage())
        dp.include_router(router)
        download_runner = web.AppRunner(create_device_download_app())
        await download_runner.setup()
        download_site = web.TCPSite(
            download_runner, DEVICE_DOWNLOAD_HOST, DEVICE_DOWNLOAD_PORT
        )
        await download_site.start()
        logging.info(
            "Qurilmaga yuklash serveri %s:%s da ishga tushdi",
            DEVICE_DOWNLOAD_HOST,
            DEVICE_DOWNLOAD_PORT,
        )
        await dp.start_polling(bot)
    finally:
        if download_runner is not None:
            await download_runner.cleanup()
        await db.close()
        if bot is not None:
            await bot.session.close()
        elif session is not None:
            await session.close()


if __name__ == "__main__":
    asyncio.run(main())