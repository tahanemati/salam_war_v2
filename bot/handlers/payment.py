import html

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
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.config import settings
from bot.keyboards.inline import get_cancel_fsm_keyboard
from bot.services.payment_service import (
    PaymentError,
    approve_coin_order,
    create_coin_order,
    get_active_packages,
    get_payment_card_info,
    list_pending_orders,
    reject_coin_order,
)
from bot.services.progression_service import is_battlepass_active
from db.models import CoinOrder, CoinPackage, OrderStatus, User

router = Router(name="payment_router")


class PaymentFSM(StatesGroup):
    waiting_receipt = State()


class AdminPkgFSM(StatesGroup):
    waiting_pkg_values = State()


def _is_admin(tg_id: int) -> bool:
    return tg_id in settings.admin_ids_list


def _packages_kb(packages: list[CoinPackage]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for p in packages:
        if p.item_type == "battlepass":
            label = f"🎟️ بتل‌پس طلایی ۳۰ روزه VIP — {p.price_toman:,} تومان"
        else:
            label = f"💎 {p.coins_amount:,} SC — {p.price_toman:,} تومان"
        builder.button(text=label, callback_data=f"pay:pick:{p.id}")
    builder.adjust(1)
    builder.row(
        InlineKeyboardButton(text="🔙 بازگشت به اقتصاد", callback_data="menu:economy"),
        InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main"),
    )
    return builder.as_markup()


def _admin_order_review_kb(order_id: int, item_type: str = "coins") -> InlineKeyboardMarkup:
    ok_txt = (
        "✅ تأیید و فعال‌سازی بتل‌پس"
        if item_type == "battlepass"
        else "✅ تأیید و واریز سکه"
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=ok_txt,
                    callback_data=f"pay:adm_ok:{order_id}",
                ),
                InlineKeyboardButton(
                    text="❌ رد رسید",
                    callback_data=f"pay:adm_no:{order_id}",
                ),
            ]
        ]
    )


def _format_admin_order_caption(order: CoinOrder) -> str:
    uname = html.escape(order.user.full_name)
    username_str = f"@{order.user.username}" if order.user.username else "-"
    tribe_name = order.user.tribe.name if order.user.tribe else "-"
    note_line = (
        f"\n📝 توضیح کاربر: {html.escape(order.user_note)}" if order.user_note else ""
    )

    if order.item_type == "battlepass":
        header = f"🎟️ <b>رسید جدید خرید بتل‌پس ۳۰ روزه — سفارش #{order.id}</b>"
        reward_line = "👑 محصول: <b>بتل‌پس طلایی ۳۰ روزه VIP + ۳۰ جایزه روزانه</b>"
        if order.coins_amount > 0:
            reward_line += f" (+{order.coins_amount:,} SC)"
    else:
        header = f"💳 <b>رسید جدید خرید Salam Coin — سفارش #{order.id}</b>"
        reward_line = f"🪙 مقدار سکه: <b>{order.coins_amount:,} Salam Coin</b>"

    return (
        f"{header}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 خریدار: <b>{uname}</b> ({username_str})\n"
        f"🆔 آیدی عددی: <code>{order.user.telegram_id}</code>\n"
        f"🏰 قبیله: <b>{tribe_name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📦 بسته: <b>{order.package.title}</b>\n"
        f"{reward_line}\n"
        f"💵 مبلغ واریزی: <b>{order.price_toman:,} تومان</b>"
        f"{note_line}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"پس از چک کردن پیامک بانکی، تأیید یا رد کنید:"
    )


# ════════════════════ بخش کاربر: انتخاب بسته و ارسال رسید ════════════════════


@router.callback_query(F.data == "pay:menu")
async def cb_pay_menu(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    await state.clear()
    packages = await get_active_packages(session)
    if not packages:
        await callback.answer("در حال حاضر هیچ بسته‌ای فعال نیست.", show_alert=True)
        return

    text = (
        f"💳 <b>فروشگاه Salam Coin و بتل‌پس (کارت به کارت)</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 موجودی فعلی شما: <b>{db_user.salam_coin:,} SC</b>\n\n"
        f"بسته مورد نظر خود را انتخاب کنید تا شماره کارت جهت واریز نمایش داده شود:"
    )
    try:
        await callback.message.edit_text(text, reply_markup=_packages_kb(packages))
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=_packages_kb(packages))
    await callback.answer()


