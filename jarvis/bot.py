"""Telegram front-end. Run with:  python -m jarvis.bot"""

from __future__ import annotations

import asyncio
import html
import io
import logging
import mimetypes
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Message, Update
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from . import media, tgformat, voice
from .agent import Agent
from .config import settings
from .inbox import human_size, reserve_path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("jarvis.bot")

TELEGRAM_MSG_LIMIT = 4096
REPLY_CHUNK = 3500  # split replies below the limit: table padding can add a few characters
CAPTION_LIMIT = 1024
STATUS_MIN_INTERVAL = 1.0  # seconds between edits of the status message
APPROVAL_TIMEOUT = 300  # seconds
TRANSFER_TIMEOUT = 600  # seconds for uploading/downloading big files
TYPING_REFRESH = 4.5  # Telegram shows "typing…" for ~5 s per chat action
ALBUM_SETTLE = 1.5  # seconds to wait for the rest of a photo/file album before replying

# Media types Jarvis saves to the inbox. Voice notes are handled separately (transcribed).
FILE_FILTER = (
    filters.Document.ALL | filters.PHOTO | filters.VIDEO | filters.AUDIO
    | filters.VIDEO_NOTE | filters.ANIMATION | filters.Sticker.ALL
)


class TelegramContext:
    """What tools can do back toward the user, over Telegram."""

    def __init__(self, update: Update, context: ContextTypes.DEFAULT_TYPE, pending: dict[str, asyncio.Future]):
        self.update = update
        self.context = context
        self.chat_id = update.effective_chat.id
        self.pending = pending
        self._status_msg: Message | None = None
        self._status_text: str | None = None
        self._status_at = 0.0
        self._status_lock = asyncio.Lock()
        self.waiting_for_user = False  # pauses the typing indicator during Approve/Deny

    async def approve(self, title: str, detail: str) -> bool:
        key = uuid.uuid4().hex[:12]
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self.pending[key] = fut
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Approve", callback_data=f"ok:{key}"),
            InlineKeyboardButton("❌ Deny", callback_data=f"no:{key}"),
        ]])
        self.waiting_for_user = True
        prompt = None
        try:
            prompt = await self.context.bot.send_message(
                self.chat_id,
                f"🔐 <b>Jarvis wants to run</b> <code>{html.escape(title)}</code>\n"
                f"<pre>{html.escape(detail[:900])}</pre>",
                parse_mode=ParseMode.HTML, reply_markup=keyboard,
            )
            return await asyncio.wait_for(fut, APPROVAL_TIMEOUT)
        except asyncio.TimeoutError:
            # Mark the prompt itself instead of adding another message.
            try:
                await prompt.edit_text(prompt.text_html + "\n\n⌛ <i>No answer in 5 minutes, skipped.</i>",
                                       parse_mode=ParseMode.HTML, reply_markup=None)
            except (TelegramError, AttributeError):
                await self.context.bot.send_message(self.chat_id, "No answer in 5 minutes, treating that as a no.")
            return False
        finally:
            self.waiting_for_user = False
            self.pending.pop(key, None)

    async def send_file(self, path: Path, caption: str | None = None, as_document: bool = False) -> None:
        """Send with the method that previews best (photo/video/GIF/audio), falling back to a document."""
        cap = tgformat.caption(caption, CAPTION_LIMIT)
        how = "document" if as_document else media.kind(path)
        # A local Bot API server reads the file straight from disk; otherwise upload the bytes,
        # read in a thread so a large file doesn't freeze the bot.
        payload = None

        async def raw():
            nonlocal payload
            if payload is None:
                payload = path if settings.telegram_api_url else await asyncio.to_thread(path.read_bytes)
            return payload

        bot = self.context.bot
        if how == "photo":
            data = await asyncio.to_thread(path.read_bytes)
            if not settings.telegram_api_url:
                payload = data
            if await self._send_photo_bytes(data, path.suffix, cap):
                return
        elif how in {"video", "animation", "audio"}:
            method, action, extra = {
                "video": (bot.send_video, ChatAction.UPLOAD_VIDEO, {"supports_streaming": True}),
                "animation": (bot.send_animation, ChatAction.UPLOAD_VIDEO, {}),
                "audio": (bot.send_audio, ChatAction.UPLOAD_VOICE, {}),
            }[how]
            if await self._try_send(method, action, await raw(), path.name, cap, **extra):
                return
        await self._action(ChatAction.UPLOAD_DOCUMENT)
        await bot.send_document(self.chat_id, await raw(), filename=path.name, caption=cap,
                                read_timeout=TRANSFER_TIMEOUT, write_timeout=TRANSFER_TIMEOUT)

    async def send_photo(self, data: bytes, caption: str | None = None) -> None:
        cap = tgformat.caption(caption, CAPTION_LIMIT)
        if not await self._send_photo_bytes(data, ".jpg", cap):
            # Too big or odd dimensions for a photo (e.g. a huge multi-monitor screenshot): send as a file.
            await self._action(ChatAction.UPLOAD_DOCUMENT)
            await self.context.bot.send_document(self.chat_id, data, filename="photo.jpg", caption=cap,
                                                 read_timeout=TRANSFER_TIMEOUT, write_timeout=TRANSFER_TIMEOUT)

    async def _send_photo_bytes(self, data: bytes, suffix: str, cap: str | None) -> bool:
        """Send as an inline photo (shrunk if huge). False means: send it as a document instead."""
        try:
            prepared = await asyncio.to_thread(media.prepare_photo, data, suffix)
        except Exception:
            log.exception("preparing photo failed")
            prepared = None
        if prepared is None:
            return False
        return await self._try_send(self.context.bot.send_photo, ChatAction.UPLOAD_PHOTO, prepared, "photo.jpg", cap)

    async def _try_send(self, method, action: str, payload, filename: str, cap: str | None, **extra) -> bool:
        await self._action(action)
        try:
            await method(self.chat_id, payload, filename=filename, caption=cap,
                         read_timeout=TRANSFER_TIMEOUT, write_timeout=TRANSFER_TIMEOUT, **extra)
            return True
        except BadRequest as e:
            log.info("%s rejected %s (%s); sending as a document", method.__name__, filename, e)
            return False

    async def _action(self, action: str) -> None:
        try:
            await self.context.bot.send_chat_action(self.chat_id, action)
        except TelegramError:
            pass

    async def progress(self, text: str) -> None:
        """Show progress in a single status message that is edited in place, then removed at the end."""
        text = f"⏳ {' '.join(text.split())}"[:TELEGRAM_MSG_LIMIT]
        async with self._status_lock:
            if text == self._status_text:
                return
            loop = asyncio.get_running_loop()
            wait = self._status_at + STATUS_MIN_INTERVAL - loop.time()
            if wait > 0:
                await asyncio.sleep(wait)  # stay well under Telegram's edit rate limit
            try:
                if self._status_msg is None:
                    self._status_msg = await self.context.bot.send_message(
                        self.chat_id, text, disable_notification=True)
                else:
                    await self._status_msg.edit_text(text)
                self._status_text = text
                self._status_at = loop.time()
            except TelegramError:
                pass  # progress is best-effort

    async def clear_status(self) -> None:
        """Remove the status message once the real answer is ready."""
        async with self._status_lock:
            if self._status_msg is not None:
                try:
                    await self._status_msg.delete()
                except TelegramError:
                    pass
                self._status_msg = None
                self._status_text = None

    def schedule_reminder(self, seconds: float, text: str) -> str:
        self.context.job_queue.run_once(_fire_reminder, when=seconds, chat_id=self.chat_id, data=text)
        minutes = seconds / 60
        return f"Reminder set for {minutes:.0f} minute(s) from now: {text}"


