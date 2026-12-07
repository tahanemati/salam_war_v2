import asyncio
import gzip
import logging
import os
from datetime import datetime, timezone
from urllib.parse import urlparse

from aiogram import Bot
from aiogram.types import BufferedInputFile
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.config import settings
from bot.handlers.combat import publish_battle_notifications
from bot.services.combat_service import process_due_group_operations
from bot.services.economy_service import process_scheduled_payouts
from db.session import async_session_maker

logger = logging.getLogger(__name__)


async def create_database_backup_bytes() -> tuple[str, bytes]:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    url = settings.DATABASE_URL

    if url.startswith("sqlite"):
        db_path = url.split("///", 1)[-1]
        with open(db_path, "rb") as f:
            raw = f.read()
        return f"salam_war_sqlite_{ts}.db.gz", gzip.compress(raw)

    parsed = urlparse(url.replace("+asyncpg", ""))
    env = os.environ.copy()
    if parsed.password:
        env["PGPASSWORD"] = parsed.password

    proc = await asyncio.create_subprocess_exec(
        "pg_dump",
        "-h", parsed.hostname or "localhost",
        "-p", str(parsed.port or 5432),
        "-U", parsed.username or "postgres",
        "-d", parsed.path.lstrip("/"),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env,
    )
    stdout, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(stderr.decode("utf-8", errors="ignore"))

    return f"salam_war_pg_{ts}.sql.gz", gzip.compress(stdout)


async def run_economy_payout_job(bot: Bot) -> None:
    try:
        async with async_session_maker() as session:
            result = await process_scheduled_payouts(session)
            if result["bank_paid"] or result["workbook_paid"]:
                logger.info(
                    "Auto payouts processed: bank=%s, workbooks=%s",
                    result["bank_paid"],
                    result["workbook_paid"],
                )
        for tg_id, msg in result.get("notifications", []):
            try:
                await bot.send_message(tg_id, msg)
                await asyncio.sleep(0.05)
            except Exception:
                pass
    except Exception:
        logger.exception("Error in run_economy_payout_job")


async def run_group_operations_job(bot: Bot) -> None:
    try:
        async with async_session_maker() as session:
            results = await process_due_group_operations(session)
        for res in results:
            if not res.get("cancelled"):
                await publish_battle_notifications(bot, res)
    except Exception:
        logger.exception("Error in run_group_operations_job")


async def run_auto_backup_job(bot: Bot) -> None:
    if not settings.BACKUP_CHANNEL_ID:
        return
    try:
        filename, data = await create_database_backup_bytes()
        await bot.send_document(
            settings.BACKUP_CHANNEL_ID,
            document=BufferedInputFile(data, filename=filename),
            caption=f"💾 بکاپ خودکار ۶ ساعته SALAM WAR\n<code>{filename}</code>",
        )
        logger.info("Automatic DB backup sent: %s", filename)
    except Exception:
        logger.exception("Error in run_auto_backup_job")


def setup_scheduler(bot: Bot) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        run_economy_payout_job,
        trigger="interval",
        minutes=10,
        args=[bot],
        id="economy_payout_job",
        replace_existing=True,
    )
    scheduler.add_job(
        run_group_operations_job,
        trigger="interval",
        minutes=1,
        args=[bot],
        id="group_operations_job",
        replace_existing=True,
    )
    scheduler.add_job(
        run_auto_backup_job,
        trigger="interval",
        hours=6,
        args=[bot],
        id="auto_backup_job",
        replace_existing=True,
    )
    return scheduler