@router.callback_query(F.data.startswith("pay:pick:"))
async def cb_pay_pick(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None:
        return

    pkg_id = int(callback.data.split(":")[2])
    pkg = await session.get(CoinPackage, pkg_id)
    if not pkg or not pkg.is_active:
        await callback.answer("این بسته در دسترس نیست.", show_alert=True)
        return

    if pkg.item_type == "battlepass" and is_battlepass_active(db_user):
        await callback.answer(
            "👑 بتل‌پس شما هم‌اکنون فعال است! پس از پایان دوره ۳۰ روزه می‌توانید تمدید کنید.",
            show_alert=True,
        )
        return

    card = await get_payment_card_info(session)
    await state.set_state(PaymentFSM.waiting_receipt)
    await state.update_data(package_id=pkg.id)

    if pkg.item_type == "battlepass":
        reward_line = "👑 محصول: <b>بتل‌پس طلایی ۳۰ روزه VIP (۳۰ جایزه + ۲۰٪ درآمد + ۲۵٪ XP)</b>"
        back_cb = "menu:battlepass"
    else:
        reward_line = f"🪙 مقدار دریافتی: <b>{pkg.coins_amount:,} Salam Coin</b>"
        back_cb = "pay:menu"

    text = (
        f"💳 <b>اطلاعات واریز کارت به کارت</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📦 بسته انتخابی: <b>{pkg.title}</b>\n"
        f"{reward_line}\n"
        f"💵 مبلغ قابل واریز: <b>{pkg.price_toman:,} تومان</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏦 بانک: <b>{html.escape(card['card_bank'])}</b>\n"
        f"👤 به نام: <b>{html.escape(card['card_owner'])}</b>\n"
        f"🔢 شماره کارت (برای کپی لمس کنید):\n"
        f"<code>{html.escape(card['card_number'])}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📸 پس از واریز، <b>عکس رسید (اسکرین‌شات تراکنش)</b> را همینجا ارسال کنید.\n"
        f"<i>(در صورت تمایل می‌توانید شماره پیگیری را زیر عکس بنویسید.)</i>"
    )
    try:
        await callback.message.edit_text(
            text, reply_markup=get_cancel_fsm_keyboard(back_cb)
        )
    except TelegramBadRequest:
        await callback.message.answer(
            text, reply_markup=get_cancel_fsm_keyboard(back_cb)
        )
    await callback.answer()


@router.message(PaymentFSM.waiting_receipt, F.photo)
async def msg_receipt_photo(
    message: Message,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
    bot: Bot,
) -> None:
    if db_user is None:
        return

    data = await state.get_data()
    pkg_id = data.get("package_id")
    await state.clear()

    file_id = message.photo[-1].file_id
    caption_note = message.caption or ""

    try:
        order = await create_coin_order(
            session=session,
            user_id=db_user.id,
            package_id=pkg_id,
            receipt_file_id=file_id,
            user_note=caption_note,
        )
    except PaymentError as err:
        await message.answer(f"❌ {err}")
        return

    admin_caption = _format_admin_order_caption(order)
    kb = _admin_order_review_kb(order.id, order.item_type)
    for admin_id in settings.admin_ids_list:
        try:
            await bot.send_photo(
                chat_id=admin_id,
                photo=order.receipt_file_id,
                caption=admin_caption,
                reply_markup=kb,
            )
        except Exception:
            pass

    delivery_txt = (
        "<b>بتل‌پس طلایی ۳۰ روزه VIP</b> شما فوراً فعال و به شما اطلاع داده می‌شود."
        if order.item_type == "battlepass"
        else f"<b>{order.coins_amount:,} Salam Coin</b> به کیف پول شما واریز و به شما اطلاع داده می‌شود."
    )
    await message.answer(
        f"✅ <b>رسید شما با موفقیت ثبت شد!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🆔 شماره سفارش: <code>#{order.id}</code>\n"
        f"📦 بسته: <b>{order.package.title}</b> ({order.price_toman:,} تومان)\n\n"
        f"⏳ رسید برای مدیریت ارسال شد؛ بلافاصله پس از تأیید، {delivery_txt}",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🏠 بازگشت به منوی اصلی", callback_data="menu:main")]
            ]
        ),
    )


@router.message(PaymentFSM.waiting_receipt)
async def msg_receipt_invalid(message: Message) -> None:
    await message.answer(
        "❌ لطفاً <b>تصویر (عکس/اسکرین‌شات) رسید واریز</b> را ارسال کنید یا دکمه انصراف را بزنید.",
        reply_markup=get_cancel_fsm_keyboard("pay:menu"),
    )


# ════════════════════ بخش ادمین: تأیید، رد و مدیریت بسته‌ها ════════════════════


