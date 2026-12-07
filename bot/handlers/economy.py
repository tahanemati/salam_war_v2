import html
import math

import jdatetime
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.keyboards.inline import (
    get_bank_deposits_keyboard,
    get_bank_menu_keyboard,
    get_bank_withdraw_confirm_keyboard,
    get_cancel_fsm_keyboard,
    get_history_pagination_keyboard,
    get_transfer_confirm_keyboard,
)
from bot.services.economy_service import (
    EconomyError,
    claim_hourly_income,
    create_bank_deposit,
    donate_to_treasury,
    ensure_utc,
    find_user_by_identifier,
    get_setting_float,
    get_setting_int,
    get_tribe_tech_bonuses,
    get_tribe_territory_bonuses,
    get_user_financial_summary,
    get_user_transactions,
    new_idempotency_key,
    transfer_coins,
    utcnow,
    withdraw_bank_deposit,
)
from bot.services.progression_service import (
    ProgressionError,
    claim_daily_streak,
    get_military_rank,
    get_referral_count,
    get_streak_status,
    is_battlepass_active,
)
from db.models import BankDeposit, StakeStatus, TX_TYPE_LABELS, User

router = Router(name="economy_router")


class TransferFSM(StatesGroup):
    waiting_target = State()
    waiting_amount = State()
    confirming = State()


class TreasuryFSM(StatesGroup):
    waiting_amount = State()


class BankFSM(StatesGroup):
    waiting_amount = State()


def _jalali(dt) -> str:
    jdt = jdatetime.datetime.fromgregorian(datetime=dt.replace(tzinfo=None))
    return jdt.strftime("%Y/%m/%d %H:%M")


def _economy_v2_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💳 خرید Salam Coin و بتل‌پس",
                    callback_data="pay:menu",
                )
            ],
            [
                InlineKeyboardButton(
                    text="📚 کتاب‌کار سلام (Staking و سود خودکار)",
                    callback_data="wb:menu",
                )
            ],
            [
                InlineKeyboardButton(
                    text="⏱ دریافت درآمد ساعتی",
                    callback_data="eco:hourly",
                ),
                InlineKeyboardButton(
                    text="🔥 جایزه روزانه (استریک)",
                    callback_data="eco:streak",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🏦 بانک و سپرده",
                    callback_data="bank:menu",
                ),
                InlineKeyboardButton(
                    text="🤝 لینک دعوت دوستان",
                    callback_data="eco:referral",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="📤 انتقال سکه",
                    callback_data="eco:transfer_start",
                ),
                InlineKeyboardButton(
                    text="🏰 کمک به خزانه قبیله",
                    callback_data="eco:treasury_start",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="📜 تاریخچه تراکنش‌ها",
                    callback_data="eco:history:1",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏠 بازگشت به منوی اصلی",
                    callback_data="menu:main",
                )
            ],
        ]
    )


async def _render_economy_hub(
    session: AsyncSession, db_user: User
) -> str:
    summary = await get_user_financial_summary(session, db_user.id)
    total_assets = (
        db_user.salam_coin + summary["bank_locked"] + summary["workbook_locked"]
    )
    terr_pct = (await get_tribe_territory_bonuses(session, db_user.tribe_id))["income"]
    tech_pct = (await get_tribe_tech_bonuses(session, db_user.tribe_id))["income"]
    rank = get_military_rank(db_user.xp)
    bp_pct = (
        await get_setting_int(session, "battlepass_hourly_bonus_percent", 20)
        if is_battlepass_active(db_user)
        else 0
    )
    total_pct = terr_pct + tech_pct + rank["income_bonus_pct"] + bp_pct

    return (
        f"🏦 <b>بانک و اقتصاد SALAM WAR</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 موجودی آزاد: <b>{db_user.salam_coin:,} SC</b>\n"
        f"🏦 سپرده بانکی فعال: <b>{summary['bank_locked']:,} SC</b>\n"
        f"📚 سرمایه کتاب‌کار سلام: <b>{summary['workbook_locked']:,} SC</b> "
        f"({summary['active_workbooks']} فعال)\n"
        f"💎 کل دارایی شما: <b>{total_assets:,} SC</b>\n"
        f"📈 بونوس فعال درآمد شما: <b>+{total_pct}%</b> "
        f"(قلمرو {terr_pct}% | فناوری {tech_pct}% | درجه {rank['income_bonus_pct']}%"
        + (f" | VIP {bp_pct}%" if bp_pct > 0 else "")
        + ")\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏰 خزانه قبیله {db_user.tribe.name}: <b>{db_user.tribe.treasury:,} SC</b>\n\n"
        f"بخش مورد نظر را انتخاب کنید:"
    )


