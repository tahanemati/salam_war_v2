import logging
import time
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    TelegramObject,
)
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from db.models import GameSetting

logger = logging.getLogger(__name__)

_VERIFIED_CACHE: dict[tuple[int, str], float] = {}
_CACHE_TTL_SECONDS = 60.0


def _parse_channels(raw: str) -> list[tuple[int | str, str, str]]:
    channels: list[tuple[int | str, str, str]] = []
    for idx, part in enumerate(raw.split(","), start=1):
        item = part.strip()
        if not item:
            continue

        if "|" in item:
            chat_part, link_part = item.split("|", 1)
            chat_raw = chat_part.strip()
            url = link_part.strip()
            chat_id: int | str = (
                int(chat_raw) if chat_raw.lstrip("-").isdigit() else chat_raw
            )
            label = f"📢 عضویت در کانال {idx}"
            channels.append((chat_id, url, label))
        else:
            username = item if item.startswith("@") else f"@{item}"
            url = f"https://t.me/{username.lstrip('@')}"
            label = f"📢 عضویت در {username}"
            channels.append((username, url, label))

    return channels


class ForceJoinMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if not isinstance(event, (Message, CallbackQuery)):
            return await handler(event, data)

        user = event.from_user
        if user is None or user.id in settings.admin_ids_list:
            return await handler(event, data)

        session: AsyncSession | None = data.get("session")
        bot: Bot | None = data.get("bot") or event.bot
        if session is None or bot is None:
            return await handler(event, data)

        row = await session.get(GameSetting, "force_join_channels")
        raw_val = (row.value if row else "").strip()
        if not raw_val or raw_val.lower() in ("0", "-", "off", "none"):
            return await handler(event, data)

        is_recheck = (
            isinstance(event, CallbackQuery) and event.data == "force_join:check"
        )
        cache_key = (user.id, raw_val)
        now = time.monotonic()

        if not is_recheck:
            cached_until = _VERIFIED_CACHE.get(cache_key, 0.0)
            if now < cached_until:
                return await handler(event, data)

        channels = _parse_channels(raw_val)
        missing: list[tuple[str, str]] = []

        for chat_id, url, label in channels:
            try:
                member = await bot.get_chat_member(chat_id=chat_id, user_id=user.id)
                status = str(
                    member.status.value
                    if hasattr(member.status, "value")
                    else member.status
                )
                is_joined = status in ("member", "administrator", "creator") or (
                    status == "restricted"
                    and bool(getattr(member, "is_member", False))
                )
                if not is_joined:
                    missing.append((label, url))
            except (TelegramBadRequest, TelegramForbiddenError) as exc:
                logger.warning("ForceJoin check failed for %s: %s", chat_id, exc)
            except Exception as exc:
                logger.warning("Unexpected ForceJoin error for %s: %s", chat_id, exc)

        if not missing:
            _VERIFIED_CACHE[cache_key] = now + _CACHE_TTL_SECONDS
            return await handler(event, data)

        _VERIFIED_CACHE.pop(cache_key, None)

        buttons = [
            [InlineKeyboardButton(text=label, url=url)] for label, url in missing
        ]
        buttons.append(
            [
                InlineKeyboardButton(
                    text="✅ عضو شدم (بررسی مجدد)",
                    callback_data="force_join:check",
                )
            ]
        )
        kb = InlineKeyboardMarkup(inline_keyboard=buttons)
        text = (
            "🔒 <b>عضویت اجباری</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "برای ورود و بازی در <b>SALAM WAR</b>، ابتدا در کانال(های) زیر عضو شوید "
            "و سپس روی دکمه <b>«✅ عضو شدم»</b> کلیک کنید:"
        )

        if isinstance(event, CallbackQuery):
            if is_recheck:
                await event.answer("❌ هنوز عضو همه کانال‌ها نشده‌اید!", show_alert=True)
            else:
                await event.answer("🔒 ابتدا عضو کانال‌های زیر شوید.", show_alert=True)
                try:
                    await event.message.answer(text, reply_markup=kb)
                except TelegramBadRequest:
                    pass
        else:
            await event.answer(text, reply_markup=kb)

        return None