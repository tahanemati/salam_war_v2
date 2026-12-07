import asyncio
import html
import json
from datetime import timedelta

from aiogram import Bot, F, Router
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import case, desc, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.config import settings
from bot.keyboards.inline import get_cancel_fsm_keyboard
from bot.scheduler.jobs import create_database_backup_bytes
from bot.services.battlepass_service import activate_battlepass_for_user
from bot.services.economy_service import (
    find_user_by_identifier,
    new_idempotency_key,
    utcnow,
)
from bot.services.media_service import broadcast_news_to_channel
from bot.services.progression_service import is_battlepass_active
from bot.services.v2_features_service import (
    V2FeatureError,
    archive_current_season,
    create_world_event,
    ensure_system_black_market,
    list_active_world_events,
    stop_all_world_events,
)
from db.models import (
    ROLE_LABELS,
    AuditLog,
    EquipmentCatalog,
    GameSetting,
    Operation,
    OperationSnapshot,
    OperationStatus,
    StakeStatus,
    Statement,
    Transaction,
    Tribe,
    TribeStatus,
    TxType,
    User,
    UserRole,
    WorkbookPlan,
    WorkbookStake,
)

router = Router(name="admin_router")

ADMIN_TRIBE_MEMBERS_PAGE = 8


class AdminFSM(StatesGroup):
    waiting_user_query = State()
    waiting_coin_delta = State()
    waiting_tribe_treasury = State()
    waiting_equip_values = State()
    waiting_wb_values = State()
    waiting_setting_value = State()
    waiting_broadcast_text = State()


def _is_admin(tg_id: int) -> bool:
    return tg_id in settings.admin_ids_list


def _admin_hub_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📊 آمار کل بازی", callback_data="adm:stats"),
                InlineKeyboardButton(text="👤 مدیریت بازیکن", callback_data="adm:user_search"),
            ],
            [
                InlineKeyboardButton(text="🏰 مدیریت قبایل و فرماندهان", callback_data="adm:tribes"),
                InlineKeyboardButton(text="🛒 ویرایش تسلیحات", callback_data="adm:equips"),
            ],
            [
                InlineKeyboardButton(text="📚 ویرایش کتاب‌کار", callback_data="adm:workbooks"),
                InlineKeyboardButton(text="⚙️ تنظیمات پویا", callback_data="adm:settings"),
            ],
            [
                InlineKeyboardButton(text="💳 رسیدهای کارت‌به‌کارت", callback_data="pay:adm_list"),
                InlineKeyboardButton(text="💎 بسته‌های سکه و بتل‌پس", callback_data="pay:adm_pkgs"),
            ],
            [
                InlineKeyboardButton(text="🎉 رویدادهای زنده سرور", callback_data="adm:events"),
                InlineKeyboardButton(text="🏆 مدیریت فصل‌ها", callback_data="adm:seasons"),
            ],
            [
                InlineKeyboardButton(text="🏴‍☠️ ریفرش بازار سیاه", callback_data="adm:bm_refresh"),
                InlineKeyboardButton(text="⏪ بازگردانی نبرد", callback_data="adm:rollbacks"),
            ],
            [
                InlineKeyboardButton(text="🗑️ حذف بیانیه", callback_data="adm:statements"),
                InlineKeyboardButton(text="📣 ارسال همگانی", callback_data="adm:broadcast"),
            ],
            [
                InlineKeyboardButton(text="💾 بکاپ آنی دیتابیس", callback_data="adm:backup"),
            ],
            [
                InlineKeyboardButton(text="🏠 بازگشت به منوی اصلی", callback_data="menu:main")
            ],
        ]
    )


async def _log_admin(
    session: AsyncSession, admin_tg_id: int, action: str, details: str
) -> None:
    session.add(AuditLog(actor_tg_id=admin_tg_id, action=action, details=details))


@router.callback_query(F.data == "menu:admin")
async def cb_admin_hub(
    callback: CallbackQuery, state: FSMContext | None = None
) -> None:
    if not _is_admin(callback.from_user.id):
        await callback.answer("⛔ دسترسی غیرمجاز.", show_alert=True)
        return
    if state:
        await state.clear()
    text = (
        "⚙️ <b>پنل مدیریت جامع SALAM WAR V2</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "تمامی تغییرات بدون نیاز به ری‌استارت اعمال شده و در Audit Log ثبت می‌شوند:"
    )
    try:
        await callback.message.edit_text(text, reply_markup=_admin_hub_kb())
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=_admin_hub_kb())
    await callback.answer()


# ════════════════════ ۱. آمار کل بازی ════════════════════