async def _update_admin_review_msg(callback: CallbackQuery, status_line: str) -> None:
    try:
        if callback.message.photo:
            old_cap = callback.message.caption or ""
            await callback.message.edit_caption(
                caption=f"{old_cap}\n\n{status_line}",
                reply_markup=None,
            )
        else:
            old_txt = callback.message.text or ""
            await callback.message.edit_text(
                text=f"{old_txt}\n\n{status_line}",
                reply_markup=None,
            )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.startswith("pay:adm_ok:"))
async def cb_admin_approve_order(
    callback: CallbackQuery, session: AsyncSession, bot: Bot
) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("⛔ دسترسی غیرمجاز.", show_alert=True)
        return

    order_id = int(callback.data.split(":")[2])
    try:
        res = await approve_coin_order(session, order_id, callback.from_user.id)
    except PaymentError as err:
        await callback.answer(str(err), show_alert=True)
        await _update_admin_review_msg(callback, f"ℹ️ <i>{html.escape(str(err))}</i>")
        return

    if res["item_type"] == "battlepass":
        admin_done = (
            f"✅ <b>تأیید شد</b> توسط ادمین <code>{callback.from_user.id}</code> "
            f"(بتل‌پس {res['bp_duration_days']} روزه VIP فعال شد)."
        )
        alert_txt = "✅ بتل‌پس ۳۰ روزه کاربر فعال شد!"
        user_msg = (
            f"👑🎉 <b>بتل‌پس طلایی ۳۰ روزه شما فعال شد! (سفارش #{res['order_id']})</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"✨ مزایای VIP شما (+۲۰٪ درآمد ساعتی، +۲۵٪ XP و ۳۰٪ تخفیف جاسوسی) برای "
            f"<b>{res['bp_duration_days']} روز</b> فعال شد.\n"
            f"🎁 همین الان روی دکمه زیر بزنید و جایزه روز ۱ رو دریافت کنید!"
        )
        user_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🎟️ ورود به بتل‌پس و دریافت جایزه", callback_data="menu:battlepass")]
            ]
        )
    else:
        admin_done = (
            f"✅ <b>تأیید شد</b> توسط ادمین <code>{callback.from_user.id}</code> "
            f"(+{res['coins']:,} SC به حساب کاربر واریز شد)."
        )
        alert_txt = "✅ سفارش تأیید و سکه واریز شد!"
        user_msg = (
            f"🎉 <b>پرداخت شما تأیید شد! (سفارش #{res['order_id']})</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🪙 مبلغ واریزی: <b>+{res['coins']:,} Salam Coin</b>\n"
            f"💰 موجودی جدید کیف پول شما: <b>{res['new_balance']:,} SC</b>"
        )
        user_kb = None

    await _update_admin_review_msg(callback, admin_done)
    await callback.answer(alert_txt, show_alert=True)

    try:
        await bot.send_message(res["user_tg_id"], user_msg, reply_markup=user_kb)
    except Exception:
        pass


@router.callback_query(F.data.startswith("pay:adm_no:"))
async def cb_admin_reject_order(
    callback: CallbackQuery, session: AsyncSession, bot: Bot
) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("⛔ دسترسی غیرمجاز.", show_alert=True)
        return

    order_id = int(callback.data.split(":")[2])
    try:
        res = await reject_coin_order(session, order_id, callback.from_user.id)
    except PaymentError as err:
        await callback.answer(str(err), show_alert=True)
        await _update_admin_review_msg(callback, f"ℹ️ <i>{html.escape(str(err))}</i>")
        return

    await _update_admin_review_msg(
        callback,
        f"❌ <b>رد شد</b> توسط ادمین <code>{callback.from_user.id}</code>.",
    )
    await callback.answer("❌ سفارش رد شد.", show_alert=True)

    try:
        await bot.send_message(
            res["user_tg_id"],
            f"❌ <b>سفارش #{res['order_id']} توسط مدیریت رد شد.</b>\n"
            f"در صورتی که مبلغ {res['price_toman']:,} تومان از حساب شما کسر شده، از بخش «🛟 پشتیبانی» با مدیریت در ارتباط باشید.",
        )
    except Exception:
        pass