async def _fire_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    await context.bot.send_message(context.job.chat_id, f"⏰ Reminder: {context.job.data}")


class FileTooLarge(Exception):
    pass


@dataclass
class _Album:
    """Files from one Telegram media group, collected so the album gets a single reply."""
    update: Update
    context: ContextTypes.DEFAULT_TYPE
    paths: list[Path] = field(default_factory=list)
    caption: str | None = None
    downloading: int = 0
    last_seen: float = 0.0


def _ext(mime: str | None, default: str) -> str:
    return (mimetypes.guess_extension(mime) if mime else None) or default


def _attachment(msg: Message) -> tuple[object, str] | None:
    """(Telegram file object, filename to save as) for whatever file the message carries."""
    if msg.document:
        d = msg.document
        return d, d.file_name or f"document_{d.file_unique_id}{_ext(d.mime_type, '')}"
    if msg.photo:
        p = msg.photo[-1]  # largest size
        return p, f"photo_{p.file_unique_id}.jpg"
    if msg.video:
        v = msg.video
        return v, v.file_name or f"video_{v.file_unique_id}{_ext(v.mime_type, '.mp4')}"
    if msg.audio:
        a = msg.audio
        return a, a.file_name or f"audio_{a.file_unique_id}{_ext(a.mime_type, '.mp3')}"
    if msg.voice:
        return msg.voice, f"voice_{msg.voice.file_unique_id}.ogg"
    if msg.video_note:
        return msg.video_note, f"video_note_{msg.video_note.file_unique_id}.mp4"
    if msg.animation:
        a = msg.animation
        return a, a.file_name or f"animation_{a.file_unique_id}{_ext(a.mime_type, '.mp4')}"
    if msg.sticker:
        s = msg.sticker
        ext = ".tgs" if s.is_animated else ".webm" if s.is_video else ".webp"
        return s, f"sticker_{s.file_unique_id}{ext}"
    return None