@router.callback_query(F.data == "adm:stats")
async def cb_adm_stats(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return

    now = utcnow()
    since_24h = now - timedelta(hours=24)
    total_users = int((await session.execute(select(func.count(User.id)))).scalar_one())
    dau = int(
        (
            await session.execute(
                select(func.count(User.id)).where(User.last_active_at >= since_24h)
            )
        ).scalar_one()
    )
    vip_users = int(
        (
            await session.execute(
                select(func.count(User.id)).where(User.bp_expires_at > now)
            )
        ).scalar_one()
    )
    banned = int(
        (
            await session.execute(
                select(func.count(User.id)).where(User.is_banned.is_(True))
            )
        ).scalar_one()
    )
    user_coins = int(
        (await session.execute(select(func.coalesce(func.sum(User.salam_coin), 0)))).scalar_one()
    )
    treasury_coins = int(
        (await session.execute(select(func.coalesce(func.sum(Tribe.treasury), 0)))).scalar_one()
    )
    active_wbs = int(
        (
            await session.execute(
                select(func.count(WorkbookStake.id)).where(
                    WorkbookStake.status == StakeStatus.ACTIVE.value
                )
            )
        ).scalar_one()
    )
    total_ops = int((await session.execute(select(func.count(Operation.id)))).scalar_one())
    total_stmts = int(
        (
            await session.execute(
                select(func.count(Statement.id)).where(Statement.is_deleted.is_(False))
            )
        ).scalar_one()
    )

    text = (
        f"📊 <b>آمار زنده سرور SALAM WAR V2</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👥 کل بازیکنان: <b>{total_users:,}</b> (فعال ۲۴ساعت: <b>{dau:,}</b> | بن: <b>{banned:,}</b>)\n"
        f"👑 دارندگان بتل‌پس VIP فعال: <b>{vip_users:,} نفر</b>\n"
        f"💰 کل سکه در کیف‌پول‌ها: <b>{user_coins:,} SC</b>\n"
        f"🏦 کل سکه در خزانه قبایل: <b>{treasury_coins:,} SC</b>\n"
        f"💎 مجموع نقدینگی کل: <b>{user_coins + treasury_coins:,} SC</b>\n"
        f"📚 کتاب‌کارهای سلام فعال: <b>{active_wbs:,}</b>\n"
        f"⚔️ کل عملیات‌های جنگی: <b>{total_ops:,}</b>\n"
        f"📢 بیانیه‌های رسمی: <b>{total_stmts:,}</b>"
    )
    await callback.message.edit_text(text, reply_markup=_admin_hub_kb())
    await callback.answer()


# ════════════════════ ۲. مدیریت بازیکن ════════════════════


@router.callback_query(F.data == "adm:user_search")
async def cb_adm_user_search(callback: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        return
    await state.set_state(AdminFSM.waiting_user_query)
    await callback.message.edit_text(
        "👤 <b>جستجوی بازیکن</b>\nآیدی عددی تلگرام یا یوزرنیم بازیکن را ارسال کنید:",
        reply_markup=get_cancel_fsm_keyboard("menu:admin"),
    )
    await callback.answer()


def _user_manage_kb(u: User, back_cb: str = "menu:admin") -> InlineKeyboardMarkup:
    ban_txt = "✅ رفع مسدودیت" if u.is_banned else "⛔ مسدودسازی (Ban)"
    back_label = "🔙 لیست اعضای قبیله" if back_cb.startswith("adm:tr_members:") else "🔙 پنل مدیریت"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💰 افزودن / کسر سکه", callback_data=f"adm:u_coin:{u.id}"
                ),
                InlineKeyboardButton(text=ban_txt, callback_data=f"adm:u_ban:{u.id}"),
            ],
            [
                InlineKeyboardButton(
                    text="🎟️ اهدای بتل‌پس ۳۰ روزه VIP",
                    callback_data=f"adm:u_bp:{u.id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="👑 فرمانده", callback_data=f"adm:u_role:{u.id}:{UserRole.COMMANDER.value}"
                ),
                InlineKeyboardButton(
                    text="🎖 معاون", callback_data=f"adm:u_role:{u.id}:{UserRole.DEPUTY.value}"
                ),
                InlineKeyboardButton(
                    text="🪖 سرباز", callback_data=f"adm:u_role:{u.id}:{UserRole.MEMBER.value}"
                ),
            ],
            [InlineKeyboardButton(text=back_label, callback_data=back_cb)],
        ]
    )


def _user_card(u: User) -> str:
    bp_str = "👑 فعال (VIP)" if is_battlepass_active(u) else "غیرفعال"
    return (
        f"👤 <b>مدیریت بازیکن #{u.id}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"نام: <b>{html.escape(u.full_name)}</b> (@{u.username or '-'})\n"
        f"تلگرام: <code>{u.telegram_id}</code>\n"
        f"قبیله: <b>{u.tribe.name}</b> | سمت: <b>{ROLE_LABELS.get(u.role, u.role)}</b>\n"
        f"موجودی: <b>{u.salam_coin:,} SC</b> | XP: <b>{u.xp:,}</b> | بتل‌پس: <b>{bp_str}</b>\n"
        f"⚔️{u.personal_attack:,} | 🛡️{u.personal_defense:,} | بن: <b>{'🔴 مسدود' if u.is_banned else '🟢 آزاد'}</b>"
    )


