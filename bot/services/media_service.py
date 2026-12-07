import html
from datetime import timedelta

import jdatetime
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.config import settings
from bot.services.economy_service import ensure_utc, get_setting_int, utcnow
from db.models import (
    REACTION_EMOJIS,
    STATEMENT_TYPE_LABELS,
    NewsEvent,
    Statement,
    StatementComment,
    StatementReaction,
    Tribe,
    User,
    UserRole,
)


class MediaError(Exception):
    """خطای قابل نمایش در بخش رسانه و بیانیه‌ها."""


def jalali_now_str(dt) -> str:
    jdt = jdatetime.datetime.fromgregorian(datetime=dt.replace(tzinfo=None))
    return jdt.strftime("%Y/%m/%d - %H:%M")


async def can_user_issue_statement(session: AsyncSession, user: User) -> bool:
    """فرمانده، معاون، ادمین‌ها و (در صورتی که قبیله هنوز فرمانده نداشته باشد) اعضای قبیله مجازند."""
    if user.telegram_id in settings.admin_ids_list:
        return True
    if user.role in (UserRole.COMMANDER.value, UserRole.DEPUTY.value):
        return True

    has_leader = (
        await session.execute(
            select(func.count(User.id)).where(
                User.tribe_id == user.tribe_id,
                User.role.in_([UserRole.COMMANDER.value, UserRole.DEPUTY.value]),
            )
        )
    ).scalar_one()
    return int(has_leader) == 0


async def record_news_event(
    session: AsyncSession,
    category: str,
    title: str,
    body: str,
    published: bool = False,
) -> NewsEvent:
    ev = NewsEvent(
        category=category,
        title=title,
        body=body,
        published_to_channel=published,
    )
    session.add(ev)
    await session.flush()
    return ev