def _describe(path: Path) -> str:
    mime = mimetypes.guess_type(path.name)[0] or "unknown type"
    return f"{path} ({mime}, {human_size(path.stat().st_size)})"


def _file_prompt(paths: list[Path], caption: str | None) -> str:
    if len(paths) == 1:
        header = f"[File saved to {_describe(paths[0])}]"
        default = ("The user sent this file. Acknowledge it briefly and ask what to do, "
                   "unless the filename makes it obvious.")
    else:
        header = "[Files saved:\n" + "\n".join(f"- {_describe(p)}" for p in paths) + "]"
        default = ("The user sent these files together. Acknowledge them briefly and ask what to do, "
                   "unless the filenames make it obvious.")
    return f"{header}\n{caption or default}"


class Bot:
    def __init__(self) -> None:
        self.agent = Agent()
        self.pending: dict[str, asyncio.Future] = {}
        self.locks: dict[int, asyncio.Lock] = {}
        self.albums: dict[str, _Album] = {}

    # -- access control ------------------------------------------------------------

    async def _allowed(self, update: Update) -> bool:
        user = update.effective_user
        if user and user.id in settings.allowed_user_ids:
            return True
        if update.message:
            await update.message.reply_text(
                f"Not authorized. Your Telegram user id is {user.id if user else '?'}. "
                "Add it to TELEGRAM_ALLOWED_USER_IDS in .env and restart Jarvis."
            )
        log.warning("rejected message from user id %s", user.id if user else None)
        return False

    # -- handlers ------------------------------------------------------------------

    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._allowed(update):
            return
        await update.message.reply_text(
            "Jarvis online. Send text, a voice note, or a file.\n"
            "/new starts a fresh conversation. /help lists what I can do."
        )

    async def cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._allowed(update):
            return
        names = "\n".join(f"• {t.name}: {t.description.split('.')[0]}." for t in self.agent.tools.values())
        await update.message.reply_text(f"Tools I can use:\n{names}")

    async def cmd_new(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._allowed(update):
            return
        self.agent.reset(update.effective_chat.id)
        await update.message.reply_text("Fresh conversation started.")

    async def on_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()
        if update.effective_user.id not in settings.allowed_user_ids:
            return
        verdict, _, key = query.data.partition(":")
        fut = self.pending.get(key)
        if fut and not fut.done():
            fut.set_result(verdict == "ok")
        # Record the verdict on the prompt itself rather than posting another message.
        mark = "✅ <b>Approved</b>" if verdict == "ok" else "❌ <b>Denied</b>"
        try:
            await query.edit_message_text(f"{query.message.text_html}\n\n{mark}",
                                          parse_mode=ParseMode.HTML, reply_markup=None)
        except (TelegramError, AttributeError):
            await query.edit_message_reply_markup(None)
            await query.message.reply_text("Approved." if verdict == "ok" else "Denied.")

    async def on_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._allowed(update):
            return
        await self._handle(update, context, update.message.text, spoken=False)

    async def on_voice(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._allowed(update):
            return
        if not voice.available():
            # No transcription configured: keep the recording in the inbox instead of dropping it.
            try:
                dest = await self._download(update.message)
            except (FileTooLarge, TelegramError) as e:
                await update.message.reply_text(f"Couldn't save that voice note: {e}")
                return
            await update.message.reply_text(
                f"Saved the voice note to {dest}. To have me understand voice notes, add DEEPGRAM_API_KEY to .env."
            )
            return
        tg_file = await update.message.voice.get_file(read_timeout=TRANSFER_TIMEOUT)
        audio = bytes(await tg_file.download_as_bytearray(read_timeout=TRANSFER_TIMEOUT))
        try:
            text = await voice.transcribe(audio)
        except Exception as e:
            log.exception("transcription failed")
            await update.message.reply_text(f"Transcription failed: {type(e).__name__}: {e}")
            return
        if not text:
            await update.message.reply_text("I couldn't make out any words in that.")
            return
        await update.message.reply_text(f"🎤 {text}")
        await self._handle(update, context, text, spoken=True)

    async def on_file(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await self._allowed(update):
            return
        msg = update.message
        group = msg.media_group_id
        album = None
        if group:
            album = self.albums.get(group)
            if album is None:
                album = self.albums[group] = _Album(update, context)
                context.application.create_task(self._flush_album(group), update=update)
            album.downloading += 1
            album.last_seen = asyncio.get_running_loop().time()
            album.caption = album.caption or msg.caption
        try:
            dest = await self._download(msg)
        except (FileTooLarge, TelegramError) as e:
            await msg.reply_text(f"Couldn't save that file: {e}")
            return
        finally:
            if album:
                album.downloading -= 1
        if album:
            album.paths.append(dest)  # the album's flush task replies once for all of them
            return
        await self._handle(update, context, _file_prompt([dest], msg.caption), spoken=False)

    async def _flush_album(self, group: str) -> None:
        """Wait until an album stops arriving and finishes downloading, then reply once."""
        album = self.albums[group]
        loop = asyncio.get_running_loop()
        try:
            while album.downloading or loop.time() - album.last_seen < ALBUM_SETTLE:
                await asyncio.sleep(0.25)
        finally:
            self.albums.pop(group, None)
        if album.paths:
            await self._handle(album.update, album.context, _file_prompt(album.paths, album.caption), spoken=False)

    async def _download(self, msg: Message) -> Path:
        """Save the message's file into the inbox without overwriting anything. Returns the path."""
        found = _attachment(msg)
        if found is None:
            raise FileTooLarge("unsupported message type")
        media, name = found
        size = getattr(media, "file_size", None) or 0
        if size > settings.download_limit:
            raise FileTooLarge(
                f"it's {human_size(size)}, and Telegram only lets bots download up to "
                f"{human_size(settings.download_limit)}. Share it another way (e.g. a cloud link), "
                "or run a local Bot API server and set TELEGRAM_API_URL."
            )
        try:
            tg_file = await media.get_file(read_timeout=TRANSFER_TIMEOUT)
        except BadRequest as e:
            if "too big" in str(e).lower():
                raise FileTooLarge(f"Telegram says it's too big for bots to download ({e.message})") from e
            raise
        dest = await asyncio.to_thread(reserve_path, settings.inbox_dir, name)
        try:
            await tg_file.download_to_drive(dest, read_timeout=TRANSFER_TIMEOUT)
        except BaseException:
            await asyncio.to_thread(dest.unlink, missing_ok=True)  # don't leave an empty placeholder
            raise
        log.info("saved %s (%s)", dest, human_size(size or dest.stat().st_size))
        return dest

    # -- core ----------------------------------------------------------------------

    async def _handle(self, update: Update, context: ContextTypes.DEFAULT_TYPE, text: str, spoken: bool) -> None:
        chat_id = update.effective_chat.id
        lock = self.locks.setdefault(chat_id, asyncio.Lock())

        # Jarvis is busy with this chat: hand the message to the running turn instead of queuing it.
        if lock.locked() and self.agent.enqueue(chat_id, text):
            await update.message.reply_text("Got it, folding that in.")
            return

        async with lock:
            ctx = TelegramContext(update, context, self.pending)
            typing = asyncio.create_task(_keep_typing(ctx))
            try:
                reply = await self.agent.run(chat_id, text, ctx)
                # Anything that slipped in after the last tool round gets its own pass.
                while (late := self.agent.take_pending(chat_id)):
                    await send_markdown(context.bot, chat_id, reply)
                    reply = await self.agent.run(chat_id, "\n".join(late), ctx)
            except Exception as e:
                log.exception("agent failed")
                reply = f"Something went wrong: {type(e).__name__}: {e}"
            finally:
                typing.cancel()
            await ctx.clear_status()

            # Start speech synthesis now so it overlaps with sending the text.
            tts = None
            if spoken and settings.voice_replies and voice.available():
                tts = asyncio.create_task(voice.speak(tgformat.md_to_plain(reply)))

            await send_markdown(context.bot, chat_id, reply)

            if tts:
                try:
                    await update.message.reply_voice(io.BytesIO(await tts))
                except Exception:
                    log.exception("tts failed")


async def _keep_typing(ctx: TelegramContext) -> None:
    """Show "typing…" for the whole turn (a single chat action expires after ~5 s)."""
    while True:
        if not ctx.waiting_for_user:
            await ctx._action(ChatAction.TYPING)
        await asyncio.sleep(TYPING_REFRESH)


async def send_markdown(bot, chat_id: int, text: str) -> None:
    """Send a Markdown reply as formatted Telegram messages, split at paragraph/code boundaries.
    Any chunk Telegram can't parse is resent as plain text, so a reply is never lost."""
    for chunk in tgformat.split_markdown(text or "(empty reply)", REPLY_CHUNK):
        markup = tgformat.md_to_html(chunk)
        if markup:
            try:
                await bot.send_message(chat_id, markup, parse_mode=ParseMode.HTML)
                continue
            except BadRequest as e:
                log.warning("formatted send failed (%s); sending plain text", e)
        await bot.send_message(chat_id, chunk[:TELEGRAM_MSG_LIMIT])


def main() -> None:
    if not settings.telegram_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set. Create a bot with @BotFather and put the token in .env.")
    if not settings.allowed_user_ids:
        log.warning("TELEGRAM_ALLOWED_USER_IDS is empty: every message will be rejected until you add your id.")

    bot = Bot()
    # concurrent_updates lets an Approve/Deny tap be processed while a turn is waiting on it.
    builder = (
        Application.builder()
        .token(settings.telegram_token)
        .concurrent_updates(True)
        .media_write_timeout(TRANSFER_TIMEOUT)
    )
    if settings.telegram_api_url:
        # Local Bot API server: files up to 2000 MB. It must run on this Mac (it hands over local paths).
        builder = (
            builder.base_url(f"{settings.telegram_api_url}/bot")
            .base_file_url(f"{settings.telegram_api_url}/file/bot")
            .local_mode(True)
        )
        log.info("Using local Bot API server at %s", settings.telegram_api_url)
    if settings.calls_server_here:
        # The phone-call server (Twilio webhooks + media stream) runs on the bot's event loop.
        from .calls.server import server as call_server

        async def _start_calls(_app) -> None:
            await call_server.start(settings.calls_port)

        async def _stop_calls(_app) -> None:
            await call_server.stop()

        builder = builder.post_init(_start_calls).post_shutdown(_stop_calls)
    app = builder.build()
    app.add_handler(CommandHandler("start", bot.cmd_start))
    app.add_handler(CommandHandler("help", bot.cmd_help))
    app.add_handler(CommandHandler("new", bot.cmd_new))
    app.add_handler(CallbackQueryHandler(bot.on_callback))
    app.add_handler(MessageHandler(filters.VOICE, bot.on_voice))
    app.add_handler(MessageHandler(FILE_FILTER, bot.on_file))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, bot.on_text))
    if not settings.calls_server_here and settings.port:
        from . import health
        health.start(settings.port)
    log.info("Jarvis is polling Telegram.")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