@router.message(AdminFSM.waiting_user_query)
async def msg_adm_user_query(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    if not _is_admin(message.from_user.id) or not message.text:
        return
    u = await find_user_by_identifier(session, message.text)
    await state.clear()
    if not u:
        await message.answer("❌ بازیکن یافت نشد.", reply_markup=_admin_hub_kb())
        return
    await message.answer(_user_card(u), reply_markup=_user_manage_kb(u))


@router.callback_query(F.data.startswith("adm:u_open:"))
async def cb_adm_u_open(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    parts = callback.data.split(":")
    uid = int(parts[2])
    tid = int(parts[3])
    page = int(parts[4])
    u = (
        await session.execute(
            select(User).options(selectinload(User.tribe)).where(User.id == uid)
        )
    ).scalar_one_or_none()
    if not u:
        await callback.answer("❌ بازیکن یافت نشد.", show_alert=True)
        return
    await callback.message.edit_text(
        _user_card(u),
        reply_markup=_user_manage_kb(u, back_cb=f"adm:tr_members:{tid}:{page}"),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:u_bp:"))
async def cb_adm_u_bp(
    callback: CallbackQuery, session: AsyncSession, bot: Bot
) -> None:
    if not _is_admin(callback.from_user.id):
        return
    uid = int(callback.data.split(":")[2])
    u = (
        await session.execute(
            select(User)
            .options(selectinload(User.tribe))
            .where(User.id == uid)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not u:
        return
    bp_info = await activate_battlepass_for_user(session, u)
    await _log_admin(
        session,
        callback.from_user.id,
        "grant_battlepass",
        f"user={u.id} days={bp_info['duration_days']}",
    )
    await session.commit()

    try:
        await bot.send_message(
            u.telegram_id,
            f"👑🎁 <b>هدیه ویژه مدیریت!</b>\n"
            f"<b>بتل‌پس طلایی {bp_info['duration_days']} روزه VIP</b> برای حساب شما فعال شد!\n"
            f"همین الان از منوی «🎟️ بتل‌پس VIP» جایزه روز اول رو دریافت کنید.",
        )
    except Exception:
        pass

    await callback.message.edit_text(_user_card(u), reply_markup=_user_manage_kb(u))
    await callback.answer("👑 بتل‌پس ۳۰ روزه برای بازیکن فعال شد!", show_alert=True)


@router.callback_query(F.data.startswith("adm:u_ban:"))
async def cb_adm_u_ban(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    uid = int(callback.data.split(":")[2])
    u = (
        await session.execute(
            select(User).options(selectinload(User.tribe)).where(User.id == uid)
        )
    ).scalar_one_or_none()
    if not u:
        return
    u.is_banned = not u.is_banned
    await _log_admin(session, callback.from_user.id, "user_ban_toggle", f"user={u.id} banned={u.is_banned}")
    await session.commit()
    await callback.message.edit_text(_user_card(u), reply_markup=_user_manage_kb(u))
    await callback.answer("✅ وضعیت مسدودیت تغییر کرد.")


@router.callback_query(F.data.startswith("adm:u_role:"))
async def cb_adm_u_role(
    callback: CallbackQuery, session: AsyncSession, bot: Bot
) -> None:
    if not _is_admin(callback.from_user.id):
        return
    parts = callback.data.split(":")
    uid = int(parts[2])
    new_role = parts[3]
    u = (
        await session.execute(
            select(User).options(selectinload(User.tribe)).where(User.id == uid)
        )
    ).scalar_one_or_none()
    if not u:
        return

    if new_role == UserRole.COMMANDER.value:
        await session.execute(
            update(User)
            .where(
                User.tribe_id == u.tribe_id,
                User.role == UserRole.COMMANDER.value,
                User.id != u.id,
            )
            .values(role=UserRole.MEMBER.value)
        )

    u.role = new_role
    await _log_admin(session, callback.from_user.id, "user_role", f"user={u.id} tribe={u.tribe_id} role={new_role}")
    await session.commit()

    if new_role == UserRole.COMMANDER.value:
        try:
            await bot.send_message(
                u.telegram_id,
                f"👑 <b>تبریک! شما به عنوان فرمانده قبیله {u.tribe.name} منصوب شدید!</b>\n"
                f"اکنون پنل فرمانده (انتخاب معاون، تعمیر پایگاه، فناوری‌ها، زرادخانه مشترک، حمله گروهی و دیپلماسی) برای شما فعال شده است.\n"
                f"برای مشاهده پنل، دستور /start را بزنید.",
            )
        except Exception:
            pass
    elif new_role == UserRole.DEPUTY.value:
        try:
            await bot.send_message(
                u.telegram_id,
                f"🎖 <b>شما به عنوان معاون قبیله {u.tribe.name} منصوب شدید!</b>\n"
                f"برای مشاهده پنل معاون، دستور /start را بزنید.",
            )
        except Exception:
            pass

    await callback.message.edit_text(
        _user_card(u),
        reply_markup=_user_manage_kb(u, back_cb=f"adm:tr_members:{u.tribe_id}:0"),
    )
    await callback.answer(f"✅ سمت به {ROLE_LABELS.get(new_role, new_role)} تغییر یافت.", show_alert=True)


@router.callback_query(F.data.startswith("adm:u_coin:"))
async def cb_adm_u_coin(callback: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        return
    uid = int(callback.data.split(":")[2])
    await state.set_state(AdminFSM.waiting_coin_delta)
    await state.update_data(target_uid=uid)
    await callback.message.edit_text(
        "💰 مقدار تغییر سکه را بفرستید (برای افزایش عدد مثبت مثل <code>5000</code> و برای کسر عدد منفی مثل <code>-1000</code>):",
        reply_markup=get_cancel_fsm_keyboard("menu:admin"),
    )
    await callback.answer()


@router.message(AdminFSM.waiting_coin_delta)
async def msg_adm_coin_delta(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    if not _is_admin(message.from_user.id) or not message.text:
        return
    raw = message.text.strip().replace(",", "")
    try:
        delta = int(raw)
    except ValueError:
        await message.answer("❌ عدد صحیح وارد کنید.")
        return

    data = await state.get_data()
    uid = data["target_uid"]
    await state.clear()

    u = (
        await session.execute(
            select(User)
            .options(selectinload(User.tribe))
            .where(User.id == uid)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not u:
        await message.answer("❌ بازیکن یافت نشد.", reply_markup=_admin_hub_kb())
        return

    u.salam_coin = max(0, u.salam_coin + delta)
    session.add(
        Transaction(
            idempotency_key=new_idempotency_key(f"adm:{u.id}"),
            user_id=u.id,
            tribe_id=u.tribe_id,
            tx_type=TxType.ADMIN_ADJUST.value,
            amount=delta,
            fee=0,
            balance_after=u.salam_coin,
            description=f"تنظیم موجودی توسط ادمین {message.from_user.id}",
        )
    )
    await _log_admin(session, message.from_user.id, "coin_adjust", f"user={u.id} delta={delta}")
    await session.commit()
    await message.answer(f"✅ موجودی بروزرسانی شد.\n\n{_user_card(u)}", reply_markup=_user_manage_kb(u))


# ════════════════════ ۳. مدیریت رویدادهای زنده، بازار سیاه و فصل‌ها ════════════════════


@router.callback_query(F.data == "adm:events")
async def cb_adm_events(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    active = await list_active_world_events(session)
    active_str = (
        "\n".join(f"• 🔥 {html.escape(e.title)}" for e in active)
        if active
        else "• هیچ رویداد فعالی در جریان نیست."
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⚡ شروع ساعت طلایی ۲× (۲ ساعت)",
                    callback_data="adm:ev_start:double_hourly",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🚛 ارسال کاروان تدارکاتی (۱۲,۰۰۰ SC)",
                    callback_data="adm:ev_start:convoy",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔥 شورش پایتخت طلایی N08 (آزادسازی)",
                    callback_data="adm:ev_start:rebellion",
                )
            ],
            [
                InlineKeyboardButton(
                    text="⛔ پایان دادن به تمام رویدادهای فعال",
                    callback_data="adm:ev_stop",
                )
            ],
            [InlineKeyboardButton(text="🔙 پنل مدیریت", callback_data="menu:admin")],
        ]
    )
    await callback.message.edit_text(
        f"🎉 <b>مدیریت رویدادهای زنده سرور</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>رویدادهای فعال فعلی:</b>\n{active_str}\n\n"
        f"رویداد مورد نظر برای اجرا و اعلان در کانال اخبار را انتخاب کنید:",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:ev_start:"))
async def cb_adm_ev_start(
    callback: CallbackQuery, session: AsyncSession, bot: Bot
) -> None:
    if not _is_admin(callback.from_user.id):
        return
    ev_type = callback.data.split(":")[2]
    try:
        res = await create_world_event(session, callback.from_user.id, ev_type)
    except V2FeatureError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await broadcast_news_to_channel(bot, res["news_body"])
    await callback.answer("🎉 رویداد زنده با موفقیت فعال و اعلام شد!", show_alert=True)
    await cb_adm_events(callback, session)


@router.callback_query(F.data == "adm:ev_stop")
async def cb_adm_ev_stop(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    cnt = await stop_all_world_events(session, callback.from_user.id)
    await callback.answer(f"⛔ {cnt} رویداد فعال متوقف شد.", show_alert=True)
    await cb_adm_events(callback, session)


@router.callback_query(F.data == "adm:bm_refresh")
async def cb_adm_bm_refresh(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    cnt = await ensure_system_black_market(session, force=True)
    await _log_admin(session, callback.from_user.id, "bm_refresh", f"items={cnt}")
    await session.commit()
    await callback.answer(f"🏴‍☠️ {cnt} پیشنهاد جدید در بازار سیاه قرار گرفت!", show_alert=True)


@router.callback_query(F.data == "adm:seasons")
async def cb_adm_seasons(callback: CallbackQuery) -> None:
    if not _is_admin(callback.from_user.id):
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🏅 ثبت فصل و اهدای مدال (بدون ریست امتیاز)",
                    callback_data="adm:season_do:keep",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏆 پایان فصل + اهدای مدال + ریست امتیاز قبایل",
                    callback_data="adm:season_do:reset",
                )
            ],
            [InlineKeyboardButton(text="🔙 پنل مدیریت", callback_data="menu:admin")],
        ]
    )
    await callback.message.edit_text(
        "🏆 <b>مدیریت فصل‌بندی و تالار افتخارات</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "با بستن فصل:\n"
        "• اسنپ‌شات برندگان در تالار افتخارات ثبت و در کانال اخبار منتشر می‌شود.\n"
        "• اعضای ۳ قبیله برتر مدال افتخار دائمی (🥇/🥈/🥉) دریافت می‌کنند.\n"
        "• <i>سکه‌ها و تسلیحات بازیکنان در هر دو حالت ۱۰۰٪ حفظ می‌شود.</i>",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:season_do:"))
async def cb_adm_season_do(
    callback: CallbackQuery, session: AsyncSession, bot: Bot
) -> None:
    if not _is_admin(callback.from_user.id):
        return
    reset_scores = callback.data.split(":")[2] == "reset"
    res = await archive_current_season(
        session, callback.from_user.id, reset_scores=reset_scores
    )
    await broadcast_news_to_channel(bot, res["summary_text"])
    await callback.answer(
        f"🏆 فصل {res['season_number']} ثبت شد! قهرمان: {res['winner_name']}",
        show_alert=True,
    )
    await cb_admin_hub(callback, None)


# ════════════════════ ۴. مدیریت قبایل و انتخاب فرمانده ════════════════════


@router.callback_query(F.data == "adm:tribes")
async def cb_adm_tribes(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    tribes = list((await session.execute(select(Tribe).order_by(Tribe.id))).scalars().all())
    builder = InlineKeyboardBuilder()
    for t in tribes:
        ic = "🟢" if t.status == TribeStatus.ACTIVE.value else "💀"
        builder.button(text=f"{ic} {t.name}", callback_data=f"adm:tr:{t.id}")
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="🔙 پنل مدیریت", callback_data="menu:admin"))
    await callback.message.edit_text("🏰 قبیله مورد نظر را انتخاب کنید:", reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("adm:tr:"))
async def cb_adm_tribe_detail(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    tid = int(callback.data.split(":")[2])
    t = await session.get(Tribe, tid)
    if not t:
        return

    members_count = int(
        (await session.execute(select(func.count(User.id)).where(User.tribe_id == t.id))).scalar_one()
    )
    commander = (
        await session.execute(
            select(User).where(User.tribe_id == t.id, User.role == UserRole.COMMANDER.value)
        )
    ).scalar_one_or_none()
    deputies = list(
        (
            await session.execute(
                select(User).where(User.tribe_id == t.id, User.role == UserRole.DEPUTY.value)
            )
        ).scalars().all()
    )
    cmd_str = (
        f"{html.escape(commander.full_name)} (@{commander.username or '-'})"
        if commander
        else "تعیین نشده"
    )
    dep_str = (
        "، ".join(html.escape(d.full_name) for d in deputies) if deputies else "ندارد"
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="👑 اعضا و انتخاب فرمانده",
                    callback_data=f"adm:tr_members:{t.id}:0",
                )
            ],
            [
                InlineKeyboardButton(text="🏦 تغییر خزانه", callback_data=f"adm:tr_tr:{t.id}"),
                InlineKeyboardButton(text="❤️ ریست HP کامل", callback_data=f"adm:tr_hp:{t.id}"),
            ],
            [
                InlineKeyboardButton(
                    text="🔥 احیا / فعال‌سازی" if t.status != TribeStatus.ACTIVE.value else "💀 سقوط اضطراری",
                    callback_data=f"adm:tr_st:{t.id}",
                )
            ],
            [InlineKeyboardButton(text="🔙 لیست قبایل", callback_data="adm:tribes")],
        ]
    )
    text = (
        f"🏰 <b>مدیریت قبیله {t.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👑 فرمانده: <b>{cmd_str}</b>\n"
        f"🎖 معاون‌ها: <b>{dep_str}</b>\n"
        f"👥 اعضا: <b>{members_count:,} نفر</b>\n"
        f"وضعیت: <b>{t.status}</b> | HP: <b>{t.base_hp}/{t.max_hp}</b>\n"
        f"خزانه: <b>{t.treasury:,} SC</b> | امتیاز: <b>{t.total_score:,}</b>"
    )
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("adm:tr_members:"))
async def cb_adm_tr_members(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    parts = callback.data.split(":")
    tid = int(parts[2])
    page = max(0, int(parts[3]))
    t = await session.get(Tribe, tid)
    if not t:
        return

    total = int(
        (await session.execute(select(func.count(User.id)).where(User.tribe_id == tid))).scalar_one()
    )
    role_order = case(
        (User.role == UserRole.COMMANDER.value, 0),
        (User.role == UserRole.DEPUTY.value, 1),
        else_=2,
    )
    members = list(
        (
            await session.execute(
                select(User)
                .where(User.tribe_id == tid)
                .order_by(
                    role_order,
                    (User.personal_attack + User.personal_defense).desc(),
                    User.id.asc(),
                )
                .offset(page * ADMIN_TRIBE_MEMBERS_PAGE)
                .limit(ADMIN_TRIBE_MEMBERS_PAGE)
            )
        ).scalars().all()
    )

    icons = {
        UserRole.COMMANDER.value: "👑",
        UserRole.DEPUTY.value: "🎖",
        UserRole.MEMBER.value: "🪖",
    }
    builder = InlineKeyboardBuilder()
    for m in members:
        ic = icons.get(m.role, "🪖")
        uname = f" (@{m.username})" if m.username else ""
        builder.button(
            text=f"{ic} {m.full_name[:20]}{uname}",
            callback_data=f"adm:u_open:{m.id}:{tid}:{page}",
        )
    builder.adjust(1)

    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ قبلی", callback_data=f"adm:tr_members:{tid}:{page - 1}"))
    if (page + 1) * ADMIN_TRIBE_MEMBERS_PAGE < total:
        nav.append(InlineKeyboardButton(text="بعدی ➡️", callback_data=f"adm:tr_members:{tid}:{page + 1}"))
    if nav:
        builder.row(*nav)
    builder.row(InlineKeyboardButton(text="🔙 بازگشت به قبیله", callback_data=f"adm:tr:{tid}"))

    total_pages = max(1, (total + ADMIN_TRIBE_MEMBERS_PAGE - 1) // ADMIN_TRIBE_MEMBERS_PAGE)
    await callback.message.edit_text(
        f"👥 <b>اعضای قبیله {t.name}</b> ({total:,} نفر | صفحه {page + 1}/{total_pages})\n"
        f"روی هر بازیکن کلیک کنید تا سمت، سکه یا بتل‌پس او را مدیریت کنید:",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:tr_hp:"))
async def cb_adm_tr_hp(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    tid = int(callback.data.split(":")[2])
    t = await session.get(Tribe, tid)
    if t:
        t.base_hp = t.max_hp
        await _log_admin(session, callback.from_user.id, "tribe_reset_hp", f"tribe={t.id}")
        await session.commit()
    await callback.answer("❤️ پایداری قبیله کامل شد!", show_alert=True)
    await cb_adm_tribe_detail(callback, session)


@router.callback_query(F.data.startswith("adm:tr_st:"))
async def cb_adm_tr_status(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    tid = int(callback.data.split(":")[2])
    t = await session.get(Tribe, tid)
    if t:
        if t.status == TribeStatus.ACTIVE.value:
            t.status = TribeStatus.ELIMINATED.value
            t.base_hp = 0
            t.eliminated_at = utcnow()
        else:
            t.status = TribeStatus.ACTIVE.value
            t.base_hp = t.max_hp
            t.eliminated_at = None
        await _log_admin(session, callback.from_user.id, "tribe_status", f"tribe={t.id} status={t.status}")
        await session.commit()
    await callback.answer("✅ وضعیت قبیله تغییر کرد.", show_alert=True)
    await cb_adm_tribe_detail(callback, session)


@router.callback_query(F.data.startswith("adm:tr_tr:"))
async def cb_adm_tr_treasury(callback: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        return
    tid = int(callback.data.split(":")[2])
    await state.set_state(AdminFSM.waiting_tribe_treasury)
    await state.update_data(tid=tid)
    await callback.message.edit_text(
        "🏦 مقدار جدید خزانه (یا عدد با + / - برای افزایش و کاهش) را بفرستید:",
        reply_markup=get_cancel_fsm_keyboard("adm:tribes"),
    )
    await callback.answer()


@router.message(AdminFSM.waiting_tribe_treasury)
async def msg_adm_tr_treasury(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    if not _is_admin(message.from_user.id) or not message.text:
        return
    raw = message.text.strip().replace(",", "")
    data = await state.get_data()
    tid = data["tid"]
    await state.clear()
    t = await session.get(Tribe, tid)
    if not t:
        return
    try:
        if raw.startswith("+") or raw.startswith("-"):
            t.treasury = max(0, t.treasury + int(raw))
        else:
            t.treasury = max(0, int(raw))
    except ValueError:
        await message.answer("❌ عدد نامعتبر.", reply_markup=_admin_hub_kb())
        return
    await _log_admin(session, message.from_user.id, "tribe_treasury", f"tribe={t.id} treasury={t.treasury}")
    await session.commit()
    await message.answer(f"✅ خزانه جدید {t.name}: <b>{t.treasury:,} SC</b>", reply_markup=_admin_hub_kb())


# ════════════════════ ۵. ویرایش تسلیحات، کتاب‌کار و تنظیمات پویا ════════════════════


@router.callback_query(F.data == "adm:equips")
async def cb_adm_equips(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    items = list(
        (await session.execute(select(EquipmentCatalog).order_by(EquipmentCatalog.category, EquipmentCatalog.buy_price)))
        .scalars()
        .all()
    )
    builder = InlineKeyboardBuilder()
    for it in items:
        builder.button(text=f"{it.name} ({it.buy_price:,})", callback_data=f"adm:eq:{it.id}")
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="🔙 پنل مدیریت", callback_data="menu:admin"))
    await callback.message.edit_text("🛒 تجهیز مورد نظر برای ویرایش قیمت و قدرت را انتخاب کنید:", reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("adm:eq:"))
async def cb_adm_eq_edit(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    if not _is_admin(callback.from_user.id):
        return
    eq_id = int(callback.data.split(":")[2])
    eq = await session.get(EquipmentCatalog, eq_id)
    if not eq:
        return
    await state.set_state(AdminFSM.waiting_equip_values)
    await state.update_data(eq_id=eq.id)
    await callback.message.edit_text(
        f"🔧 <b>ویرایش {eq.name}</b>\n"
        f"فعلی: قیمت=<code>{eq.buy_price}</code> | حمله=<code>{eq.base_attack}</code> | دفاع=<code>{eq.base_defense}</code>\n\n"
        f"مقادیر جدید را با فاصله ارسال کنید به فرمت:\n<code>قیمت حمله دفاع</code>\n"
        f"مثال: <code>12000 900 0</code>",
        reply_markup=get_cancel_fsm_keyboard("adm:equips"),
    )
    await callback.answer()


@router.message(AdminFSM.waiting_equip_values)
async def msg_adm_eq_values(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    if not _is_admin(message.from_user.id) or not message.text:
        return
    parts = message.text.strip().split()
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        await message.answer("❌ فرمت اشتباه! مثال صحیح: <code>12000 900 0</code>")
        return
    price, atk, dfn = map(int, parts)
    data = await state.get_data()
    await state.clear()
    eq = await session.get(EquipmentCatalog, data["eq_id"])
    if not eq:
        return
    eq.buy_price = price
    eq.resale_price = int(price * 0.6)
    eq.base_attack = atk
    eq.base_defense = dfn
    await _log_admin(session, message.from_user.id, "equip_edit", f"eq={eq.code} p={price} a={atk} d={dfn}")
    await session.commit()
    await message.answer(
        f"✅ <b>{eq.name}</b> بروزرسانی شد (قیمت: {price:,} | حمله: {atk} | دفاع: {dfn}).",
        reply_markup=_admin_hub_kb(),
    )


@router.callback_query(F.data == "adm:workbooks")
async def cb_adm_workbooks(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    plans = list((await session.execute(select(WorkbookPlan).order_by(WorkbookPlan.id))).scalars().all())
    builder = InlineKeyboardBuilder()
    for p in plans:
        builder.button(text=f"📚 {p.title} ({p.price:,} SC)", callback_data=f"adm:wb:{p.id}")
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 پنل مدیریت", callback_data="menu:admin"))
    await callback.message.edit_text("📚 کتاب‌کار مورد نظر برای ویرایش را انتخاب کنید:", reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("adm:wb:"))
async def cb_adm_wb_edit(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    if not _is_admin(callback.from_user.id):
        return
    pid = int(callback.data.split(":")[2])
    p = await session.get(WorkbookPlan, pid)
    if not p:
        return
    await state.set_state(AdminFSM.waiting_wb_values)
    await state.update_data(pid=p.id)
    await callback.message.edit_text(
        f"📚 <b>ویرایش {p.title}</b>\n"
        f"فعلی: قیمت=<code>{p.price}</code> | سود روزانه=<code>{p.daily_profit}</code> | امتیاز فوری=<code>{p.instant_tribe_score}</code>\n\n"
        f"فرمت ارسال: <code>قیمت سود_روزانه امتیاز_فوری</code>",
        reply_markup=get_cancel_fsm_keyboard("adm:workbooks"),
    )
    await callback.answer()


@router.message(AdminFSM.waiting_wb_values)
async def msg_adm_wb_values(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    if not _is_admin(message.from_user.id) or not message.text:
        return
    parts = message.text.strip().split()
    if len(parts) != 3 or not all(x.isdigit() for x in parts):
        await message.answer("❌ سه عدد با فاصله بفرستید (قیمت سود_روزانه امتیاز_فوری).")
        return
    price, profit, score = map(int, parts)
    data = await state.get_data()
    await state.clear()
    p = await session.get(WorkbookPlan, data["pid"])
    if p:
        p.price = price
        p.daily_profit = profit
        p.instant_tribe_score = score
        await _log_admin(session, message.from_user.id, "workbook_edit", f"plan={p.code}")
        await session.commit()
    await message.answer("✅ کتاب‌کار سلام بروزرسانی شد.", reply_markup=_admin_hub_kb())


@router.callback_query(F.data == "adm:settings")
async def cb_adm_settings(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    rows = list((await session.execute(select(GameSetting).order_by(GameSetting.key))).scalars().all())
    builder = InlineKeyboardBuilder()
    for s in rows:
        builder.button(text=f"⚙️ {s.key} = {s.value}", callback_data=f"adm:set:{s.key}")
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 پنل مدیریت", callback_data="menu:admin"))
    await callback.message.edit_text("⚙️ تنظیم مورد نظر برای ویرایش را انتخاب کنید:", reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("adm:set:"))
async def cb_adm_set_pick(
    callback: CallbackQuery, session: AsyncSession, state: FSMContext
) -> None:
    if not _is_admin(callback.from_user.id):
        return
    key = callback.data.split(":", 2)[2]
    row = await session.get(GameSetting, key)
    if not row:
        return
    await state.set_state(AdminFSM.waiting_setting_value)
    await state.update_data(setting_key=key)
    await callback.message.edit_text(
        f"⚙️ <b>{row.key}</b>\nشرح: {row.description}\nمقدار فعلی: <code>{row.value}</code>\n\nمقدار جدید را ارسال کنید:",
        reply_markup=get_cancel_fsm_keyboard("adm:settings"),
    )
    await callback.answer()


@router.message(AdminFSM.waiting_setting_value)
async def msg_adm_setting_val(
    message: Message, session: AsyncSession, state: FSMContext
) -> None:
    if not _is_admin(message.from_user.id) or not message.text:
        return
    data = await state.get_data()
    key = data["setting_key"]
    await state.clear()
    row = await session.get(GameSetting, key)
    if row:
        row.value = message.text.strip()
        await _log_admin(session, message.from_user.id, "setting_edit", f"{key}={row.value}")
        await session.commit()
    await message.answer(f"✅ تنظیم <code>{key}</code> بروزرسانی شد.", reply_markup=_admin_hub_kb())


# ════════════════════ ۶. بازگردانی نبرد، حذف بیانیه، ارسال همگانی و بکاپ ════════════════════


@router.callback_query(F.data == "adm:rollbacks")
async def cb_adm_rollbacks(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    snaps = list(
        (
            await session.execute(
                select(OperationSnapshot)
                .where(OperationSnapshot.rolled_back.is_(False))
                .order_by(desc(OperationSnapshot.id))
                .limit(8)
            )
        ).scalars().all()
    )
    if not snaps:
        await callback.answer("هیچ اسنپ‌شاتی برای بازگردانی وجود ندارد.", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    for sn in snaps:
        builder.button(
            text=f"⏪ بازگردانی نبرد #{sn.operation_id}",
            callback_data=f"adm:rb_do:{sn.id}",
        )
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 پنل مدیریت", callback_data="menu:admin"))
    await callback.message.edit_text(
        "⏪ <b>بازگردانی عملیات اشتباه (Rollback)</b>\n"
        "با کلیک روی هر مورد، وضعیت خزانه، HP، برد/باخت و امتیاز هر دو قبیله به لحظه قبل از نبرد برمی‌گردد:",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("adm:rb_do:"))
async def cb_adm_rb_do(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    sn_id = int(callback.data.split(":")[2])
    sn = (
        await session.execute(
            select(OperationSnapshot).where(OperationSnapshot.id == sn_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not sn or sn.rolled_back:
        await callback.answer("این اسنپ‌شات قبلاً بازگردانی شده است.", show_alert=True)
        return

    payload = json.loads(sn.payload_json)
    for key in ("attacker_tribe", "defender_tribe"):
        tdata = payload[key]
        tribe = await session.get(Tribe, tdata["id"])
        if tribe:
            tribe.treasury = tdata["treasury"]
            tribe.base_hp = tdata["base_hp"]
            tribe.wins = tdata["wins"]
            tribe.losses = tdata["losses"]
            tribe.total_score = tdata["total_score"]
            tribe.status = tdata["status"]

    op = await session.get(Operation, sn.operation_id)
    if op:
        op.status = OperationStatus.CANCELLED.value
    sn.rolled_back = True
    await _log_admin(session, callback.from_user.id, "operation_rollback", f"op={sn.operation_id}")
    await session.commit()
    await callback.answer(f"✅ نبرد #{sn.operation_id} با موفقیت بازگردانی شد!", show_alert=True)
    await cb_admin_hub(callback, None)


@router.callback_query(F.data == "adm:statements")
async def cb_adm_statements(callback: CallbackQuery, session: AsyncSession) -> None:
    if not _is_admin(callback.from_user.id):
        return
    stmts = list(
        (
            await session.execute(
                select(Statement)
                .options(selectinload(Statement.tribe))
                .where(Statement.is_deleted.is_(False))
                .order_by(desc(Statement.id))
                .limit(8)
            )
        ).scalars().all()
    )
    if not stmts:
        await callback.answer("هیچ بیانیه فعالی وجود ندارد.", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    for s in stmts:
        builder.button(
            text=f"🗑️ حذف #{s.id} ({s.tribe.name}): {s.body[:22]}...",
            callback_data=f"adm:stmt_del:{s.id}",
        )
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 پنل مدیریت", callback_data="menu:admin"))
    await callback.message.edit_text("🗑️ بیانیه مورد نظر برای حذف را انتخاب کنید:", reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("adm:stmt_del:"))
async def cb_adm_stmt_del(
    callback: CallbackQuery, session: AsyncSession, bot: Bot
) -> None:
    if not _is_admin(callback.from_user.id):
        return
    sid = int(callback.data.split(":")[2])
    s = await session.get(Statement, sid)
    if s and not s.is_deleted:
        s.is_deleted = True
        if s.channel_message_id and settings.NEWS_CHANNEL_ID:
            try:
                await bot.delete_message(settings.NEWS_CHANNEL_ID, s.channel_message_id)
            except Exception:
                pass
        await _log_admin(session, callback.from_user.id, "statement_delete", f"stmt={s.id}")
        await session.commit()
    await callback.answer("🗑️ بیانیه از ربات و کانال حذف شد.", show_alert=True)
    await cb_adm_statements(callback, session)


@router.callback_query(F.data == "adm:broadcast")
async def cb_adm_broadcast(callback: CallbackQuery, state: FSMContext) -> None:
    if not _is_admin(callback.from_user.id):
        return
    await state.set_state(AdminFSM.waiting_broadcast_text)
    await callback.message.edit_text(
        "📣 <b>ارسال اطلاعیه همگانی</b>\nمتن پیام همگانی را ارسال کنید (به همه کاربران ارسال می‌شود):",
        reply_markup=get_cancel_fsm_keyboard("menu:admin"),
    )
    await callback.answer()


@router.message(AdminFSM.waiting_broadcast_text)
async def msg_adm_broadcast(
    message: Message, session: AsyncSession, state: FSMContext, bot: Bot
) -> None:
    if not _is_admin(message.from_user.id) or not message.text:
        return
    text = f"📣 <b>اطلاعیه رسمی مدیریت SALAM WAR</b>\n━━━━━━━━━━━━━━━━━━━━\n{message.text}"
    await state.clear()

    user_ids = list(
        (
            await session.execute(
                select(User.telegram_id).where(User.is_banned.is_(False))
            )
        ).scalars().all()
    )
    status_msg = await message.answer(f"⏳ در حال ارسال به {len(user_ids):,} بازیکن...")

    sent = 0
    failed = 0
    for tg_id in user_ids:
        try:
            await bot.send_message(tg_id, text)
            sent += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 0.5)
            try:
                await bot.send_message(tg_id, text)
                sent += 1
            except Exception:
                failed += 1
        except (TelegramForbiddenError, Exception):
            failed += 1
        await asyncio.sleep(0.05)

    await _log_admin(session, message.from_user.id, "broadcast", f"sent={sent} failed={failed}")
    await session.commit()
    await status_msg.edit_text(
        f"✅ <b>ارسال همگانی پایان یافت!</b>\nموفق: <b>{sent:,}</b> | ناموفق: <b>{failed:,}</b>",
        reply_markup=_admin_hub_kb(),
    )


@router.callback_query(F.data == "adm:backup")
async def cb_adm_backup(callback: CallbackQuery, bot: Bot) -> None:
    if not _is_admin(callback.from_user.id):
        return
    await callback.answer("💾 در حال تهیه بکاپ دیتابیس...")
    try:
        filename, data = await create_database_backup_bytes()
        doc = BufferedInputFile(data, filename=filename)
        await callback.message.answer_document(
            document=doc, caption=f"💾 بکاپ آنی دیتابیس SALAM WAR\n<code>{filename}</code>"
        )
        if settings.BACKUP_CHANNEL_ID:
            await bot.send_document(
                settings.BACKUP_CHANNEL_ID,
                document=BufferedInputFile(data, filename=filename),
                caption=f"💾 بکاپ دستی توسط ادمین {callback.from_user.id}",
            )
    except Exception as exc:
        await callback.message.answer(f"❌ خطا در تهیه بکاپ: <code>{exc}</code>")