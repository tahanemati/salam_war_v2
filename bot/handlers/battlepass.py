import jdatetime
from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy.ext.asyncio import AsyncSession

from bot.services.battlepass_service import (
    FREE_REWARDS,
    PREMIUM_REWARDS,
    BattlePassError,
    buy_battlepass_with_coins,
    claim_all_available_rewards,
    claim_battlepass_day,
    format_reward_summary,
    get_user_bp_status,
)
from db.models import User

router = Router(name="battlepass_router")


def _jalali_date(dt) -> str:
    if not dt:
        return "-"
    jdt = jdatetime.datetime.fromgregorian(datetime=dt.replace(tzinfo=None))
    return jdt.strftime("%Y/%m/%d")


def _bp_hub_keyboard(status: dict) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []

    if status["total_claimable"] > 0:
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"🎁 دریافت یکجای {status['total_claimable']} جایزه آماده!",
                    callback_data="bp:claim_all",
                )
            ]
        )

    rows.append(
        [
            InlineKeyboardButton(
                text="📋 مشاهده لیست جوایز ۳۰ روزه",
                callback_data="bp:rewards:1",
            )
        ]
    )

    if not status["active"]:
        card_pkg = status["card_pkg"]
        if card_pkg:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"💳 خرید کارت‌به‌کارت ({card_pkg.price_toman:,} تومان)",
                        callback_data=f"pay:pick:{card_pkg.id}",
                    )
                ]
            )
        if status["coin_price"] > 0:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"🪙 خرید با سکه ({status['coin_price']:,} SC)",
                        callback_data="bp:buy_coin_ask",
                    )
                ]
            )

    rows.append(
        [InlineKeyboardButton(text="🏠 بازگشت به منوی اصلی", callback_data="menu:main")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_bp_hub(
    callback: CallbackQuery, session: AsyncSession, db_user: User
) -> None:
    status = await get_user_bp_status(session, db_user)

    if status["active"]:
        status_block = (
            f"👑 وضعیت: <b>فعال (VIP طلایی)</b>\n"
            f"📆 پیشرفت دوره: <b>روز {status['premium_unlocked_day']} از ۳۰</b> "
            f"(دریافت‌شده: <b>{len(status['premium_claimed'])}/30</b>)\n"
            f"⏳ اعتبار باقی‌مانده: <b>{status['remaining_days']} روز</b> "
            f"(تا <code>{_jalali_date(status['expires_at'])}</code>)\n"
        )
    else:
        status_block = (
            f"🔒 وضعیت: <b>غیرفعال (مسیر رایگان)</b>\n"
            f"🆓 پیشرفت ماهانه رایگان: <b>روز {status['free_unlocked_day']} از ۳۰</b>\n"
        )

    claim_line = (
        f"🎁 جوایز آماده دریافت همین الان: <b>{status['total_claimable']} جایزه!</b>\n"
        if status["total_claimable"] > 0
        else "ℹ️ تمام جوایز بازشده تا امروز را دریافت کرده‌اید.\n"
    )

    text = (
        f"🎟️ <b>بتل‌پس ۳۰ روزه SALAM WAR (VIP)</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{status_block}"
        f"{claim_line}"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"✨ <b>مزایای دائمی ۳۰ روزه با خرید بتل‌پس:</b>\n"
        f"• نشان اختصاصی <b>👑 VIP</b> کنار نام در پروفایل و رتبه‌بندی\n"
        f"• <b>+{status['hourly_pct']}%</b> افزایش درآمد ساعتی\n"
        f"• <b>+{status['xp_pct']}%</b> افزایش XP برای ارتقای سریع‌تر درجه\n"
        f"• <b>۳۰٪ تخفیف</b> در هزینه عملیات جاسوسی\n"
        f"• <b>۳۰ جایزه روزانه</b> شامل بیش از <b>۴۰,۰۰۰ SC</b> + ۶ تجهیز نظامی:\n"
        f"  └ روز ۵: 🚀 شهاب ۳ | روز ۱۰: 🛡️ پاتریوت | روز ۱۵: ✈️ F-16\n"
        f"  └ روز ۲۰: 🛡️ S-300 | روز ۲۵: 🚀 تاماهاک | روز ۳۰: ✈️ <b>F-35 + ۵,۰۰۰ SC</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<i>💡 اگر روزی وارد ربات نشوید جایزه‌اش نمی‌سوزد و تا پایان ۳۰ روز قابل دریافت است.</i>"
    )

    try:
        await callback.message.edit_text(text, reply_markup=_bp_hub_keyboard(status))
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=_bp_hub_keyboard(status))


@router.callback_query(F.data == "menu:battlepass")
async def cb_bp_hub(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return
    await _render_bp_hub(callback, session, db_user)
    await callback.answer()


@router.callback_query(F.data.startswith("bp:rewards:"))
async def cb_bp_rewards(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    page = max(1, min(3, int(callback.data.split(":")[2])))
    start_day = (page - 1) * 10 + 1
    end_day = start_day + 9

    status = await get_user_bp_status(session, db_user)
    builder = InlineKeyboardBuilder()

    lines = [
        f"📋 <b>جوایز بتل‌پس — روز {start_day} تا {end_day}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    ]

    for day in range(start_day, end_day + 1):
        p_rew = PREMIUM_REWARDS[day]
        if day in status["premium_claimed"]:
            p_mark = "✅"
        elif status["active"] and day <= status["premium_unlocked_day"]:
            p_mark = "🎁"
            builder.button(
                text=f"🎁 VIP روز {day}", callback_data=f"bp:claim:premium:{day}"
            )
        else:
            p_mark = "🔒"

        lines.append(f"{p_mark} <b>روز {day} (VIP):</b> {format_reward_summary(p_rew)}")

        if day in FREE_REWARDS:
            f_rew = FREE_REWARDS[day]
            if day in status["free_claimed"]:
                f_mark = "✅"
            elif day <= status["free_unlocked_day"]:
                f_mark = "🆓"
                builder.button(
                    text=f"🆓 رایگان روز {day}", callback_data=f"bp:claim:free:{day}"
                )
            else:
                f_mark = "⏳"
            lines.append(
                f"   └ {f_mark} <i>رایگان روز {day}:</i> {format_reward_summary(f_rew)}"
            )

    builder.adjust(2)

    if status["total_claimable"] > 0:
        builder.row(
            InlineKeyboardButton(
                text=f"🎁 دریافت همه ({status['total_claimable']} جایزه)",
                callback_data="bp:claim_all",
            )
        )

    nav_row: list[InlineKeyboardButton] = []
    if page > 1:
        nav_row.append(
            InlineKeyboardButton(
                text="⬅️ روزهای قبلی", callback_data=f"bp:rewards:{page - 1}"
            )
        )
    nav_row.append(InlineKeyboardButton(text=f"صفحه {page}/3", callback_data="noop"))
    if page < 3:
        nav_row.append(
            InlineKeyboardButton(
                text="روزهای بعدی ➡️", callback_data=f"bp:rewards:{page + 1}"
            )
        )
    builder.row(*nav_row)
    builder.row(
        InlineKeyboardButton(text="🔙 صفحه بتل‌پس", callback_data="menu:battlepass"),
        InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main"),
    )

    try:
        await callback.message.edit_text(
            "\n".join(lines), reply_markup=builder.as_markup()
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("bp:claim:"))
async def cb_bp_claim_day(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    parts = callback.data.split(":")
    track = parts[2]
    day = int(parts[3])

    try:
        res = await claim_battlepass_day(session, db_user.id, day, track)
    except BattlePassError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await session.refresh(db_user)
    eq_txt = f"\n🎖️ تجهیز اضافه شده به انبار: {res['equip_qty']}× {res['equip_name']}" if res["equip_name"] else ""
    await callback.answer(
        f"🎉 جایزه روز {res['day']} دریافت شد!\n"
        f"+{res['coins']:,} SC | +{res['xp']} XP | ⭐+{res['tribe_score']} قبیله{eq_txt}",
        show_alert=True,
    )
    page = ((day - 1) // 10) + 1
    callback.data = f"bp:rewards:{page}"  # نمایش مجدد همان صفحه
    await cb_bp_rewards(callback, session, db_user)


@router.callback_query(F.data == "bp:claim_all")
async def cb_bp_claim_all(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    try:
        res = await claim_all_available_rewards(session, db_user.id)
    except BattlePassError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await session.refresh(db_user)
    eq_line = f"\n🎖️ تجهیزات: {', '.join(res['equips'])}" if res["equips"] else ""
    await callback.answer(
        f"🎉 {res['claimed_count']} جایزه بتل‌پس یکجا دریافت شد!\n"
        f"+{res['coins']:,} SC | +{res['xp']} XP | ⭐+{res['tribe_score']} قبیله{eq_line}",
        show_alert=True,
    )
    await _render_bp_hub(callback, session, db_user)


@router.callback_query(F.data == "bp:buy_coin_ask")
async def cb_bp_buy_coin_ask(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    status = await get_user_bp_status(session, db_user)
    if status["active"]:
        await callback.answer("بتل‌پس شما هم‌اکنون فعال است!", show_alert=True)
        return
    if status["coin_price"] <= 0:
        await callback.answer("خرید با سکه غیرفعال است.", show_alert=True)
        return

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"✅ تأیید خرید ({status['coin_price']:,} SC)",
                    callback_data="bp:buy_coin_do",
                )
            ],
            [InlineKeyboardButton(text="❌ انصراف", callback_data="menu:battlepass")],
        ]
    )
    await callback.message.edit_text(
        f"🎟️ <b>تأیید خرید بتل‌پس ۳۰ روزه با سکه</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 هزینه: <b>{status['coin_price']:,} Salam Coin</b>\n"
        f"💰 موجودی آزاد شما: <b>{db_user.salam_coin:,} SC</b>\n"
        f"⏳ مدت اعتبار: <b>۳۰ روز کامل (VIP + ۳۰ جایزه روزانه)</b>\n\n"
        f"آیا از فعال‌سازی مطمئن هستید؟",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data == "bp:buy_coin_do")
async def cb_bp_buy_coin_do(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    try:
        res = await buy_battlepass_with_coins(session, db_user.id)
    except BattlePassError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await session.refresh(db_user)
    await callback.answer(
        f"👑 تبریک! بتل‌پس {res['duration_days']} روزه VIP فعال شد! همین الان جایزه روز ۱ رو بگیر.",
        show_alert=True,
    )
    await _render_bp_hub(callback, session, db_user)