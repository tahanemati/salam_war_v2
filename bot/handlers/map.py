import math

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.config import settings
from bot.services.economy_service import (
    ensure_utc,
    get_tribe_territory_bonuses,
    new_idempotency_key,
    utcnow,
)
from bot.services.map_renderer import render_strategic_map
from bot.services.media_service import broadcast_news_to_channel, record_news_event
from bot.services.progression_service import grant_user_xp
from db.models import Territory, Transaction, Tribe, TribeStatus, TxType, User, UserRole

router = Router(name="map_router")


def _map_actions_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🏳️ تصرف مناطق بی‌طرف", callback_data="map:neutral"
                ),
                InlineKeyboardButton(
                    text="⚔️ تصرف قلمرو دشمن", callback_data="map:enemy_terrs"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🏰 قلمروهای قبیله من", callback_data="map:mine"
                ),
                InlineKeyboardButton(
                    text="🔄 بروزرسانی نقشه", callback_data="menu:map"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🏠 بازگشت به منوی اصلی", callback_data="menu:main"
                )
            ],
        ]
    )


@router.callback_query(F.data == "menu:map")
async def cb_map_view(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    await callback.answer("🗺️ در حال رندر نقشه زنده...")
    png_bytes = await render_strategic_map(session)

    rows = (
        await session.execute(
            select(Tribe.id, Tribe.name, func.count(Territory.id))
            .outerjoin(Territory, Territory.owner_tribe_id == Tribe.id)
            .group_by(Tribe.id, Tribe.name)
            .order_by(Tribe.id)
        )
    ).all()

    neutral_count = int(
        (
            await session.execute(
                select(func.count(Territory.id)).where(
                    Territory.owner_tribe_id.is_(None)
                )
            )
        ).scalar_one()
    )

    legend_lines = [f"T#{tid} {name}: <b>{cnt}</b>" for tid, name, cnt in rows]
    caption = (
        f"🗺️ <b>نقشه زنده قلمروهای SALAM WAR V2</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏳️ مناطق بی‌طرف: <b>{neutral_count}</b> | 🟢 اتحاد | 🟡 پایتخت | 🔵 سپر | 🟠 درگیر نبرد\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        + " | ".join(legend_lines[:8])
        + "\n"
        + " | ".join(legend_lines[8:])
    )

    photo = BufferedInputFile(png_bytes, filename="salam_war_map.png")
    await callback.message.answer_photo(
        photo=photo,
        caption=caption,
        reply_markup=_map_actions_keyboard(),
    )


@router.callback_query(F.data == "map:mine")
async def cb_map_mine(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    terrs = list(
        (
            await session.execute(
                select(Territory)
                .where(Territory.owner_tribe_id == db_user.tribe_id)
                .order_by(Territory.is_capital.desc(), Territory.id)
            )
        ).scalars().all()
    )
    bonuses = await get_tribe_territory_bonuses(session, db_user.tribe_id)
    now = utcnow()

    lines = [
        f"🏰 <b>قلمروهای تحت کنترل {db_user.tribe.name}</b> ({len(terrs)} منطقه)\n"
        f"✨ مجموع بونوس قلمروها: 💰+{bonuses['income']}% درآمد | ⚔️+{bonuses['attack']}% حمله | "
        f"🛡️+{bonuses['defense']}% دفاع | ⭐+{bonuses['score']}% امتیاز\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    ]
    if not terrs:
        lines.append("قبیله شما در حال حاضر هیچ قلمرویی در اختیار ندارد.")
    else:
        for t in terrs:
            tag = "👑 [مرکزی]" if t.is_capital else "📍 [استراتژیک]"
            prot = ""
            if t.protected_until and ensure_utc(t.protected_until) > now:
                rem_h = max(1, int(math.ceil((ensure_utc(t.protected_until) - now).total_seconds() / 3600)))
                prot = f" | 🔒 محافظت {rem_h}ساعت"
            lines.append(
                f"• <code>{t.code}</code> {tag} <b>{t.name}</b>\n"
                f"   └ مزیت واقعی: <b>{t.bonus_label}</b> | امتیاز: +{t.score_value}{prot}"
            )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🗺️ مشاهده تصویر نقشه", callback_data="menu:map")],
            [InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main")],
        ]
    )
    await callback.message.answer("\n".join(lines), reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data == "map:enemy_terrs")
async def cb_map_enemy_terrs(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    terrs = list(
        (
            await session.execute(
                select(Territory)
                .options(selectinload(Territory.owner_tribe))
                .where(
                    Territory.is_capital.is_(False),
                    Territory.owner_tribe_id.is_not(None),
                    Territory.owner_tribe_id != db_user.tribe_id,
                )
                .order_by(Territory.owner_tribe_id, Territory.id)
            )
        ).scalars().all()
    )
    if not terrs:
        await callback.answer("فعلاً هیچ منطقه استراتژیکی در اختیار قبایل دشمن نیست!", show_alert=True)
        return

    now = utcnow()
    builder = InlineKeyboardBuilder()
    lines = [
        "⚔️ <b>قلمروهای استراتژیک قبایل دشمن (قابل تصرف در نبرد)</b>\n"
        "━━━━━━━━━━━━━━━━━━━━"
    ]
    for t in terrs:
        owner_name = t.owner_tribe.name if t.owner_tribe else "-"
        if t.protected_until and ensure_utc(t.protected_until) > now:
            rem_h = max(1, int(math.ceil((ensure_utc(t.protected_until) - now).total_seconds() / 3600)))
            lines.append(
                f"• 🔒 <code>{t.code}</code> <b>{t.name}</b> ({owner_name}) — محافظت {rem_h}ساعت"
            )
        else:
            lines.append(
                f"• 🚩 <code>{t.code}</code> <b>{t.name}</b> — مالک: <b>{owner_name}</b> ({t.bonus_label})"
            )
            builder.button(
                text=f"⚔️ {t.code} ({owner_name[:12]})",
                callback_data=f"atk:terr_mode:{t.id}",
            )
    builder.adjust(2)
    builder.row(
        InlineKeyboardButton(text="🗺️ مشاهده نقشه", callback_data="menu:map"),
        InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main"),
    )

    await callback.message.answer("\n".join(lines), reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data == "map:neutral")
async def cb_map_neutral(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    tribe = await session.get(Tribe, db_user.tribe_id)
    treasury = tribe.treasury if tribe else 0

    neutrals = list(
        (
            await session.execute(
                select(Territory)
                .where(Territory.owner_tribe_id.is_(None))
                .order_by(Territory.claim_cost)
            )
        ).scalars().all()
    )

    if not neutrals:
        await callback.answer(
            "تمام مناطق بی‌طرف تصرف شده‌اند! از بخش «⚔️ تصرف قلمرو دشمن» برای فتح مناطق حریفان اقدام کنید.",
            show_alert=True,
        )
        return

    is_leader = db_user.role in (UserRole.COMMANDER.value, UserRole.DEPUTY.value)
    role_note = (
        "👑 <i>هزینه تصرف از خزانه قبیله کسر می‌شود.</i>\n"
        if is_leader
        else "🔒 <i>فقط فرمانده و معاون قبیله می‌توانند با خزانه قبیله قلمرو تصرف کنند.</i>\n"
    )

    builder = InlineKeyboardBuilder()
    lines = [
        f"🏳️ <b>مناطق بی‌طرف آماده تصرف</b>\n"
        f"🏦 خزانه قبیله {db_user.tribe.name}: <b>{treasury:,} SC</b>\n"
        f"{role_note}"
        f"━━━━━━━━━━━━━━━━━━━━"
    ]
    for t in neutrals:
        lines.append(
            f"• <code>{t.code}</code> <b>{t.name}</b> — 💵 {t.claim_cost:,} SC "
            f"(<b>{t.bonus_label}</b> | +{t.score_value} امتیاز)"
        )
        builder.button(
            text=f"🚩 تصرف {t.code} ({t.claim_cost:,} SC)",
            callback_data=f"map:claim:{t.id}",
        )
    builder.adjust(2)
    builder.row(
        InlineKeyboardButton(text="🗺️ مشاهده نقشه", callback_data="menu:map"),
        InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main"),
    )

    try:
        await callback.message.edit_text("\n".join(lines), reply_markup=builder.as_markup())
    except TelegramBadRequest:
        await callback.message.answer("\n".join(lines), reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("map:claim:"))
async def cb_map_claim(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None:
        return

    if db_user.role not in (UserRole.COMMANDER.value, UserRole.DEPUTY.value):
        await callback.answer(
            "⛔ فقط فرمانده و معاون قبیله می‌توانند با خزانه قبیله قلمرو تصرف کنند!",
            show_alert=True,
        )
        return

    terr_id = int(callback.data.split(":")[2])
    terr = (
        await session.execute(
            select(Territory).where(Territory.id == terr_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not terr or terr.owner_tribe_id is not None:
        await callback.answer("این منطقه قبلاً توسط قبیله دیگری تصرف شده است!", show_alert=True)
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

    if tribe.status != TribeStatus.ACTIVE.value:
        await callback.answer("قبیله سقوط‌کرده مجاز به تصرف قلمرو نیست.", show_alert=True)
        return
    if tribe.treasury < terr.claim_cost:
        await callback.answer(
            f"❌ موجودی خزانه قبیله کافی نیست!\nخزانه فعلی: {tribe.treasury:,} SC | هزینه تصرف: {terr.claim_cost:,} SC",
            show_alert=True,
        )
        return

    tribe.treasury -= terr.claim_cost
    terr.owner_tribe_id = tribe.id
    tribe.total_score += terr.score_value
    await grant_user_xp(session, user, 40)

    session.add(
        Transaction(
            idempotency_key=new_idempotency_key(f"terr:{terr.id}:{tribe.id}"),
            user_id=user.id,
            tribe_id=tribe.id,
            tx_type=TxType.TERRITORY_CLAIM.value,
            amount=-terr.claim_cost,
            fee=0,
            balance_after=user.salam_coin,
            description=f"تصرف منطقه {terr.name} از خزانه قبیله {tribe.name}",
        )
    )
    news_msg = (
        f"🚩 <b>تغییر نقشه قلمروها!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"قبیله <b>{tribe.name}</b> منطقه استراتژیک <b>{terr.name} ({terr.code})</b> را به تصرف خود درآورد "
        f"(<b>{terr.bonus_label}</b> | +{terr.score_value} امتیاز)!"
    )
    await record_news_event(
        session,
        category="territory",
        title=f"تصرف {terr.name} توسط {tribe.name}",
        body=news_msg,
        published=bool(settings.NEWS_CHANNEL_ID),
    )
    await session.commit()

    await broadcast_news_to_channel(bot, news_msg)
    await callback.answer(f"🚩 منطقه {terr.name} از خزانه {tribe.name} تصرف شد!", show_alert=True)
    await cb_map_neutral(callback, session, db_user)