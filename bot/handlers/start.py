import html

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.keyboards.main_menu import (
    get_main_menu_keyboard,
    get_tribe_confirm_keyboard,
    get_tribes_keyboard,
)
from bot.services.progression_service import (
    apply_referral_bonus,
    get_military_rank,
    is_battlepass_active,
)
from db.models import ROLE_LABELS, Tribe, User, UserRole

router = Router(name="start_router")

ROLE_ICONS: dict[str, str] = {
    UserRole.COMMANDER.value: "👑",
    UserRole.DEPUTY.value: "🎖",
    UserRole.MEMBER.value: "🪖",
}


def build_main_menu_text(user: User) -> str:
    safe_name = html.escape(user.full_name)
    role_icon = ROLE_ICONS.get(user.role, "🪖")
    role_label = ROLE_LABELS.get(user.role, "سرباز رسمی")
    rank = get_military_rank(user.xp)
    vip_tag = " 👑 <b>[VIP]</b>" if is_battlepass_active(user) else ""
    medal_tag = f" {user.medal_badge}" if user.medal_badge else ""

    return (
        f"⚔️ <b>به SALAM WAR V2 خوش آمدید!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 بازیکن: <b>{safe_name}</b>{medal_tag}{vip_tag}\n"
        f"{rank['icon']} درجه نظامی: <b>{rank['title']}</b> (XP: {user.xp:,})\n"
        f"{role_icon} سمت: <b>{role_label}</b> | 🏰 <b>{user.tribe.name}</b>\n"
        f"💰 موجودی: <b>{user.salam_coin:,} Salam Coin</b> | 🔥 استریک: <b>{user.streak_days} روز</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"از منوی زیر بخش مورد نظر را انتخاب کنید:"
    )


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    parts = (message.text or "").split(maxsplit=1)
    payload = parts[1].strip() if len(parts) == 2 else ""

    if db_user is not None:
        if payload.startswith("stmt_"):
            raw_id = payload.replace("stmt_", "")
            if raw_id.isdigit():
                from bot.keyboards.media import get_statement_detail_keyboard
                from bot.services.media_service import (
                    format_statement_card,
                    get_statement_with_stats,
                )

                stmt, counts, c_count = await get_statement_with_stats(
                    session, int(raw_id)
                )
                if stmt:
                    await message.answer(
                        format_statement_card(stmt, counts, c_count),
                        reply_markup=get_statement_detail_keyboard(
                            stmt.id, counts, c_count
                        ),
                    )
                    return

        is_admin = message.from_user.id in settings.admin_ids_list
        await message.answer(
            build_main_menu_text(db_user),
            reply_markup=get_main_menu_keyboard(
                is_admin=is_admin, user_role=db_user.role
            ),
        )
        return

    # ذخیره معرف در صورت ورود با لینک دعوت (ref_<telegram_id>)
    if payload.startswith("ref_"):
        raw_ref = payload.replace("ref_", "")
        if raw_ref.isdigit() and int(raw_ref) != message.from_user.id:
            await state.update_data(pending_ref_tg_id=int(raw_ref))

    tribes_result = await session.execute(select(Tribe).order_by(Tribe.id))
    tribes = list(tribes_result.scalars().all())

    welcome_text = (
        "🔥 <b>به نبرد بزرگ SALAM WAR V2 خوش آمدید!</b>\n\n"
        "رقابت استراتژیک میان <b>۱۵ قبیله مدارس سلام</b> آغاز شده است.\n"
        "برای ورود به بازی، قبیله خود را از فهرست زیر انتخاب کنید:\n\n"
        "⚠️ <i>توجه: پس از تأیید نهایی، قبیله شما قفل می‌شود و امکان تغییر آن وجود نخواهد داشت.</i>"
    )
    await message.answer(welcome_text, reply_markup=get_tribes_keyboard(tribes))


