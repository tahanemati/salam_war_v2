import jdatetime
from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.keyboards.inline import (
    get_my_workbooks_keyboard,
    get_workbook_buy_confirm_keyboard,
    get_workbook_menu_keyboard,
    get_workbook_unstake_confirm_keyboard,
)
from bot.services.economy_service import (
    EconomyError,
    buy_workbook_stake,
    ensure_utc,
    get_setting_float,
    new_idempotency_key,
    unstake_workbook,
    utcnow,
)
from db.models import StakeStatus, User, WorkbookPlan, WorkbookStake

router = Router(name="workbook_router")


def _jalali(dt) -> str:
    jdt = jdatetime.datetime.fromgregorian(datetime=dt.replace(tzinfo=None))
    return jdt.strftime("%Y/%m/%d %H:%M")


@router.callback_query(F.data == "wb:menu")
async def cb_workbook_menu(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    plans = list(
        (
            await session.execute(
                select(WorkbookPlan)
                .where(WorkbookPlan.is_active.is_(True))
                .order_by(WorkbookPlan.price)
            )
        ).scalars().all()
    )

    lines = [
        f"📚 <b>سیستم کتاب‌کار سلام (Staking)</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"با خرید و فعال‌سازی کتاب‌کار سلام، علاوه بر دریافت <b>سود روزانه خودکار</b> و "
        f"افزایش درآمد ساعتی، <b>امتیاز فوری و روزانه</b> به قبیله <b>{db_user.tribe.name}</b> اضافه می‌کنید!\n\n"
        f"💰 موجودی آزاد شما: <b>{db_user.salam_coin:,} SC</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    ]
    for p in plans:
        lines.append(
            f"📗 <b>{p.title}</b>\n"
            f"   💵 قیمت: <b>{p.price:,} SC</b> | ⏳ دوره: <b>{p.lock_days} روز</b>\n"
            f"   📈 سود روزانه: <b>{p.daily_profit:,} SC</b>\n"
            f"   ⭐ امتیاز قبیله: <b>+{p.instant_tribe_score} فوری</b> و <b>+{p.daily_tribe_score} روزانه</b>"
        )

    try:
        await callback.message.edit_text(
            "\n\n".join(lines),
            reply_markup=get_workbook_menu_keyboard(plans),
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("wb:plan:"))
async def cb_workbook_plan_detail(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    plan_id = int(callback.data.split(":")[2])
    plan = await session.get(WorkbookPlan, plan_id)
    if not plan or not plan.is_active:
        await callback.answer("این کتاب‌کار در دسترس نیست.", show_alert=True)
        return

    total_profit = plan.daily_profit * plan.lock_days
    pen = await get_setting_float(session, "workbook_early_penalty_percent", 20.0)

    text = (
        f"📗 <b>جزئیات {plan.title}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 قیمت (سرمایه قفل‌شده): <b>{plan.price:,} SC</b>\n"
        f"⏳ مدت دوره: <b>{plan.lock_days} روز</b>\n"
        f"📈 سود روزانه خودکار: <b>{plan.daily_profit:,} SC</b>\n"
        f"💎 مجموع سود کل دوره: <b>{total_profit:,} SC</b>\n"
        f"⭐ امتیاز فوری برای {db_user.tribe.name}: <b>+{plan.instant_tribe_score}</b>\n"
        f"🌟 امتیاز روزانه قبیله: <b>+{plan.daily_tribe_score}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 موجودی آزاد شما: <b>{db_user.salam_coin:,} SC</b>\n"
        f"⚠️ جریمه لغو پیش از پایان دوره: <b>{pen}%</b>"
    )
    await callback.message.edit_text(
        text, reply_markup=get_workbook_buy_confirm_keyboard(plan.id)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("wb:buy:"))
async def cb_workbook_buy(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    plan_id = int(callback.data.split(":")[2])
    try:
        res = await buy_workbook_stake(
            session=session,
            user_id=db_user.id,
            plan_id=plan_id,
            idempotency_key=new_idempotency_key(f"wb_buy:{db_user.id}:{plan_id}"),
        )
    except EconomyError as err:
        await callback.answer(str(err), show_alert=True)
        return

    plans = list(
        (
            await session.execute(
                select(WorkbookPlan)
                .where(WorkbookPlan.is_active.is_(True))
                .order_by(WorkbookPlan.price)
            )
        ).scalars().all()
    )

    await callback.message.edit_text(
        f"🎉 <b>{res['plan_title']} با موفقیت خریداری و فعال شد!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🆔 شناسه کتاب‌کار: <code>#{res['stake_id']}</code>\n"
        f"📈 سود روزانه خودکار: <b>{res['daily_profit']:,} SC</b>\n"
        f"⭐ امتیاز فوری ثبت‌شده برای <b>{res['tribe_name']}</b>: <b>+{res['instant_score']}</b>\n"
        f"🌟 امتیاز روزانه قبیله: <b>+{res['daily_score']}</b>\n"
        f"💰 موجودی باقی‌مانده شما: <b>{res['balance']:,} SC</b>",
        reply_markup=get_workbook_menu_keyboard(plans),
    )
    await callback.answer("✅ کتاب‌کار فعال شد!")


@router.callback_query(F.data == "wb:my")
async def cb_my_workbooks(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    stakes = list(
        (
            await session.execute(
                select(WorkbookStake)
                .options(selectinload(WorkbookStake.plan))
                .where(
                    WorkbookStake.user_id == db_user.id,
                    WorkbookStake.status == StakeStatus.ACTIVE.value,
                )
                .order_by(desc(WorkbookStake.id))
            )
        ).scalars().all()
    )

    if not stakes:
        await callback.answer("شما هیچ کتاب‌کار سلام فعالی ندارید.", show_alert=True)
        return

    now = utcnow()
    lines = ["📚 <b>کتاب‌کارهای سلام فعال شما</b>\n━━━━━━━━━━━━━━━━━━━━"]
    for st in stakes:
        matured = now >= ensure_utc(st.matures_at)
        badge = "🟢 پایان‌یافته (آماده بازخرید بدون جریمه)" if matured else "🟡 فعال و در حال سوددهی"
        lines.append(
            f"📗 <b>#{st.id} — {st.plan.title}</b>\n"
            f"   وضعیت: {badge}\n"
            f"   💵 اصل سرمایه: <b>{st.principal:,} SC</b> | سود روزانه: <b>{st.daily_profit:,} SC</b>\n"
            f"   💹 سود واریزشده تاکنون: <b>{st.total_profit_paid:,} SC</b>\n"
            f"   📅 پایان دوره: <code>{_jalali(st.matures_at)}</code>"
        )

    await callback.message.edit_text(
        "\n\n".join(lines),
        reply_markup=get_my_workbooks_keyboard(stakes),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("wb:unstake_ask:"))
async def cb_workbook_unstake_ask(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    stake_id = int(callback.data.split(":")[2])
    st = (
        await session.execute(
            select(WorkbookStake)
            .options(selectinload(WorkbookStake.plan))
            .where(WorkbookStake.id == stake_id, WorkbookStake.user_id == db_user.id)
        )
    ).scalar_one_or_none()

    if not st or st.status != StakeStatus.ACTIVE.value:
        await callback.answer("این کتاب‌کار فعال نیست.", show_alert=True)
        return

    matured = utcnow() >= ensure_utc(st.matures_at)
    if matured:
        warn = "🟢 دوره این کتاب‌کار تمام شده و <b>۱۰۰٪ اصل سکه</b> به کیف پول شما برمی‌گردد."
    else:
        pen = await get_setting_float(session, "workbook_early_penalty_percent", 20.0)
        pen_amt = int(st.principal * pen / 100)
        warn = (
            f"⚠️ دوره کتاب‌کار هنوز تمام نشده است! در صورت لغو زودهنگام، "
            f"<b>{pen}% ({pen_amt:,} SC)</b> جریمه کسر می‌شود و سود روزانه آن متوقف خواهد شد."
        )

    await callback.message.edit_text(
        f"🔓 <b>تأیید بازخرید {st.plan.title} (#{st.id})</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"اصل سرمایه: <b>{st.principal:,} SC</b>\n"
        f"{warn}\n\n"
        f"آیا ادامه می‌دهید؟",
        reply_markup=get_workbook_unstake_confirm_keyboard(st.id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("wb:unstake_do:"))
async def cb_workbook_unstake_do(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    stake_id = int(callback.data.split(":")[2])
    try:
        res = await unstake_workbook(session, db_user.id, stake_id)
    except EconomyError as err:
        await callback.answer(str(err), show_alert=True)
        return

    plans = list(
        (
            await session.execute(
                select(WorkbookPlan)
                .where(WorkbookPlan.is_active.is_(True))
                .order_by(WorkbookPlan.price)
            )
        ).scalars().all()
    )

    await callback.message.edit_text(
        f"✅ <b>بازخرید {res['plan_title']} انجام شد!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 مبلغ واریزی به کیف پول: <b>{res['payout']:,} SC</b>\n"
        f"🧾 جریمه کسرشده: <b>{res['penalty']:,} SC</b>\n"
        f"💰 موجودی جدید شما: <b>{res['balance']:,} SC</b>",
        reply_markup=get_workbook_menu_keyboard(plans),
    )
    await callback.answer("✅ بازخرید انجام شد!")