async def broadcast_news_to_channel(
    bot: Bot,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> int | None:
    if not settings.NEWS_CHANNEL_ID:
        return None
    try:
        msg = await bot.send_message(
            settings.NEWS_CHANNEL_ID,
            text,
            reply_markup=reply_markup,
        )
        return msg.message_id
    except Exception:
        return None


def format_statement_card(
    stmt: Statement,
    reaction_counts: dict[str, int] | None = None,
    comments_count: int = 0,
) -> str:
    type_label = STATEMENT_TYPE_LABELS.get(stmt.statement_type, "📰 بیانیه رسمی")
    author_name = html.escape(stmt.author.full_name) if stmt.author else "نامشخص"
    tribe_name = stmt.tribe.name if stmt.tribe else "نامشخص"
    target_line = (
        f"🎯 مخاطب: <b>قبیله {stmt.target_tribe.name}</b>\n"
        if stmt.target_tribe
        else "🌍 مخاطب: <b>همه قبایل SALAM WAR</b>\n"
    )
    body_safe = html.escape(stmt.body)
    ts = jalali_now_str(stmt.created_at)

    footer = ""
    if reaction_counts is not None:
        r_parts = [
            f"{emoji} {reaction_counts.get(key, 0)}"
            for key, emoji in REACTION_EMOJIS.items()
        ]
        footer = (
            f"\n━━━━━━━━━━━━━━━━━━━━\n"
            f"{'  |  '.join(r_parts)}\n"
            f"💬 نظرات ثبت‌شده: <b>{comments_count}</b>"
        )

    return (
        f"{type_label} — <b>شماره #{stmt.id}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏰 صادرکننده: <b>قبیله {tribe_name}</b>\n"
        f"👤 از طرف: <b>{author_name}</b>\n"
        f"{target_line}"
        f"🕒 زمان: <code>{ts}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{body_safe}"
        f"{footer}"
    )


async def create_statement(
    session: AsyncSession,
    user: User,
    statement_type: str,
    body: str,
    target_tribe_id: int | None = None,
) -> Statement:
    if not await can_user_issue_statement(session, user):
        raise MediaError(
            "فقط فرمانده یا معاون قبیله مجاز به صدور بیانیه رسمی هستند."
        )

    cleaned = body.strip()
    if len(cleaned) < 10:
        raise MediaError("متن بیانیه خیلی کوتاه است (حداقل ۱۰ کاراکتر بنویسید).")
    if len(cleaned) > 700:
        raise MediaError("متن بیانیه نباید بیشتر از ۷۰۰ کاراکتر باشد.")

    tribe = await session.get(Tribe, user.tribe_id)
    now = utcnow()
    if tribe.media_muted_until and ensure_utc(tribe.media_muted_until) > now:
        mins = max(
            1, int((ensure_utc(tribe.media_muted_until) - now).total_seconds() // 60)
        )
        raise MediaError(
            f"دسترسی صدور بیانیه قبیله شما توسط مدیریت به مدت {mins} دقیقه محدود شده است."
        )

    cooldown_mins = await get_setting_int(session, "statement_cooldown_minutes", 15)
    if cooldown_mins > 0 and user.telegram_id not in settings.admin_ids_list:
        last_stmt = (
            await session.execute(
                select(Statement)
                .where(
                    Statement.tribe_id == user.tribe_id,
                    Statement.is_deleted.is_(False),
                )
                .order_by(desc(Statement.created_at))
                .limit(1)
            )
        ).scalar_one_or_none()
        if last_stmt:
            elapsed = now - ensure_utc(last_stmt.created_at)
            if elapsed < timedelta(minutes=cooldown_mins):
                rem = max(
                    1, int((timedelta(minutes=cooldown_mins) - elapsed).total_seconds() // 60)
                )
                raise MediaError(
                    f"برای جلوگیری از اسپم، قبیله شما تا {rem} دقیقه دیگر امکان صدور بیانیه جدید ندارد."
                )

    stmt = Statement(
        tribe_id=user.tribe_id,
        author_user_id=user.id,
        target_tribe_id=target_tribe_id,
        statement_type=statement_type,
        body=cleaned,
    )
    session.add(stmt)
    await session.flush()

    type_label = STATEMENT_TYPE_LABELS.get(statement_type, "بیانیه رسمی")
    await record_news_event(
        session=session,
        category="statement",
        title=f"{type_label} از {tribe.name}",
        body=cleaned[:220],
        published=bool(settings.NEWS_CHANNEL_ID),
    )
    await session.commit()

    loaded = (
        await session.execute(
            select(Statement)
            .options(
                selectinload(Statement.tribe),
                selectinload(Statement.target_tribe),
                selectinload(Statement.author),
            )
            .where(Statement.id == stmt.id)
        )
    ).scalar_one()
    return loaded


async def publish_statement_to_channel(
    bot: Bot, session: AsyncSession, stmt: Statement
) -> None:
    if not settings.NEWS_CHANNEL_ID:
        return

    card = format_statement_card(stmt)
    kb = None
    try:
        me = await bot.get_me()
        if me.username:
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="💬 ثبت واکنش و نظر در ربات SALAM WAR",
                            url=f"https://t.me/{me.username}?start=stmt_{stmt.id}",
                        )
                    ]
                ]
            )
    except Exception:
        pass

    msg_id = await broadcast_news_to_channel(bot, card, reply_markup=kb)
    if msg_id:
        stmt.channel_message_id = msg_id
        await session.commit()


async def get_statement_with_stats(
    session: AsyncSession, statement_id: int
) -> tuple[Statement | None, dict[str, int], int]:
    stmt = (
        await session.execute(
            select(Statement)
            .options(
                selectinload(Statement.tribe),
                selectinload(Statement.target_tribe),
                selectinload(Statement.author),
            )
            .where(Statement.id == statement_id, Statement.is_deleted.is_(False))
        )
    ).scalar_one_or_none()
    if not stmt:
        return None, {}, 0

    rows = (
        await session.execute(
            select(StatementReaction.reaction, func.count(StatementReaction.id))
            .where(StatementReaction.statement_id == stmt.id)
            .group_by(StatementReaction.reaction)
        )
    ).all()
    counts = {r: int(c) for r, c in rows}

    comments_count = int(
        (
            await session.execute(
                select(func.count(StatementComment.id)).where(
                    StatementComment.statement_id == stmt.id,
                    StatementComment.is_deleted.is_(False),
                )
            )
        ).scalar_one()
    )
    return stmt, counts, comments_count