@router.callback_query(F.data == "tribe_back")
async def cb_tribe_back(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is not None:
        await callback.answer("شما قبلاً عضو یک قبیله شده‌اید!", show_alert=True)
        return

    tribes_result = await session.execute(select(Tribe).order_by(Tribe.id))
    tribes = list(tribes_result.scalars().all())

    text = (
        "🏰 <b>انتخاب قبیله</b>\n\n"
        "قبیله مورد نظر خود را از میان ۱۵ قبیله رسمی انتخاب کنید:"
    )
    try:
        await callback.message.edit_text(text, reply_markup=get_tribes_keyboard(tribes))
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("tribe_pick:"))
async def cb_tribe_pick(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is not None:
        await callback.answer("شما قبلاً عضو یک قبیله شده‌اید!", show_alert=True)
        return

    tribe_id = int(callback.data.split(":")[1])
    tribe = await session.get(Tribe, tribe_id)
    if not tribe:
        await callback.answer("قبیله مورد نظر یافت نشد.", show_alert=True)
        return

    members_count_res = await session.execute(
        select(func.count(User.id)).where(User.tribe_id == tribe.id)
    )
    members_count = members_count_res.scalar_one()

    text = (
        f"🏰 <b>قبیله {tribe.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🎨 رنگ قلمرو: <b>{tribe.color_name}</b>\n"
        f"👥 تعداد اعضای فعلی: <b>{members_count:,} نفر</b>\n"
        f"🏆 امتیاز کل: <b>{tribe.total_score:,}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"⚠️ آیا از عضویت قطعی در قبیله <b>{tribe.name}</b> مطمئن هستید؟\n"
        f"<i>پس از تأیید، قبیله شما قفل می‌شود.</i>"
    )
    try:
        await callback.message.edit_text(
            text, reply_markup=get_tribe_confirm_keyboard(tribe.id)
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("tribe_join:"))
async def cb_tribe_join(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
    bot: Bot,
) -> None:
    if db_user is not None:
        await callback.answer("شما قبلاً ثبت‌نام کرده‌اید!", show_alert=True)
        return

    tribe_id = int(callback.data.split(":")[1])
    tribe = await session.get(Tribe, tribe_id)
    if not tribe:
        await callback.answer("قبیله یافت نشد.", show_alert=True)
        return

    existing = await session.execute(
        select(User).where(User.telegram_id == callback.from_user.id)
    )
    if existing.scalar_one_or_none() is not None:
        await callback.answer("شما قبلاً ثبت‌نام کرده‌اید!", show_alert=True)
        return

    fsm_data = await state.get_data()
    pending_ref = fsm_data.get("pending_ref_tg_id")
    await state.clear()

    new_user = User(
        telegram_id=callback.from_user.id,
        username=callback.from_user.username,
        full_name=callback.from_user.full_name,
        tribe_id=tribe.id,
        role=UserRole.MEMBER.value,
        salam_coin=settings.STARTING_COINS,
    )
    session.add(new_user)
    await session.flush()

    ref_info = None
    if pending_ref:
        ref_info = await apply_referral_bonus(session, new_user, int(pending_ref))

    await session.commit()

    if ref_info and ref_info["inviter_reward"] > 0:
        try:
            await bot.send_message(
                ref_info["inviter_tg_id"],
                f"🤝 <b>دعوت موفق!</b>\n"
                f"<b>{html.escape(new_user.full_name)}</b> با لینک دعوت تو وارد SALAM WAR شد!\n"
                f"🎁 پاداش واریزی برای تو: <b>+{ref_info['inviter_reward']:,} SC</b> و <b>+100 XP</b>",
            )
        except Exception:
            pass

    new_user.tribe = tribe
    is_admin = callback.from_user.id in settings.admin_ids_list
    markup = get_main_menu_keyboard(is_admin=is_admin, user_role=new_user.role)

    ref_line = (
        f"🤝 هدیه لینک دعوت ({html.escape(ref_info['inviter_name'])}): "
        f"<b>+{ref_info['invitee_reward']:,} SC</b> و <b>+50 XP</b>\n"
        if ref_info and ref_info["invitee_reward"] > 0
        else ""
    )
    success_text = (
        f"🎉 <b>عضویت شما در قبیله {tribe.name} ثبت شد!</b>\n"
        f"🎁 هدیه شروع بازی: <b>{settings.STARTING_COINS:,} Salam Coin</b> به کیف پول شما واریز شد.\n"
        f"{ref_line}\n"
        + build_main_menu_text(new_user)
    )
    try:
        await callback.message.edit_text(success_text, reply_markup=markup)
    except TelegramBadRequest:
        await callback.message.answer(success_text, reply_markup=markup)
    await callback.answer("✅ خوش آمدید!")


@router.callback_query(F.data == "menu:main")
async def cb_main_menu(callback: CallbackQuery, db_user: User | None) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start قبیله خود را انتخاب کنید.", show_alert=True)
        return

    is_admin = callback.from_user.id in settings.admin_ids_list
    text = build_main_menu_text(db_user)
    markup = get_main_menu_keyboard(is_admin=is_admin, user_role=db_user.role)

    if callback.message.photo or not callback.message.text:
        try:
            await callback.message.delete()
        except TelegramBadRequest:
            pass
        await callback.message.answer(text, reply_markup=markup)
    else:
        try:
            await callback.message.edit_text(text, reply_markup=markup)
        except TelegramBadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                await callback.message.answer(text, reply_markup=markup)
    await callback.answer()


@router.callback_query(F.data == "force_join:check")
async def cb_force_join_check(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    try:
        await callback.message.delete()
    except TelegramBadRequest:
        pass

    if db_user is not None:
        is_admin = callback.from_user.id in settings.admin_ids_list
        await callback.message.answer(
            build_main_menu_text(db_user),
            reply_markup=get_main_menu_keyboard(
                is_admin=is_admin, user_role=db_user.role
            ),
        )
    else:
        tribes_result = await session.execute(select(Tribe).order_by(Tribe.id))
        tribes = list(tribes_result.scalars().all())
        welcome_text = (
            "🔥 <b>به نبرد بزرگ SALAM WAR V2 خوش آمدید!</b>\n\n"
            "رقابت استراتژیک میان <b>۱۵ قبیله مدارس سلام</b> آغاز شده است.\n"
            "برای ورود به بازی، قبیله خود را از فهرست زیر انتخاب کنید:\n\n"
            "⚠️ <i>توجه: پس از تأیید نهایی، قبیله شما قفل می‌شود و امکان تغییر آن وجود نخواهد داشت.</i>"
        )
        await callback.message.answer(
            welcome_text, reply_markup=get_tribes_keyboard(tribes)
        )

    await callback.answer("✅ عضویت شما تأیید شد!")


@router.callback_query(F.data.startswith("menu:soon:"))
async def cb_coming_soon(callback: CallbackQuery) -> None:
    feature_name = callback.data.split(":", 2)[2]
    await callback.answer(
        f"🚧 بخش «{feature_name}» در فاز بعدی فعال می‌شود.",
        show_alert=True,
    )