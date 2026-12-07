import html

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.keyboards.diplomacy import (
    get_active_relations_keyboard,
    get_coalitions_keyboard,
    get_diplomacy_hub_keyboard,
    get_diplomacy_tribes_keyboard,
    get_pending_relations_keyboard,
    get_relation_type_keyboard,
)
from bot.keyboards.inline import get_cancel_fsm_keyboard
from bot.services.diplomacy_service import (
    DiplomacyError,
    break_diplomacy_relation,
    create_coalition,
    invite_to_coalition,
    leave_coalition,
    respond_coalition_invite,
    respond_diplomacy_request,
    send_diplomacy_request,
    toggle_neutrality,
)
from bot.services.media_service import broadcast_news_to_channel, jalali_now_str
from db.models import (
    RELATION_LABELS,
    Coalition,
    CoalitionMember,
    DiplomacyHistory,
    DiplomacyRelation,
    RelationStatus,
    Tribe,
    TribeStatus,
    User,
    UserRole,
)

router = Router(name="diplomacy_router")


class CoalitionFSM(StatesGroup):
    waiting_name = State()


@router.callback_query(F.data == "menu:diplomacy")
async def cb_diplomacy_hub(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext | None = None,
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    if state is not None:
        await state.clear()
    tribe = await session.get(Tribe, db_user.tribe_id)

    pending_rels = int(
        (
            await session.execute(
                select(func.count(DiplomacyRelation.id)).where(
                    DiplomacyRelation.target_tribe_id == tribe.id,
                    DiplomacyRelation.status == RelationStatus.PENDING.value,
                )
            )
        ).scalar_one()
    )
    pending_cos = int(
        (
            await session.execute(
                select(func.count(CoalitionMember.id))
                .join(Coalition)
                .where(
                    CoalitionMember.tribe_id == tribe.id,
                    CoalitionMember.status == RelationStatus.PENDING.value,
                    Coalition.is_active.is_(True),
                )
            )
        ).scalar_one()
    )
    active_rels = int(
        (
            await session.execute(
                select(func.count(DiplomacyRelation.id)).where(
                    DiplomacyRelation.status == RelationStatus.ACTIVE.value,
                    or_(
                        DiplomacyRelation.tribe_a_id == tribe.id,
                        DiplomacyRelation.tribe_b_id == tribe.id,
                    ),
                )
            )
        ).scalar_one()
    )

    neutral_label = "🏳️ بی‌طرف" if tribe.is_neutral else "⚔️ فعال در معادلات"
    text = (
        f"🤝 <b>وزارت امور خارجه و دیپلماسی</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏰 قبیله: <b>{tribe.name}</b>\n"
        f"📌 موضع فعلی: <b>{neutral_label}</b>\n"
        f"📋 پیمان‌های فعال: <b>{active_rels}</b>\n"
        f"📥 درخواست‌های در انتظار: <b>{pending_rels + pending_cos}</b>\n"
        f"🗡️ سابقه نقض عهد (خیانت): <b>{tribe.betrayal_count}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"اتحادها امکان مشارکت در حملات گروهی مشترک را فراهم می‌کنند."
    )
    try:
        await callback.message.edit_text(
            text,
            reply_markup=get_diplomacy_hub_keyboard(
                pending_count=pending_rels + pending_cos,
                is_neutral=tribe.is_neutral,
            ),
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data == "dip:send_pick_tribe")
async def cb_dip_pick_tribe(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    tribes = list(
        (
            await session.execute(
                select(Tribe)
                .where(Tribe.status == TribeStatus.ACTIVE.value)
                .order_by(Tribe.id)
            )
        ).scalars().all()
    )
    await callback.message.edit_text(
        "📨 <b>ارسال پیشنهاد دیپلماتیک</b>\nقبیله مخاطب را انتخاب کنید:",
        reply_markup=get_diplomacy_tribes_keyboard(tribes, db_user.tribe_id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("dip:pick_rel:"))
async def cb_dip_pick_rel(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    target_id = int(callback.data.split(":")[2])
    target = await session.get(Tribe, target_id)
    if not target:
        await callback.answer("قبیله یافت نشد.", show_alert=True)
        return

    await callback.message.edit_text(
        f"🏛️ <b>ارسال پیشنهاد به قبیله {target.name}</b>\n\nنوع پیمان مورد نظر را انتخاب کنید:",
        reply_markup=get_relation_type_keyboard(target.id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("dip:send:"))
async def cb_dip_send(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
    bot: Bot,
) -> None:
    if db_user is None:
        return
    parts = callback.data.split(":")
    target_id = int(parts[2])
    rel_type = parts[3]

    try:
        res = await send_diplomacy_request(session, db_user, target_id, rel_type)
    except DiplomacyError as err:
        await callback.answer(str(err), show_alert=True)
        return

    lbl = RELATION_LABELS.get(rel_type, rel_type)
    notif_text = (
        f"📨 <b>درخواست دیپلماتیک جدید!</b>\n"
        f"قبیله <b>{res['initiator_name']}</b> پیشنهاد <b>{lbl}</b> برای قبیله شما ارسال کرده است.\n"
        f"از بخش «🤝 اتحاد و دیپلماسی > درخواست‌های در انتظار» پاسخ دهید."
    )
    for tg_id in res["notify_tg_ids"]:
        try:
            await bot.send_message(tg_id, notif_text)
        except Exception:
            pass

    await callback.answer(
        f"✅ پیشنهاد {lbl} برای {res['target_name']} ارسال شد!", show_alert=True
    )
    await cb_diplomacy_hub(callback, session, db_user, state)


@router.callback_query(F.data == "dip:pending")
async def cb_dip_pending(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    rels = list(
        (
            await session.execute(
                select(DiplomacyRelation)
                .options(selectinload(DiplomacyRelation.initiator_tribe))
                .where(
                    DiplomacyRelation.target_tribe_id == db_user.tribe_id,
                    DiplomacyRelation.status == RelationStatus.PENDING.value,
                )
                .order_by(desc(DiplomacyRelation.id))
            )
        ).scalars().all()
    )
    co_invites = list(
        (
            await session.execute(
                select(CoalitionMember)
                .join(Coalition)
                .options(selectinload(CoalitionMember.coalition))
                .where(
                    CoalitionMember.tribe_id == db_user.tribe_id,
                    CoalitionMember.status == RelationStatus.PENDING.value,
                    Coalition.is_active.is_(True),
                )
            )
        ).scalars().all()
    )

    if not rels and not co_invites:
        await callback.answer("هیچ درخواست دیپلماتیکی در انتظار پاسخ شما نیست.", show_alert=True)
        return

    await callback.message.edit_text(
        "📥 <b>درخواست‌های دیپلماتیک در انتظار پاسخ</b>\nگزینه قبول یا رد را انتخاب کنید:",
        reply_markup=get_pending_relations_keyboard(rels, co_invites),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("dip:resp:"))
async def cb_dip_resp(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None:
        return
    parts = callback.data.split(":")
    rel_id = int(parts[2])
    accept = parts[3] == "accept"

    try:
        res = await respond_diplomacy_request(session, db_user, rel_id, accept)
    except DiplomacyError as err:
        await callback.answer(str(err), show_alert=True)
        return

    if res["news_text"]:
        await broadcast_news_to_channel(bot, res["news_text"])

    await callback.answer(res["summary"], show_alert=True)
    await cb_dip_pending(callback, session, db_user)


@router.callback_query(F.data == "dip:active")
async def cb_dip_active(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    rels = list(
        (
            await session.execute(
                select(DiplomacyRelation)
                .options(
                    selectinload(DiplomacyRelation.initiator_tribe),
                    selectinload(DiplomacyRelation.target_tribe),
                )
                .where(
                    DiplomacyRelation.status == RelationStatus.ACTIVE.value,
                    or_(
                        DiplomacyRelation.tribe_a_id == db_user.tribe_id,
                        DiplomacyRelation.tribe_b_id == db_user.tribe_id,
                    ),
                )
                .order_by(desc(DiplomacyRelation.id))
            )
        ).scalars().all()
    )

    if not rels:
        await callback.answer("قبیله شما در حال حاضر هیچ پیمان فعالی ندارد.", show_alert=True)
        return

    lines = ["📋 <b>پیمان‌های فعال قبیله شما</b>\n━━━━━━━━━━━━━━━━━━━━"]
    for r in rels:
        other = r.target_tribe if r.initiator_tribe_id == db_user.tribe_id else r.initiator_tribe
        lbl = RELATION_LABELS.get(r.rel_type, r.rel_type)
        exp = f" | انقضا: {jalali_now_str(r.expires_at)}" if r.expires_at else " | دائم"
        lines.append(f"• {lbl} با <b>{other.name}</b>{exp}")
    lines.append("\n⚠️ <i>شکستن یک‌طرفه اتحاد یا پیمان عدم تعرض به عنوان «خیانت» ثبت می‌شود.</i>")

    await callback.message.edit_text(
        "\n".join(lines),
        reply_markup=get_active_relations_keyboard(rels, db_user.tribe_id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("dip:break:"))
async def cb_dip_break(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None:
        return
    rel_id = int(callback.data.split(":")[2])
    try:
        res = await break_diplomacy_relation(session, db_user, rel_id)
    except DiplomacyError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await broadcast_news_to_channel(bot, res["news_text"])
    await callback.answer(res["summary"], show_alert=True)
    await cb_dip_active(callback, session, db_user)


@router.callback_query(F.data == "dip:toggle_neutral")
async def cb_dip_neutral(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
    bot: Bot,
) -> None:
    if db_user is None:
        return
    try:
        res = await toggle_neutrality(session, db_user)
    except DiplomacyError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await broadcast_news_to_channel(bot, res["news_text"])
    await callback.answer(res["summary"], show_alert=True)
    await cb_diplomacy_hub(callback, session, db_user, state)


@router.callback_query(F.data == "dip:history")
async def cb_dip_history(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    rows = list(
        (
            await session.execute(
                select(DiplomacyHistory)
                .order_by(desc(DiplomacyHistory.created_at))
                .limit(12)
            )
        ).scalars().all()
    )

    if not rows:
        await callback.answer("هنوز هیچ رویداد دیپلماتیکی ثبت نشده است.", show_alert=True)
        return

    lines = ["📜 <b>تاریخچه اخیر روابط سیاسی و خیانت‌ها</b>\n━━━━━━━━━━━━━━━━━━━━"]
    for h in rows:
        tag = "🗡️ [خیانت] " if h.is_betrayal else "• "
        lines.append(f"{tag}{html.escape(h.summary)}\n   └ <code>{jalali_now_str(h.created_at)}</code>")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔙 بازگشت به دیپلماسی", callback_data="menu:diplomacy")]
        ]
    )
    await callback.message.edit_text("\n\n".join(lines), reply_markup=kb)
    await callback.answer()


# ════════════════════ ائتلاف چندقبیله‌ای ════════════════════

@router.callback_query(F.data == "dip:coalitions")
async def cb_dip_coalitions(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    active_cos = list(
        (
            await session.execute(
                select(Coalition)
                .options(
                    selectinload(Coalition.leader_tribe),
                    selectinload(Coalition.members).selectinload(CoalitionMember.tribe),
                )
                .where(Coalition.is_active.is_(True))
                .order_by(desc(Coalition.id))
            )
        ).scalars().all()
    )

    in_co = False
    is_leader = False
    lines = ["🌐 <b>ائتلاف‌های چندقبیله‌ای فعال SALAM WAR</b>\n━━━━━━━━━━━━━━━━━━━━"]
    if not active_cos:
        lines.append("هنوز هیچ ائتلاف فعالی تشکیل نشده است.")
    else:
        for co in active_cos:
            active_members = [
                m for m in co.members if m.status == RelationStatus.ACTIVE.value
            ]
            member_names = "، ".join(m.tribe.name for m in active_members)
            if any(m.tribe_id == db_user.tribe_id for m in active_members):
                in_co = True
            if co.leader_tribe_id == db_user.tribe_id:
                is_leader = True
            lines.append(
                f"🔹 <b>{html.escape(co.name)}</b> (رهبر: {co.leader_tribe.name})\n"
                f"   └ اعضا ({len(active_members)}): {member_names}"
            )

    await callback.message.edit_text(
        "\n\n".join(lines),
        reply_markup=get_coalitions_keyboard(in_co, is_leader),
    )
    await callback.answer()


@router.callback_query(F.data == "dip:co_create")
async def cb_co_create(
    callback: CallbackQuery, db_user: User | None, state: FSMContext
) -> None:
    if db_user is None:
        return
    await state.set_state(CoalitionFSM.waiting_name)
    await callback.message.edit_text(
        "🌐 <b>تأسیس ائتلاف چندقبیله‌ای جدید</b>\n\nنام دلخواه ائتلاف را ارسال کنید (۳ تا ۵۰ کاراکتر):",
        reply_markup=get_cancel_fsm_keyboard("dip:coalitions"),
    )
    await callback.answer()


@router.message(CoalitionFSM.waiting_name)
async def msg_co_name(
    message: Message,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
    bot: Bot,
) -> None:
    if db_user is None or not message.text:
        return
    await state.clear()
    try:
        res = await create_coalition(session, db_user, message.text)
    except DiplomacyError as err:
        await message.answer(f"❌ {err}")
        return

    await broadcast_news_to_channel(bot, res["news_text"])
    await message.answer(
        f"✅ {res['summary']}",
        reply_markup=get_coalitions_keyboard(in_coalition=True, is_leader=True),
    )


@router.callback_query(F.data == "dip:co_invite_pick")
async def cb_co_invite_pick(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    tribes = list(
        (
            await session.execute(
                select(Tribe)
                .where(Tribe.status == TribeStatus.ACTIVE.value)
                .order_by(Tribe.id)
            )
        ).scalars().all()
    )
    await callback.message.edit_text(
        "📨 قبیله مورد نظر برای دعوت به ائتلاف را انتخاب کنید:",
        reply_markup=get_diplomacy_tribes_keyboard(
            tribes, db_user.tribe_id, prefix="dip:co_inv"
        ),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("dip:co_inv:"))
async def cb_co_inv_send(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None:
        return
    target_id = int(callback.data.split(":")[2])
    try:
        res = await invite_to_coalition(session, db_user, target_id)
    except DiplomacyError as err:
        await callback.answer(str(err), show_alert=True)
        return

    # ارسال اعلان دعوت به فرمانده/معاون‌های قبیله هدف
    leaders = list(
        (
            await session.execute(
                select(User.telegram_id).where(
                    User.tribe_id == target_id,
                    User.role.in_([UserRole.COMMANDER.value, UserRole.DEPUTY.value]),
                    User.is_banned.is_(False),
                )
            )
        ).scalars().all()
    )
    if not leaders:
        leaders = list(
            (
                await session.execute(
                    select(User.telegram_id)
                    .where(User.tribe_id == target_id, User.is_banned.is_(False))
                    .order_by(desc(User.last_active_at))
                    .limit(5)
                )
            ).scalars().all()
        )
    notif = (
        f"🌐 <b>دعوت‌نامه عضویت در ائتلاف!</b>\n"
        f"قبیله <b>{db_user.tribe.name}</b> قبیله شما را به ائتلاف <b>«{html.escape(res['coalition_name'])}»</b> دعوت کرده است.\n"
        f"از بخش «🤝 اتحاد و دیپلماسی > درخواست‌های در انتظار» پاسخ دهید."
    )
    for tg_id in leaders:
        try:
            await bot.send_message(tg_id, notif)
        except Exception:
            pass

    await callback.answer(
        f"✅ دعوت‌نامه عضویت در «{res['coalition_name']}» برای {res['target_name']} ارسال شد!",
        show_alert=True,
    )
    await cb_dip_coalitions(callback, session, db_user)


@router.callback_query(F.data.startswith("dip:co_resp:"))
async def cb_co_resp(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None:
        return
    parts = callback.data.split(":")
    cm_id = int(parts[2])
    accept = parts[3] == "accept"
    try:
        res = await respond_coalition_invite(session, db_user, cm_id, accept)
    except DiplomacyError as err:
        await callback.answer(str(err), show_alert=True)
        return

    if res["news_text"]:
        await broadcast_news_to_channel(bot, res["news_text"])
    await callback.answer(res["summary"], show_alert=True)
    await cb_dip_pending(callback, session, db_user)


@router.callback_query(F.data == "dip:co_leave")
async def cb_co_leave(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    try:
        res = await leave_coalition(session, db_user)
    except DiplomacyError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await callback.answer(res["summary"], show_alert=True)
    await cb_dip_coalitions(callback, session, db_user)