import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import settings
from bot.handlers.admin import router as admin_router
from bot.handlers.battlepass import router as battlepass_router
from bot.handlers.combat import router as combat_router
from bot.handlers.diplomacy import router as diplomacy_router
from bot.handlers.economy import router as economy_router
from bot.handlers.map import router as map_router
from bot.handlers.market import router as market_router
from bot.handlers.media import router as media_router
from bot.handlers.payment import router as payment_router
from bot.handlers.profile import router as profile_router
from bot.handlers.ranking import router as ranking_router
from bot.handlers.start import router as start_router
from bot.handlers.v2_features import router as v2_features_router
from bot.handlers.workbook import router as workbook_router
from bot.middlewares.auth import AuthMiddleware
from bot.middlewares.db import DbSessionMiddleware
from bot.middlewares.force_join import ForceJoinMiddleware
from bot.middlewares.throttling import ThrottlingMiddleware
from bot.scheduler.jobs import setup_scheduler
from db.seed import seed_all
from db.session import init_db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


async def _create_storage():
    if settings.REDIS_URL:
        try:
            from aiogram.fsm.storage.redis import RedisStorage

            storage = RedisStorage.from_url(settings.REDIS_URL)
            await storage.redis.ping()
            logger.info("Using RedisStorage for FSM")
            return storage
        except Exception as exc:
            logger.warning("Redis unavailable (%s); falling back to MemoryStorage", exc)
    return MemoryStorage()


async def main() -> None:
    logger.info("Initializing SALAM WAR V2 database & migrations...")
    await init_db()
    await seed_all()

    bot = Bot(
        token=settings.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    storage = await _create_storage()
    dp = Dispatcher(storage=storage)

    # ثبت میدل‌ورها به ترتیب صحیح (اول Throttling و DbSession، سپس ForceJoin و Auth)
    throttling = ThrottlingMiddleware(rate_limit=0.45)
    db_mw = DbSessionMiddleware()
    force_join_mw = ForceJoinMiddleware()
    auth_mw = AuthMiddleware()

    for mw in (throttling, db_mw, force_join_mw, auth_mw):
        dp.message.middleware(mw)
        dp.callback_query.middleware(mw)

    # ثبت تمام روترهای ورژن ۱ و ورژن ۲
    dp.include_routers(
        start_router,
        profile_router,
        economy_router,
        workbook_router,
        market_router,
        combat_router,
        diplomacy_router,
        media_router,
        map_router,
        ranking_router,
        payment_router,
        battlepass_router,
        v2_features_router,
        admin_router,
    )

    scheduler = setup_scheduler(bot)
    scheduler.start()
    logger.info("SALAM WAR V2 Scheduler & Polling started.")

    try:
        await bot.delete_webhook(drop_pending_updates=False)
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())