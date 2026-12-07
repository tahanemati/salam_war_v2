import time
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, TelegramObject


class ThrottlingMiddleware(BaseMiddleware):
    def __init__(self, rate_limit: float = 0.5) -> None:
        self.rate_limit = rate_limit
        self._last_request: dict[int, float] = {}

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        tg_user = getattr(event, "from_user", None)
        if not tg_user:
            return await handler(event, data)

        now = time.monotonic()
        last = self._last_request.get(tg_user.id, 0.0)

        if now - last < self.rate_limit:
            if isinstance(event, CallbackQuery):
                await event.answer("⏳ کمی آهسته‌تر کلیک کنید.", show_alert=False)
            return None

        self._last_request[tg_user.id] = now

        # پاک‌سازی دوره‌ای حافظه برای جلوگیری از رشد بی‌رویه
        if len(self._last_request) > 5000:
            cutoff = now - 60.0
            self._last_request = {
                uid: ts for uid, ts in self._last_request.items() if ts > cutoff
            }

        return await handler(event, data)