@router.callback_query(F.data == "menu:economy")
async def cb_economy_menu(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    await state.clear()
    text = await _render_economy_hub(session, db_user)
    try:
        await callback.message.edit_text(text, reply_markup=_economy_v2_keyboard())
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=_economy_v2_keyboard())
    await callback.answer()


# ────────────────── درآمد ساعتی ──────────────────
@router.callback_query(F.data == "eco:hourly")
async def cb_hourly_income(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    try:
        res = await claim_hourly_income(session, db_user.id)
    except EconomyError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await session.refresh(db_user)
    bonus_line = (
        f" + بونوس‌ها ({res['total_bonus_pct']}%): {res['pct_bonus']:,}"
        if res["pct_bonus"] > 0
        else ""
    )
    ev_line = f" ×{res['event_mult']:g} رویداد!" if res["event_mult"] > 1.0 else ""
    await callback.answer(
        f"✅ +{res['total']:,} SC (+{res['xp_gain']} XP) دریافت شد!\n"
        f"پایه: {res['base']:,} + کتاب‌کار: {res['bonus']:,}{bonus_line}{ev_line}",
        show_alert=True,
    )
    text = await _render_economy_hub(session, db_user)
    try:
        await callback.message.edit_text(text, reply_markup=_economy_v2_keyboard())
    except TelegramBadRequest:
        pass


# ────────────────── استریک ۷ روزه ──────────────────
@router.callback_query(F.data == "eco:streak")
async def cb_streak_menu(
    callback: CallbackQuery,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    info = get_streak_status(db_user)
    lines = [
        f"🔥 <b>جایزه حضور متوالی ۷ روزه (Streak)</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📅 استریک فعلی شما: <b>{info['current_streak']} روز</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    ]
    for day, (coins, xp, eq_code) in info["rewards"].items():
        eq_txt = " + ✈️ جنگنده F-14 رایگان!" if eq_code else ""
        if day <= info["current_streak"] and info["already_claimed"]:
            mark = "✅"
        elif day < info["next_day"]:
            mark = "✅"
        elif day == info["next_day"] and not info["already_claimed"]:
            mark = "🎁 [آماده]"
        else:
            mark = "🔒"
        lines.append(f"{mark} <b>روز {day}:</b> {coins:,} SC + {xp} XP{eq_txt}")

    rows = []
    if not info["already_claimed"]:
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"🎁 دریافت جایزه روز {info['next_day']}",
                    callback_data="eco:streak_claim",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="🔙 بازگشت به اقتصاد", callback_data="menu:economy")])
    rows.append([InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main")])

    try:
        await callback.message.edit_text(
            "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
        )
    except TelegramBadRequest:
        await callback.message.answer(
            "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
        )
    await callback.answer()


@router.callback_query(F.data == "eco:streak_claim")
async def cb_streak_claim(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return
    try:
        res = await claim_daily_streak(session, db_user.id)
    except ProgressionError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await session.refresh(db_user)
    eq_msg = f"\n✈️ هدیه ویژه روز ۷: ۱ فروند {res['equip_name']} به انبارت اضافه شد!" if res["equip_name"] else ""
    await callback.answer(
        f"🔥 جایزه روز {res['day']} دریافت شد!\n+{res['coins']:,} SC و +{res['xp']} XP{eq_msg}",
        show_alert=True,
    )
    await cb_streak_menu(callback, db_user)


# ────────────────── لینک دعوت دوستان (Referral) ──────────────────
@router.callback_query(F.data == "eco:referral")
async def cb_referral_menu(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None:
        return

    me = await bot.get_me()
    ref_link = f"https://t.me/{me.username}?start=ref_{db_user.telegram_id}"
    count = await get_referral_count(session, db_user.id)
    inviter_r = await get_setting_int(session, "referral_reward_inviter", 800)
    invitee_r = await get_setting_int(session, "referral_reward_invitee", 500)

    text = (
        f"🤝 <b>دعوت دوستان به SALAM WAR</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"هم‌کلاسی‌ها و دوستانت رو با لینک اختصاصی خودت به بازی دعوت کن تا قبیله‌ت قوی‌تر بشه!\n\n"
        f"🎁 پاداش تو برای هر دعوت موفق: <b>+{inviter_r:,} SC</b> و <b>+100 XP</b>\n"
        f"🎉 هدیه اضافه برای دوستت: <b>+{invitee_r:,} SC</b> و <b>+50 XP</b>\n"
        f"👥 تعداد دعوت‌های موفق تو تا الان: <b>{count:,} نفر</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔗 لینک اختصاصی تو (برای کپی لمس کن):\n"
        f"<code>{ref_link}</code>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔙 بازگشت به اقتصاد", callback_data="menu:economy")],
            [InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main")],
        ]
    )
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=kb)
    await callback.answer()


# ────────────────── انتقال سکه (P2P) ──────────────────
@router.callback_query(F.data == "eco:transfer_start")
async def cb_transfer_start(
    callback: CallbackQuery,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    await state.set_state(TransferFSM.waiting_target)
    text = (
        f"📤 <b>انتقال Salam Coin</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 موجودی آزاد شما: <b>{db_user.salam_coin:,} SC</b>\n\n"
        f"لطفاً <b>آیدی عددی</b> یا <b>یوزرنیم</b> (مثلاً <code>@username</code>) گیرنده را ارسال کنید:"
    )
    try:
        await callback.message.edit_text(
            text, reply_markup=get_cancel_fsm_keyboard("menu:economy")
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.message(TransferFSM.waiting_target)
async def msg_transfer_target(
    message: Message,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None or not message.text:
        return

    target = await find_user_by_identifier(session, message.text)
    if not target:
        await message.answer(
            "❌ کاربری با این شناسه در بازی پیدا نشد. دوباره آیدی عددی یا یوزرنیم را بفرستید:",
            reply_markup=get_cancel_fsm_keyboard("menu:economy"),
        )
        return

    if target.id == db_user.id:
        await message.answer(
            "❌ نمی‌توانید به خودتان سکه بفرستید. گیرنده دیگری وارد کنید:",
            reply_markup=get_cancel_fsm_keyboard("menu:economy"),
        )
        return

    fee_pct = await get_setting_float(session, "transfer_fee_percent", 2.0)
    min_amt = await get_setting_int(session, "transfer_min_amount", 50)

    await state.update_data(
        target_id=target.id,
        target_name=target.full_name,
        target_tribe=target.tribe.name,
        target_tg_id=target.telegram_id,
    )
    await state.set_state(TransferFSM.waiting_amount)

    await message.answer(
        f"👤 گیرنده: <b>{html.escape(target.full_name)}</b> ({target.tribe.name})\n"
        f"💰 موجودی شما: <b>{db_user.salam_coin:,} SC</b>\n"
        f"ℹ️ کارمزد انتقال: <b>{fee_pct}%</b> | حداقل مبلغ: <b>{min_amt:,} SC</b>\n\n"
        f"مبلغ مورد نظر برای انتقال را به عدد وارد کنید:",
        reply_markup=get_cancel_fsm_keyboard("menu:economy"),
    )


@router.message(TransferFSM.waiting_amount)
async def msg_transfer_amount(
    message: Message,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None or not message.text:
        return

    raw = message.text.strip().replace(",", "").replace(" ", "")
    if not raw.isdigit():
        await message.answer(
            "❌ لطفاً یک عدد صحیح معتبر وارد کنید:",
            reply_markup=get_cancel_fsm_keyboard("menu:economy"),
        )
        return

    amount = int(raw)
    min_amt = await get_setting_int(session, "transfer_min_amount", 50)
    if amount < min_amt:
        await message.answer(
            f"❌ حداقل مبلغ انتقال <b>{min_amt:,} SC</b> است.",
            reply_markup=get_cancel_fsm_keyboard("menu:economy"),
        )
        return

    fee_pct = await get_setting_float(session, "transfer_fee_percent", 2.0)
    fee = max(1, int(amount * fee_pct / 100)) if fee_pct > 0 else 0
    total = amount + fee

    if db_user.salam_coin < total:
        await message.answer(
            f"❌ موجودی شما کافی نیست.\nمبلغ کل با کارمزد ({fee:,} SC): <b>{total:,} SC</b>",
            reply_markup=get_cancel_fsm_keyboard("menu:economy"),
        )
        return

    data = await state.get_data()
    idem_key = new_idempotency_key(f"p2p:{db_user.id}")
    await state.update_data(amount=amount, idempotency_key=idem_key)
    await state.set_state(TransferFSM.confirming)

    await message.answer(
        f"📝 <b>تأیید نهایی انتقال سکه</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 گیرنده: <b>{html.escape(data['target_name'])}</b> ({data['target_tribe']})\n"
        f"💵 مبلغ دریافتی گیرنده: <b>{amount:,} SC</b>\n"
        f"🧾 کارمزد سیستم: <b>{fee:,} SC</b>\n"
        f"📉 کل کسر از حساب شما: <b>{total:,} SC</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"آیا انتقال انجام شود؟",
        reply_markup=get_transfer_confirm_keyboard(),
    )


@router.callback_query(TransferFSM.confirming, F.data == "eco:transfer_confirm")
async def cb_transfer_confirm(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
    bot: Bot,
) -> None:
    if db_user is None:
        return

    data = await state.get_data()
    await state.clear()

    try:
        res = await transfer_coins(
            session=session,
            sender_user_id=db_user.id,
            receiver_user_id=data["target_id"],
            amount=data["amount"],
            idempotency_key=data["idempotency_key"],
        )
    except EconomyError as err:
        await callback.answer(str(err), show_alert=True)
        return

    try:
        await bot.send_message(
            res["receiver_tg_id"],
            f"📥 <b>واریز Salam Coin</b>\n"
            f"مبلغ <b>{res['amount']:,} SC</b> از طرف <b>{html.escape(db_user.full_name)}</b> "
            f"({db_user.tribe.name}) به کیف پول شما واریز شد.",
        )
    except Exception:
        pass

    await callback.message.edit_text(
        f"✅ <b>انتقال با موفقیت انجام شد!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 گیرنده: <b>{html.escape(res['receiver_name'])}</b>\n"
        f"💵 مبلغ ارسالی: <b>{res['amount']:,} SC</b>\n"
        f"🧾 کارمزد: <b>{res['fee']:,} SC</b>\n"
        f"💰 موجودی جدید شما: <b>{res['sender_balance']:,} SC</b>",
        reply_markup=_economy_v2_keyboard(),
    )
    await callback.answer("✅ انتقال انجام شد!")


# ────────────────── کمک به خزانه قبیله ──────────────────
@router.callback_query(F.data == "eco:treasury_start")
async def cb_treasury_start(
    callback: CallbackQuery,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None:
        return

    await state.set_state(TreasuryFSM.waiting_amount)
    await callback.message.edit_text(
        f"🏰 <b>کمک به خزانه قبیله {db_user.tribe.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏦 موجودی فعلی خزانه: <b>{db_user.tribe.treasury:,} SC</b>\n"
        f"💰 موجودی آزاد شما: <b>{db_user.salam_coin:,} SC</b>\n\n"
        f"مبلغ واریز به خزانه را وارد کنید (حداقل ۱۰۰ SC):\n"
        f"<i>به ازای هر ۵۰۰ سکه، ۱ امتیاز اقتصادی به قبیله + XP نظامی دریافت می‌کنید.</i>",
        reply_markup=get_cancel_fsm_keyboard("menu:economy"),
    )
    await callback.answer()


@router.message(TreasuryFSM.waiting_amount)
async def msg_treasury_amount(
    message: Message,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None or not message.text:
        return

    raw = message.text.strip().replace(",", "").replace(" ", "")
    if not raw.isdigit():
        await message.answer(
            "❌ لطفاً یک عدد صحیح وارد کنید:",
            reply_markup=get_cancel_fsm_keyboard("menu:economy"),
        )
        return

    amount = int(raw)
    await state.clear()
    try:
        res = await donate_to_treasury(
            session=session,
            user_id=db_user.id,
            amount=amount,
            idempotency_key=new_idempotency_key(f"treasury:{db_user.id}"),
        )
    except EconomyError as err:
        await message.answer(f"❌ {err}", reply_markup=_economy_v2_keyboard())
        return

    await message.answer(
        f"✅ <b>واریز به خزانه قبیله انجام شد!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏰 قبیله: <b>{res['tribe_name']}</b>\n"
        f"💵 مبلغ واریزی: <b>{res['amount']:,} SC</b>\n"
        f"⭐ امتیاز قبیله: <b>+{res['score_gain']:,}</b> | 🎖 XP: <b>+{res['xp_gain']}</b>\n"
        f"🏦 موجودی جدید خزانه: <b>{res['tribe_treasury']:,} SC</b>\n"
        f"💰 موجودی باقی‌مانده شما: <b>{res['user_balance']:,} SC</b>",
        reply_markup=_economy_v2_keyboard(),
    )


# ────────────────── بانک و سپرده‌گذاری ──────────────────
@router.callback_query(F.data == "bank:menu")
async def cb_bank_menu(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None:
        return

    await state.clear()
    r7 = await get_setting_float(session, "bank_rate_7d", 3.0)
    r14 = await get_setting_float(session, "bank_rate_14d", 4.0)
    r30 = await get_setting_float(session, "bank_rate_30d", 5.0)
    min_dep = await get_setting_int(session, "bank_min_deposit", 500)
    pen = await get_setting_float(session, "bank_early_penalty_percent", 15.0)

    text = (
        f"🏦 <b>بانک مرکزی SALAM WAR</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 موجودی آزاد شما: <b>{db_user.salam_coin:,} SC</b>\n\n"
        f"📊 <b>طرح‌های سپرده‌گذاری (سود خودکار روزانه + اعلان):</b>\n"
        f"• سپرده ۷ روزه: <b>{r7}% روزانه</b>\n"
        f"• سپرده ۱۴ روزه: <b>{r14}% روزانه</b>\n"
        f"• سپرده ۳۰ روزه: <b>{r30}% روزانه</b>\n\n"
        f"ℹ️ حداقل سپرده: <b>{min_dep:,} SC</b>\n"
        f"⚠️ جریمه برداشت پیش از سررسید: <b>{pen}%</b>"
    )
    try:
        await callback.message.edit_text(text, reply_markup=get_bank_menu_keyboard())
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("bank:new:"))
async def cb_bank_new(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None:
        return

    days = int(callback.data.split(":")[2])
    min_dep = await get_setting_int(session, "bank_min_deposit", 500)

    await state.set_state(BankFSM.waiting_amount)
    await state.update_data(lock_days=days)

    await callback.message.edit_text(
        f"🏦 <b>ایجاد سپرده {days} روزه</b>\n"
        f"💰 موجودی آزاد شما: <b>{db_user.salam_coin:,} SC</b>\n"
        f"ℹ️ حداقل مبلغ: <b>{min_dep:,} SC</b>\n\n"
        f"مبلغ مورد نظر برای سپرده‌گذاری را به عدد ارسال کنید:",
        reply_markup=get_cancel_fsm_keyboard("bank:menu"),
    )
    await callback.answer()


@router.message(BankFSM.waiting_amount)
async def msg_bank_amount(
    message: Message,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None or not message.text:
        return

    raw = message.text.strip().replace(",", "").replace(" ", "")
    if not raw.isdigit():
        await message.answer(
            "❌ لطفاً یک عدد صحیح وارد کنید:",
            reply_markup=get_cancel_fsm_keyboard("bank:menu"),
        )
        return

    data = await state.get_data()
    days = data["lock_days"]
    await state.clear()

    try:
        res = await create_bank_deposit(
            session=session,
            user_id=db_user.id,
            amount=int(raw),
            lock_days=days,
            idempotency_key=new_idempotency_key(f"bank:{db_user.id}"),
        )
    except EconomyError as err:
        await message.answer(f"❌ {err}", reply_markup=get_bank_menu_keyboard())
        return

    await message.answer(
        f"✅ <b>سپرده بانکی #{res['deposit_id']} با موفقیت ثبت شد!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 اصل سپرده: <b>{res['principal']:,} SC</b>\n"
        f"⏳ مدت قفل: <b>{res['lock_days']} روز</b>\n"
        f"📈 سود روزانه خودکار: <b>{res['daily_profit']:,} SC ({res['daily_rate']}%)</b>\n"
        f"💰 موجودی آزاد باقی‌مانده: <b>{res['balance']:,} SC</b>",
        reply_markup=get_bank_menu_keyboard(),
    )


@router.callback_query(F.data == "bank:my")
async def cb_bank_my(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    deposits = list(
        (
            await session.execute(
                select(BankDeposit)
                .where(
                    BankDeposit.user_id == db_user.id,
                    BankDeposit.status == StakeStatus.ACTIVE.value,
                )
                .order_by(desc(BankDeposit.id))
            )
        ).scalars().all()
    )

    if not deposits:
        await callback.answer("شما هیچ سپرده بانکی فعالی ندارید.", show_alert=True)
        return

    now = utcnow()
    lines = ["📂 <b>سپرده‌های بانکی فعال شما</b>\n━━━━━━━━━━━━━━━━━━━━"]
    for d in deposits:
        matured = now >= ensure_utc(d.matures_at)
        status_tag = "🟢 سررسید شده (بدون جریمه)" if matured else "🟡 در حال سوددهی"
        lines.append(
            f"🔹 <b>سپرده #{d.id}</b> | {status_tag}\n"
            f"   💵 اصل: <b>{d.principal:,} SC</b> | سود روزانه: <b>{d.daily_rate_percent}%</b>\n"
            f"   💹 سود دریافتی تاکنون: <b>{d.total_profit_paid:,} SC</b>\n"
            f"   📅 سررسید: <code>{_jalali(d.matures_at)}</code>"
        )

    await callback.message.edit_text(
        "\n\n".join(lines),
        reply_markup=get_bank_deposits_keyboard(deposits),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("bank:withdraw_ask:"))
async def cb_bank_withdraw_ask(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    dep_id = int(callback.data.split(":")[2])
    dep = await session.get(BankDeposit, dep_id)
    if not dep or dep.user_id != db_user.id or dep.status != StakeStatus.ACTIVE.value:
        await callback.answer("سپرده فعال یافت نشد.", show_alert=True)
        return

    matured = utcnow() >= ensure_utc(dep.matures_at)
    if matured:
        warn = "🟢 دوره سپرده به پایان رسیده و <b>کل اصل سرمایه بدون جریمه</b> برمی‌گردد."
    else:
        pen = await get_setting_float(session, "bank_early_penalty_percent", 15.0)
        pen_amt = int(dep.principal * pen / 100)
        warn = (
            f"⚠️ هنوز به سررسید نرسیده‌اید! در صورت برداشت زودهنگام "
            f"<b>{pen}% ({pen_amt:,} SC)</b> جریمه کسر می‌شود."
        )

    await callback.message.edit_text(
        f"💵 <b>تأیید برداشت سپرده #{dep.id}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"اصل سپرده: <b>{dep.principal:,} SC</b>\n"
        f"{warn}\n\n"
        f"آیا مطمئن هستید؟",
        reply_markup=get_bank_withdraw_confirm_keyboard(dep.id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("bank:withdraw_do:"))
async def cb_bank_withdraw_do(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    dep_id = int(callback.data.split(":")[2])
    try:
        res = await withdraw_bank_deposit(session, db_user.id, dep_id)
    except EconomyError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await callback.message.edit_text(
        f"✅ <b>برداشت سپرده با موفقیت انجام شد!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 مبلغ واریزی به کیف پول: <b>{res['payout']:,} SC</b>\n"
        f"🧾 جریمه کسرشده: <b>{res['penalty']:,} SC</b>\n"
        f"💰 موجودی جدید شما: <b>{res['balance']:,} SC</b>",
        reply_markup=get_bank_menu_keyboard(),
    )
    await callback.answer("✅ برداشت انجام شد!")


# ────────────────── تاریخچه تراکنش‌ها ──────────────────
@router.callback_query(F.data.startswith("eco:history:"))
async def cb_history(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    page = max(1, int(callback.data.split(":")[2]))
    per_page = 8
    txs, total = await get_user_transactions(session, db_user.id, page, per_page)

    if total == 0:
        await callback.answer("هنوز هیچ تراکنشی برای شما ثبت نشده است.", show_alert=True)
        return

    total_pages = max(1, math.ceil(total / per_page))
    lines = [
        f"📜 <b>تاریخچه تراکنش‌ها</b> (کل: {total:,})\n━━━━━━━━━━━━━━━━━━━━"
    ]
    for tx in txs:
        label = TX_TYPE_LABELS.get(tx.tx_type, tx.tx_type)
        sign = "+" if tx.amount > 0 else ""
        lines.append(
            f"{label} | <b>{sign}{tx.amount:,} SC</b>\n"
            f"   └ {html.escape(tx.description)}\n"
            f"   └ 🕒 <code>{_jalali(tx.created_at)}</code> | مانده: <b>{tx.balance_after:,}</b>"
        )

    try:
        await callback.message.edit_text(
            "\n\n".join(lines),
            reply_markup=get_history_pagination_keyboard(page, total_pages),
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery) -> None:
    await callback.answer()