async def toggle_statement_reaction(
    session: AsyncSession, statement_id: int, user_id: int, reaction_key: str
) -> str:
    if reaction_key not in REACTION_EMOJIS:
        raise MediaError("واکنش نامعتبر است.")

    stmt = await session.get(Statement, statement_id)
    if not stmt or stmt.is_deleted:
        raise MediaError("این بیانیه یافت نشد.")

    existing = (
        await session.execute(
            select(StatementReaction).where(
                StatementReaction.statement_id == statement_id,
                StatementReaction.user_id == user_id,
            )
        )
    ).scalar_one_or_none()

    if existing:
        if existing.reaction == reaction_key:
            await session.delete(existing)
            await session.commit()
            return "واکنش شما برداشته شد."
        existing.reaction = reaction_key
        await session.commit()
        return f"واکنش شما به {REACTION_EMOJIS[reaction_key]} تغییر یافت."

    session.add(
        StatementReaction(
            statement_id=statement_id,
            user_id=user_id,
            reaction=reaction_key,
        )
    )
    await session.commit()
    return f"واکنش {REACTION_EMOJIS[reaction_key]} ثبت شد."


async def add_statement_comment(
    session: AsyncSession, statement_id: int, user_id: int, body: str
) -> StatementComment:
    cleaned = body.strip()
    if len(cleaned) < 2:
        raise MediaError("متن نظر خیلی کوتاه است.")
    if len(cleaned) > 250:
        raise MediaError("حداکثر طول هر نظر ۲۵۰ کاراکتر است.")

    stmt = await session.get(Statement, statement_id)
    if not stmt or stmt.is_deleted:
        raise MediaError("این بیانیه دیگر موجود نیست.")

    comment = StatementComment(
        statement_id=statement_id,
        user_id=user_id,
        body=cleaned,
    )
    session.add(comment)
    await session.commit()
    return comment


async def list_statements(
    session: AsyncSession,
    page: int = 1,
    per_page: int = 6,
    tribe_id: int | None = None,
) -> tuple[list[Statement], int]:
    conds = [Statement.is_deleted.is_(False)]
    if tribe_id is not None:
        conds.append(Statement.tribe_id == tribe_id)

    total = int(
        (await session.execute(select(func.count(Statement.id)).where(*conds))).scalar_one()
    )
    rows = list(
        (
            await session.execute(
                select(Statement)
                .options(selectinload(Statement.tribe))
                .where(*conds)
                .order_by(desc(Statement.created_at), desc(Statement.id))
                .offset((page - 1) * per_page)
                .limit(per_page)
            )
        ).scalars().all()
    )
    return rows, total


async def list_statement_comments(
    session: AsyncSession, statement_id: int, limit: int = 12
) -> list[StatementComment]:
    rows = (
        await session.execute(
            select(StatementComment)
            .options(selectinload(StatementComment.user).selectinload(User.tribe))
            .where(
                StatementComment.statement_id == statement_id,
                StatementComment.is_deleted.is_(False),
            )
            .order_by(desc(StatementComment.created_at))
            .limit(limit)
        )
    ).scalars().all()
    return list(rows)


async def list_news_events(session: AsyncSession, limit: int = 12) -> list[NewsEvent]:
    rows = (
        await session.execute(
            select(NewsEvent)
            .order_by(desc(NewsEvent.created_at), desc(NewsEvent.id))
            .limit(limit)
        )
    ).scalars().all()
    return list(rows)