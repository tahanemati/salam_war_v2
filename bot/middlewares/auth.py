from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from db.models import User


class AuthMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        tg_user = getattr(event, "from_user", None)
        session: AsyncSession | None = data.get("session")

        db_user = None
        if tg_user and session:
            stmt = (
                select(User)
                .options(selectinload(User.tribe))
                .where(User.telegram_id == tg_user.id)
            )
            result = await session.execute(stmt)
            db_user = result.scalar_one_or_none()

            if db_user and db_user.is_banned:
                if isinstance(event, CallbackQuery):
                    await event.answer(
                        "⛔ حساب کاربری شما توسط مدیریت مسدود شده است.",
                        show_alert=True,
                    )
                elif isinstance(event, Message):
                    await event.answer(
                        "⛔ حساب کاربری شما توسط مدیریت مسدود شده است."
                    )
                return None

            # همگام‌سازی نام و یوزرنیم در صورت تغییر در تلگرام
            if db_user:
                changed = False
                if db_user.username != tg_user.username:
                    db_user.username = tg_user.username
                    changed = True
                if db_user.full_name != tg_user.full_name:
                    db_user.full_name = tg_user.full_name
                    changed = True
                if changed:
                    await session.commit()

        data["db_user"] = db_user
        return await handler(event, data)