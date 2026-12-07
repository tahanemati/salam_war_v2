import html
from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.services.economy_service import utcnow
from bot.services.progression_service import get_user_badges_prefix, grant_user_xp
from bot.services.v2_features_service import list_season_archives
from db.models import (
    DiplomacyRelation,
    Mission,
    RelationStatus,
    RelationType,
    Statement,
    StatementComment,
    StatementReaction,
    Territory,
    Transaction,
    Tribe,
    TribeStatus,
    TxType,
    User,
    UserMission,
)

router = Router(name="ranking_router")


def _ranking_keyboard(active_tab: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=("✅ " if active_tab == "tribes" else "") + "🏆 رتبه‌بندی قبایل",
                    callback_data="menu:ranking",
                ),
                InlineKeyboardButton(
                    text=("✅ " if active_tab == "players" else "") + "👑 برترین بازیکنان",
                    callback_data="rank:players",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=("✅ " if active_tab == "seasons" else "") + "🏛️ تالار افتخارات (فصل‌ها)",
                    callback_data="rank:seasons",
                )
            ],
            [
                InlineKeyboardButton(text="🔄 بروزرسانی زنده", callback_data="menu:ranking"),
                InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main"),
            ],
        ]
    )


@router.callback_query(F.data == "menu:ranking")
async def cb_ranking_tribes(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    tribes = list((await session.execute(select(Tribe))).scalars().all())

    user_stats = {
        tid: (int(cnt), int(coins))
        for tid, cnt, coins in (
            await session.execute(
                select(
                    User.tribe_id,
                    func.count(User.id),
                    func.coalesce(func.sum(User.salam_coin), 0),
                ).group_by(User.tribe_id)
            )
        ).all()
    }

    terr_counts = {
        tid: int(cnt)
        for tid, cnt in (
            await session.execute(
                select(Territory.owner_tribe_id, func.count(Territory.id))
                .where(Territory.owner_tribe_id.is_not(None))
                .group_by(Territory.owner_tribe_id)
            )
        ).all()
    }

    ally_counts: dict[int, int] = {}
    active_allies = (
        await session.execute(
            select(DiplomacyRelation).where(
                DiplomacyRelation.rel_type == RelationType.ALLIANCE.value,
                DiplomacyRelation.status == RelationStatus.ACTIVE.value,
            )
        )
    ).scalars().all()
    for r in active_allies:
        ally_counts[r.tribe_a_id] = ally_counts.get(r.tribe_a_id, 0) + 1
        ally_counts[r.tribe_b_id] = ally_counts.get(r.tribe_b_id, 0) + 1

    tribes.sort(
        key=lambda t: (
            1 if t.status == TribeStatus.ACTIVE.value else 0,
            t.total_score,
            t.wins,
        ),
        reverse=True,
    )

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = ["🏆 <b>جدول رتبه‌بندی زنده ۱۵ قبیله SALAM WAR</b>\n━━━━━━━━━━━━━━━━━━━━"]
    for idx, t in enumerate(tribes, start=1):
        m_cnt, u_coins = user_stats.get(t.id, (0, 0))
        total_coins = t.treasury + u_coins
        t_cnt = terr_counts.get(t.id, 0)
        a_cnt = ally_counts.get(t.id, 0)
        mil_power = t.attack_power + t.defense_power
        badge = "💀" if t.status != TribeStatus.ACTIVE.value else medals.get(idx, f"{idx}.")

        lines.append(
            f"{badge} <b>{t.name}</b> — ⭐ <b>{t.total_score:,}</b>\n"
            f"   👥 {m_cnt} | 💰 {total_coins:,} | ⚔️ {mil_power:,} | "
            f"🏆 {t.wins}/💀 {t.losses} | 🗺️ {t_cnt} | 🤝 {a_cnt}"
        )

    try:
        await callback.message.edit_text(
            "\n".join(lines), reply_markup=_ranking_keyboard("tribes")
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data == "rank:players")
async def cb_ranking_players(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    top_users = list(
        (
            await session.execute(
                select(User)
                .options(selectinload(User.tribe))
                .where(User.is_banned.is_(False))
                .order_by(
                    desc(User.personal_attack + User.personal_defense),
                    desc(User.xp),
                    desc(User.salam_coin),
                )
                .limit(15)
            )
        ).scalars().all()
    )

    lines = ["👑 <b>۱۵ بازیکن برتر SALAM WAR</b>\n━━━━━━━━━━━━━━━━━━━━"]
    for idx, u in enumerate(top_users, start=1):
        pwr = u.personal_attack + u.personal_defense
        prefix = get_user_badges_prefix(u)
        lines.append(
            f"{idx}. {prefix} <b>{html.escape(u.full_name)}</b> ({u.tribe.name})\n"
            f"   ⚡ قدرت: <b>{pwr:,}</b> | 🎖 XP: <b>{u.xp:,}</b> | 💰 <b>{u.salam_coin:,}</b> | 🏆 {u.wins}"
        )

    try:
        await callback.message.edit_text(
            "\n".join(lines), reply_markup=_ranking_keyboard("players")
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data == "rank:seasons")
async def cb_ranking_seasons(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    archives = await list_season_archives(session)
    if not archives:
        text = (
            "🏛️ <b>تالار افتخارات (آرشیو فصل‌های SALAM WAR)</b>\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "هنوز هیچ فصلی بسته نشده است؛ رقابت <b>فصل ۱</b> در جریان است!\n"
            "در پایان فصل، اعضای ۳ قبیله برتر مدال افتخار دائمی دریافت می‌کنند."
        )
    else:
        blocks = [a.summary_text for a in archives[:3]]
        text = "🏛️ <b>تالار افتخارات SALAM WAR</b>\n━━━━━━━━━━━━━━━━━━━━\n\n" + "\n\n━━━━━━━━━━━━━━━━━━━━\n\n".join(
            blocks
        )

    try:
        await callback.message.edit_text(
            text[:4000], reply_markup=_ranking_keyboard("seasons")
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


# ════════════════════ سیستم مأموریت‌های روزانه ════════════════════


def _today_str() -> str:
    return utcnow().strftime("%Y-%m-%d")


def _today_start_utc() -> datetime:
    now = utcnow()
    return datetime(now.year, now.month, now.day, tzinfo=timezone.utc)


async def _is_mission_completed(
    session: AsyncSession, user_id: int, code: str
) -> bool:
    start = _today_start_utc()

    if code == "daily_checkin":
        return True
    if code == "daily_hourly":
        cnt = (
            await session.execute(
                select(func.count(Transaction.id)).where(
                    Transaction.user_id == user_id,
                    Transaction.tx_type == TxType.HOURLY_INCOME.value,
                    Transaction.created_at >= start,
                )
            )
        ).scalar_one()
        return int(cnt) > 0
    if code == "daily_treasury":
        cnt = (
            await session.execute(
                select(func.count(Transaction.id)).where(
                    Transaction.user_id == user_id,
                    Transaction.tx_type == TxType.TREASURY_DONATE.value,
                    Transaction.created_at >= start,
                )
            )
        ).scalar_one()
        return int(cnt) > 0
    if code == "daily_market":
        cnt = (
            await session.execute(
                select(func.count(Transaction.id)).where(
                    Transaction.user_id == user_id,
                    Transaction.tx_type.in_(
                        [TxType.EQUIP_BUY.value, TxType.EQUIP_UPGRADE.value]
                    ),
                    Transaction.created_at >= start,
                )
            )
        ).scalar_one()
        return int(cnt) > 0
    if code == "daily_media":
        c1 = int(
            (
                await session.execute(
                    select(func.count(Statement.id)).where(
                        Statement.author_user_id == user_id, Statement.created_at >= start
                    )
                )
            ).scalar_one()
        )
        c2 = int(
            (
                await session.execute(
                    select(func.count(StatementReaction.id)).where(
                        StatementReaction.user_id == user_id,
                        StatementReaction.created_at >= start,
                    )
                )
            ).scalar_one()
        )
        c3 = int(
            (
                await session.execute(
                    select(func.count(StatementComment.id)).where(
                        StatementComment.user_id == user_id,
                        StatementComment.created_at >= start,
                    )
                )
            ).scalar_one()
        )
        return (c1 + c2 + c3) > 0

    return False


@router.callback_query(F.data == "menu:missions")
async def cb_missions_menu(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    today = _today_str()
    missions = list(
        (
            await session.execute(
                select(Mission).where(Mission.is_active.is_(True)).order_by(Mission.id)
            )
        ).scalars().all()
    )
    claimed_ids = set(
        (
            await session.execute(
                select(UserMission.mission_id).where(
                    UserMission.user_id == db_user.id,
                    UserMission.mission_date == today,
                )
            )
        ).scalars().all()
    )

    builder = InlineKeyboardBuilder()
    lines = [
        f"🎯 <b>مأموریت‌های روزانه SALAM WAR</b> ({today})\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"با انجام هر مأموریت، سکه شخصی، +۳۵ XP و امتیاز قبیله دریافت کنید:"
    ]
    for m in missions:
        if m.id in claimed_ids:
            status_txt = "✅ دریافت شده"
        else:
            done = await _is_mission_completed(session, db_user.id, m.code)
            status_txt = "🎁 آماده دریافت!" if done else "⏳ انجام نشده"
            if done:
                builder.button(
                    text=f"🎁 دریافت پاداش: {m.title} (+{m.reward_coins} SC)",
                    callback_data=f"mis:claim:{m.id}",
                )
        lines.append(
            f"• <b>{m.title}</b> — {status_txt}\n"
            f"   └ {m.description}\n"
            f"   └ پاداش: <b>+{m.reward_coins:,} SC</b> | ⭐ <b>+{m.reward_tribe_score} امتیاز قبیله</b>"
        )

    builder.adjust(1)
    builder.row(
        InlineKeyboardButton(text="🔥 جایزه استریک ۷ روزه", callback_data="eco:streak"),
        InlineKeyboardButton(text="🎟️ بتل‌پس VIP", callback_data="menu:battlepass"),
    )
    builder.row(
        InlineKeyboardButton(text="🔄 بروزرسانی", callback_data="menu:missions"),
        InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main"),
    )

    try:
        await callback.message.edit_text("\n\n".join(lines), reply_markup=builder.as_markup())
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("mis:claim:"))
async def cb_mission_claim(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    mission_id = int(callback.data.split(":")[2])
    mission = await session.get(Mission, mission_id)
    if not mission or not mission.is_active:
        await callback.answer("مأموریت یافت نشد.", show_alert=True)
        return

    today = _today_str()
    already = (
        await session.execute(
            select(UserMission).where(
                UserMission.user_id == db_user.id,
                UserMission.mission_id == mission.id,
                UserMission.mission_date == today,
            )
        )
    ).scalar_one_or_none()
    if already:
        await callback.answer("پاداش این مأموریت را امروز دریافت کرده‌اید.", show_alert=True)
        return

    if not await _is_mission_completed(session, db_user.id, mission.code):
        await callback.answer("شرایط این مأموریت هنوز تکمیل نشده است!", show_alert=True)
        return

    user = (
        await session.execute(
            select(User).where(User.id == db_user.id).with_for_update()
        )
    ).scalar_one()
    tribe = (
        await session.execute(
            select(Tribe).where(Tribe.id == user.tribe_id).with_for_update()
        )
    ).scalar_one()

    user.salam_coin += mission.reward_coins
    tribe.total_score += mission.reward_tribe_score
    xp_gain = await grant_user_xp(session, user, 35)

    session.add(
        UserMission(user_id=user.id, mission_id=mission.id, mission_date=today)
    )
    session.add(
        Transaction(
            idempotency_key=f"mission:{user.id}:{mission.id}:{today}",
            user_id=user.id,
            tribe_id=tribe.id,
            tx_type=TxType.MISSION_REWARD.value,
            amount=mission.reward_coins,
            fee=0,
            balance_after=user.salam_coin,
            description=f"پاداش مأموریت روزانه: {mission.title} (+{xp_gain} XP)",
        )
    )
    await session.commit()

    await callback.answer(
        f"🎉 +{mission.reward_coins:,} SC، +{xp_gain} XP و +{mission.reward_tribe_score} امتیاز قبیله دریافت شد!",
        show_alert=True,
    )
    await cb_missions_menu(callback, session, db_user)