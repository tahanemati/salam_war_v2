import html
import math

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.keyboards.inline import get_cancel_fsm_keyboard
from bot.keyboards.media import (
    get_filter_tribes_keyboard,
    get_media_hub_keyboard,
    get_statement_detail_keyboard,
    get_statement_target_keyboard,
    get_statement_types_keyboard,
    get_statements_list_keyboard,
)
from bot.services.media_service import (
    MediaError,
    add_statement_comment,
    can_user_issue_statement,
    create_statement,
    format_statement_card,
    get_statement_with_stats,
    jalali_now_str,
    list_news_events,
    list_statement_comments,
    list_statements,
    publish_statement_to_channel,
    toggle_statement_reaction,
)
from db.models import STATEMENT_TYPE_LABELS, Tribe, User

router = Router(name="media_router")


class StatementFSM(StatesGroup):
    waiting_body = State()


class CommentFSM(StatesGroup):
    waiting_comment = State()


@router.callback_query(F.data == "menu:media")
async def cb_media_hub(
    callback: CallbackQuery, db_user: User | None, state: FSMContext
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    await state.clear()
    text = (
        f"📰 <b>مرکز رسانه، اخبار و تریبون بیانیه‌ها</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"• صدور ۱۰ نوع بیانیه رسمی (سیاسی، نظامی، اعلام جنگ، صلح، تهدید و...)\n"
        f"• انتشار خودکار در کانال رسمی SALAM WAR\n"
        f"• ثبت واکنش و کامنت روی بیانیه‌های قبایل\n"
        f"• پیگیری اخبار زنده جنگ‌ها، اتحادها و سقوط قبایل\n\n"
        f"بخش مورد نظر را انتخاب کنید:"
    )
    try:
        await callback.message.edit_text(text, reply_markup=get_media_hub_keyboard())
    except TelegramBadRequest:
        pass
    await callback.answer()


# ════════════════════ صدور بیانیه رسمی ════════════════════

@router.callback_query(F.data == "med:new")
async def cb_med_new(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    if not await can_user_issue_statement(session, db_user):
        await callback.answer(
            "⛔ فقط فرمانده یا معاون قبیله مجاز به صدور بیانیه رسمی هستند.",
            show_alert=True,
        )
        return

    await callback.message.edit_text(
        "✍️ <b>صدور بیانیه رسمی جدید</b>\n\nابتدا نوع بیانیه را انتخاب کنید:",
        reply_markup=get_statement_types_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("med:type:"))
async def cb_med_type(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None:
        return
    stmt_type = callback.data.split(":")[2]
    await state.update_data(stmt_type=stmt_type)

    tribes = list((await session.execute(select(Tribe).order_by(Tribe.id))).scalars().all())
    lbl = STATEMENT_TYPE_LABELS.get(stmt_type, stmt_type)
    await callback.message.edit_text(
        f"📌 نوع بیانیه: <b>{lbl}</b>\n\nمخاطب این بیانیه را انتخاب کنید:",
        reply_markup=get_statement_target_keyboard(tribes, db_user.tribe_id),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("med:target:"))
async def cb_med_target(
    callback: CallbackQuery,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None:
        return
    target_id = int(callback.data.split(":")[2])
    await state.update_data(target_tribe_id=target_id if target_id > 0 else None)
    await state.set_state(StatementFSM.waiting_body)

    await callback.message.edit_text(
        "📝 <b>متن بیانیه رسمی را بنویسید و ارسال کنید:</b>\n"
        "<i>(حداقل ۱۰ و حداکثر ۷۰۰ کاراکتر — پس از ارسال به‌طور خودکار در ربات و کانال رسمی منتشر می‌شود.)</i>",
        reply_markup=get_cancel_fsm_keyboard("menu:media"),
    )
    await callback.answer()


@router.message(StatementFSM.waiting_body)
async def msg_statement_body(
    message: Message,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
    bot: Bot,
) -> None:
    if db_user is None or not message.text:
        return

    data = await state.get_data()
    stmt_type = data.get("stmt_type", "public_notice")
    target_id = data.get("target_tribe_id")
    await state.clear()

    try:
        stmt = await create_statement(
            session=session,
            user=db_user,
            statement_type=stmt_type,
            body=message.text,
            target_tribe_id=target_id,
        )
    except MediaError as err:
        await message.answer(f"❌ {err}", reply_markup=get_media_hub_keyboard())
        return

    await publish_statement_to_channel(bot, session, stmt)

    card = format_statement_card(stmt, {}, 0)
    await message.answer(
        f"✅ <b>بیانیه شما با موفقیت ثبت و منتشر شد!</b>\n\n{card}",
        reply_markup=get_statement_detail_keyboard(stmt.id, {}, 0),
    )


# ════════════════════ آرشیو، واکنش و کامنت ════════════════════

@router.callback_query(F.data.startswith("med:list:"))
async def cb_med_list(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    parts = callback.data.split(":")
    page = max(1, int(parts[2]))
    tribe_filter = int(parts[3])
    per_page = 6

    items, total = await list_statements(
        session,
        page=page,
        per_page=per_page,
        tribe_id=tribe_filter if tribe_filter > 0 else None,
    )
    if total == 0:
        await callback.answer("هنوز هیچ بیانیه‌ای در این بخش ثبت نشده است.", show_alert=True)
        return

    total_pages = max(1, math.ceil(total / per_page))
    lines = [f"📢 <b>آرشیو بیانیه‌های رسمی</b> (تعداد کل: {total})\n━━━━━━━━━━━━━━━━━━━━"]
    for s in items:
        lbl = STATEMENT_TYPE_LABELS.get(s.statement_type, "📰")
        preview = html.escape(s.body[:65] + ("..." if len(s.body) > 65 else ""))
        lines.append(f"🔹 <b>#{s.id} | {s.tribe.name}</b> ({lbl})\n   └ {preview}")

    try:
        await callback.message.edit_text(
            "\n\n".join(lines),
            reply_markup=get_statements_list_keyboard(items, page, total_pages, tribe_filter),
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data == "med:filter_tribes")
async def cb_med_filter_tribes(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    tribes = list((await session.execute(select(Tribe).order_by(Tribe.id))).scalars().all())
    await callback.message.edit_text(
        "🔍 قبیله مورد نظر برای مشاهده آرشیو بیانیه‌هایش را انتخاب کنید:",
        reply_markup=get_filter_tribes_keyboard(tribes),
    )
    await callback.answer()


async def _show_statement(
    callback: CallbackQuery, session: AsyncSession, stmt_id: int
) -> None:
    stmt, counts, c_count = await get_statement_with_stats(session, stmt_id)
    if not stmt:
        await callback.answer("این بیانیه یافت نشد یا حذف شده است.", show_alert=True)
        return

    card = format_statement_card(stmt, counts, c_count)
    try:
        await callback.message.edit_text(
            card,
            reply_markup=get_statement_detail_keyboard(stmt.id, counts, c_count),
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.startswith("med:view:"))
async def cb_med_view(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    stmt_id = int(callback.data.split(":")[2])
    await _show_statement(callback, session, stmt_id)
    await callback.answer()


@router.callback_query(F.data.startswith("med:react:"))
async def cb_med_react(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    parts = callback.data.split(":")
    stmt_id = int(parts[2])
    react_key = parts[3]

    try:
        msg = await toggle_statement_reaction(session, stmt_id, db_user.id, react_key)
    except MediaError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await callback.answer(msg, show_alert=False)
    await _show_statement(callback, session, stmt_id)


@router.callback_query(F.data.startswith("med:comments:"))
async def cb_med_comments(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    stmt_id = int(callback.data.split(":")[2])
    comments = await list_statement_comments(session, stmt_id)

    if not comments:
        await callback.answer("هنوز نظری برای این بیانیه ثبت نشده است.", show_alert=True)
        return

    lines = [f"💬 <b>نظرات ثبت‌شده روی بیانیه #{stmt_id}</b>\n━━━━━━━━━━━━━━━━━━━━"]
    for c in comments:
        uname = html.escape(c.user.full_name) if c.user else "کاربر"
        tname = c.user.tribe.name if c.user and c.user.tribe else ""
        lines.append(
            f"👤 <b>{uname}</b> ({tname}):\n"
            f"   {html.escape(c.body)}\n"
            f"   └ <code>{jalali_now_str(c.created_at)}</code>"
        )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✍️ ثبت نظر جدید", callback_data=f"med:comment_add:{stmt_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔙 بازگشت به بیانیه", callback_data=f"med:view:{stmt_id}"
                )
            ],
        ]
    )
    await callback.message.edit_text("\n\n".join(lines), reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("med:comment_add:"))
async def cb_med_comment_add(
    callback: CallbackQuery, db_user: User | None, state: FSMContext
) -> None:
    if db_user is None:
        return
    stmt_id = int(callback.data.split(":")[2])
    await state.set_state(CommentFSM.waiting_comment)
    await state.update_data(stmt_id=stmt_id)

    await callback.message.edit_text(
        f"✍️ <b>ثبت نظر برای بیانیه #{stmt_id}</b>\nمتن نظر خود را ارسال کنید (حداکثر ۲۵۰ کاراکتر):",
        reply_markup=get_cancel_fsm_keyboard(f"med:view:{stmt_id}"),
    )
    await callback.answer()


@router.message(CommentFSM.waiting_comment)
async def msg_comment_body(
    message: Message,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None or not message.text:
        return
    data = await state.get_data()
    stmt_id = data.get("stmt_id")
    await state.clear()

    try:
        await add_statement_comment(session, stmt_id, db_user.id, message.text)
    except MediaError as err:
        await message.answer(f"❌ {err}")
        return

    stmt, counts, c_count = await get_statement_with_stats(session, stmt_id)
    if stmt:
        card = format_statement_card(stmt, counts, c_count)
        await message.answer(
            f"✅ نظر شما ثبت شد!\n\n{card}",
            reply_markup=get_statement_detail_keyboard(stmt.id, counts, c_count),
        )


@router.callback_query(F.data == "med:news")
async def cb_med_news(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    events = await list_news_events(session, limit=12)
    if not events:
        await callback.answer("هنوز خبری در بازی ثبت نشده است.", show_alert=True)
        return

    lines = ["📰 <b>آخرین اخبار زنده SALAM WAR</b>\n━━━━━━━━━━━━━━━━━━━━"]
    for ev in events:
        lines.append(
            f"🔸 <b>{html.escape(ev.title)}</b>\n"
            f"   {ev.body}\n"
            f"   └ <code>{jalali_now_str(ev.created_at)}</code>"
        )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔙 بازگشت به رسانه", callback_data="menu:media")]
        ]
    )
    await callback.message.edit_text("\n\n".join(lines), reply_markup=kb)
    await callback.answer()