@router.callback_query(F.data == "pay:adm_list")
async def cb_admin_pending_list(
    callback: CallbackQuery, session: AsyncSession
) -> None:
    if not _is_admin(callback.from_user.id):
        return

    orders = await list_pending_orders(session)
    if not orders:
        await callback.answer("✅ هیچ رسید در انتظار بررسی وجود ندارد.", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    for o in orders:
        ic = "🎟️" if o.item_type == "battlepass" else "💳"
        builder.button(
            text=f"{ic} #{o.id} | {o.user.full_name} — {o.price_toman:,} تومان",
            callback_data=f"pay:adm_view:{o.id}",
        )
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 پنل مدیریت", callback_data="menu:admin"))

    await callback.message.edit_text(
        f"💳 <b>رسیدهای کارت به کارت در انتظار بررسی ({len(orders)})</b>\n"
        f"برای مشاهده عکس رسید و تأیید/رد کلیک کنید:",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("pay:adm_view:"))
async def cb_admin_view_order(
    callback: CallbackQuery, session: AsyncSession
) -> None:
    if not _is_admin(callback.from_user.id):
        return

    order_id = int(callback.data.split(":")[2])
    order = (
        await session.execute(
            select(CoinOrder)
            .options(
                selectinload(CoinOrder.user).selectinload(User.tribe),
                selectinload(CoinOrder.package),
            )
            .where(CoinOrder.id == order_id)
        )
    ).scalar_one_or_none()

    if not order or order.status != OrderStatus.PENDING.value:
        await callback.answer("این سفارش دیگر در وضعیت انتظار نیست.", show_alert=True)
        return

    await callback.message.answer_photo(
        photo=order.receipt_file_id,
        caption=_format_admin_order_caption(order),
        reply_markup=_admin_order_review_kb(order.id, order.item_type),
    )
    await callback.answer()


@router.callback_query(F.data == "pay:adm_pkgs")
async def cb_admin_pkgs(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    pkgs = list(
        (await session.execute(select(CoinPackage).order_by(CoinPackage.id))).scalars().all()
    )
    builder = InlineKeyboardBuilder()
    for p in pkgs:
        if p.item_type == "battlepass":
            txt = f"🎟️ بتل‌پس ۳۰ روزه — {p.price_toman:,} تومان"
        else:
            txt = f"💎 {p.coins_amount:,} SC — {p.price_toman:,} تومان"
        builder.button(text=txt, callback_data=f"pay:adm_pkg_ed:{p.id}")
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 پنل مدیریت", callback_data="menu:admin"))
    await callback.message.edit_text(
        "💎 بسته مورد نظر (سکه یا بتل‌پس) برای ویرایش قیمت را انتخاب کنید:\n"
        "<i>(برای تغییر شماره کارت یا قیمت سکه‌ای بتل‌پس از «⚙️ تنظیمات پویا» استفاده کنید.)</i>",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("pay:adm_pkg_ed:"))
async def cb_admin_pkg_edit(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    if not _is_admin(callback.from_user.id):
        return
    pid = int(callback.data.split(":")[2])
    p = await session.get(CoinPackage, pid)
    if not p:
        return
    await state.set_state(AdminPkgFSM.waiting_pkg_values)
    await state.update_data(pid=p.id)
    hint = (
        "<i>(برای بتل‌پس عدد اول سکه هدیه اضافه است؛ معمولاً 0 بگذارید.)</i>\n"
        if p.item_type == "battlepass"
        else ""
    )
    await callback.message.edit_text(
        f"💎 <b>ویرایش {p.title}</b>\n"
        f"فعلی: سکه=<code>{p.coins_amount}</code> | قیمت(تومان)=<code>{p.price_toman}</code>\n"
        f"{hint}\n"
        f"مقادیر جدید را با فاصله ارسال کنید:\n<code>مقدار_سکه قیمت_تومان</code>\n"
        f"مثال: <code>0 75000</code> یا <code>10000 85000</code>",
        reply_markup=get_cancel_fsm_keyboard("pay:adm_pkgs"),
    )
    await callback.answer()


@router.message(AdminPkgFSM.waiting_pkg_values)
async def msg_admin_pkg_values(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    if not _is_admin(message.from_user.id) or not message.text:
        return
    parts = message.text.strip().split()
    if len(parts) != 2 or not all(x.isdigit() for x in parts):
        await message.answer("❌ دو عدد با فاصله بفرستید. مثال: <code>10000 85000</code>")
        return

    coins, price = map(int, parts)
    data = await state.get_data()
    await state.clear()

    p = await session.get(CoinPackage, data["pid"])
    if p:
        p.coins_amount = coins
        p.price_toman = price
        if p.item_type != "battlepass":
            p.title = f"بسته {coins:,} سکه"
        await session.commit()

    await message.answer(
        f"✅ بسته بروزرسانی شد: <b>{p.title if p else ''}</b> — <b>{price:,} تومان</b>.",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🔙 پنل مدیریت", callback_data="menu:admin")]
            ]
        ),
    )