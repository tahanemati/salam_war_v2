import asyncio
import html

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
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.keyboards.inline import get_cancel_fsm_keyboard
from bot.keyboards.main_menu import get_back_to_main_keyboard
from bot.services.economy_service import (
    find_user_by_identifier,
    get_setting_int,
    get_tribe_tech_bonuses,
    get_tribe_territory_bonuses,
    get_user_financial_summary,
)
from bot.services.progression_service import (
    get_military_rank,
    get_referral_count,
    is_battlepass_active,
)
from bot.services.tribe_service import (
    TRIBE_TECH_CATALOG,
    TribeError,
    activate_emergency_shield,
    buy_shared_defense_equipment,
    calc_tech_upgrade_cost,
    get_tribe_shared_equipment,
    get_tribe_upgrades_map,
    repair_tribe_base,
    set_tribe_pinned_order,
    trigger_tribe_emergency_ping,
    upgrade_tribe_tech,
)
from db.models import (
    ROLE_LABELS,
    EquipmentCatalog,
    TribeStatus,
    User,
    UserRole,
)

router = Router(name="profile_router")

MAX_DEPUTIES = 3
DEPUTIES_PAGE_SIZE = 8
MEMBERS_PAGE_SIZE = 10


class CommanderFSM(StatesGroup):
    waiting_deputy_query = State()
    waiting_pinned_order = State()
    waiting_ping_text = State()


def to_jalali_str(dt) -> str:
    jdt = jdatetime.datetime.fromgregorian(datetime=dt.replace(tzinfo=None))
    return jdt.strftime("%Y/%m/%d - %H:%M")


def _is_leader(user: User | None) -> bool:
    return user is not None and user.role in (
        UserRole.COMMANDER.value,
        UserRole.DEPUTY.value,
    )


async def _build_deputies_view(
    session: AsyncSession, db_user: User, page: int
) -> tuple[str, InlineKeyboardMarkup]:
    total = int(
        (
            await session.execute(
                select(func.count(User.id)).where(
                    User.tribe_id == db_user.tribe_id,
                    User.id != db_user.id,
                    User.role != UserRole.COMMANDER.value,
                )
            )
        ).scalar_one()
    )

    deputy_count = int(
        (
            await session.execute(
                select(func.count(User.id)).where(
                    User.tribe_id == db_user.tribe_id,
                    User.role == UserRole.DEPUTY.value,
                )
            )
        ).scalar_one()
    )

    role_order = case((User.role == UserRole.DEPUTY.value, 0), else_=1)
    members = list(
        (
            await session.execute(
                select(User)
                .where(
                    User.tribe_id == db_user.tribe_id,
                    User.id != db_user.id,
                    User.role != UserRole.COMMANDER.value,
                )
                .order_by(
                    role_order,
                    (User.personal_attack + User.personal_defense).desc(),
                    User.id.asc(),
                )
                .offset(page * DEPUTIES_PAGE_SIZE)
                .limit(DEPUTIES_PAGE_SIZE)
            )
        ).scalars().all()
    )

    builder = InlineKeyboardBuilder()
    for m in members:
        short_name = m.full_name[:22]
        if m.role == UserRole.DEPUTY.value:
            btn_text = f"🎖 {short_name} (❌ عزل معاون)"
        else:
            btn_text = f"🪖 {short_name} (⬆️ انتصاب معاون)"
        builder.button(text=btn_text, callback_data=f"cmd:tog_dep:{m.id}:{page}")
    builder.adjust(1)

    nav = []
    if page > 0:
        nav.append(
            InlineKeyboardButton(text="⬅️ قبلی", callback_data=f"cmd:deputies:{page - 1}")
        )
    if (page + 1) * DEPUTIES_PAGE_SIZE < total:
        nav.append(
            InlineKeyboardButton(text="بعدی ➡️", callback_data=f"cmd:deputies:{page + 1}")
        )
    if nav:
        builder.row(*nav)

    builder.row(
        InlineKeyboardButton(
            text="🔎 جستجو با آیدی/یوزرنیم", callback_data="cmd:deputy_search"
        )
    )
    builder.row(
        InlineKeyboardButton(text="🔙 بازگشت به پنل فرمانده", callback_data="cmd:panel")
    )

    total_pages = max(1, (total + DEPUTIES_PAGE_SIZE - 1) // DEPUTIES_PAGE_SIZE)
    text = (
        f"🎖 <b>مدیریت معاون‌های {db_user.tribe.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"تعداد معاون‌های فعال: <b>{deputy_count} / {MAX_DEPUTIES}</b>\n"
        f"صفحه <b>{page + 1}</b> از <b>{total_pages}</b>\n\n"
        f"روی نام هر عضو کلیک کنید تا به سمت <b>معاون</b> منصوب یا از آن عزل شود:"
    )
    return text, builder.as_markup()


@router.callback_query(F.data == "menu:profile")
async def cb_profile(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    summary = await get_user_financial_summary(session, db_user.id)
    refs = await get_referral_count(session, db_user.id)
    rank = get_military_rank(db_user.xp)
    next_xp_txt = (
        f"تا درجه بعد: <b>{rank['next_xp'] - db_user.xp:,} XP</b>"
        if rank["next_xp"] is not None
        else "🏆 بالاترین درجه نظامی"
    )
    vip_txt = "👑 <b>فعال (VIP)</b>" if is_battlepass_active(db_user) else "غیرفعال"
    medal_line = f"🏅 مدال افتخار: <b>{db_user.medal_badge}</b>\n" if db_user.medal_badge else ""

    safe_name = html.escape(db_user.full_name)
    role_text = ROLE_LABELS.get(db_user.role, "سرباز رسمی")
    join_date = to_jalali_str(db_user.created_at)

    text = (
        f"👤 <b>پروفایل اختصاصی بازیکن</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏷 نام: <b>{safe_name}</b>\n"
        f"{medal_line}"
        f"🆔 شناسه عددی: <code>{db_user.telegram_id}</code>\n"
        f"🏰 قبیله: <b>{db_user.tribe.name}</b> | 🎖 سمت: <b>{role_text}</b>\n"
        f"{rank['icon']} درجه نظامی: <b>{rank['title']}</b> (XP: <b>{db_user.xp:,}</b> | {next_xp_txt})\n"
        f"   └ بونوس درجه: <b>+{rank['attack_bonus_pct']}% حمله</b> | <b>+{rank['income_bonus_pct']}% درآمد</b>\n"
        f"🎟️ بتل‌پس: {vip_txt} | 🔥 استریک: <b>{db_user.streak_days} روز</b> | 🤝 دعوت‌ها: <b>{refs}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 موجودی آزاد: <b>{db_user.salam_coin:,} SC</b>\n"
        f"🏦 سپرده بانکی: <b>{summary['bank_locked']:,} SC</b>\n"
        f"📚 کتاب‌کار سلام فعال: <b>{summary['active_workbooks']} عدد</b> ({summary['workbook_locked']:,} SC)\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"⚔️ قدرت حمله شخصی: <b>{db_user.personal_attack:,}</b>\n"
        f"🛡️ قدرت دفاع شخصی: <b>{db_user.personal_defense:,}</b>\n"
        f"📊 عملیات‌ها: <b>{db_user.operations_count:,}</b> | "
        f"🏆 <b>{db_user.wins:,}</b> | 💀 <b>{db_user.losses:,}</b>\n"
        f"📅 عضویت: <b>{join_date}</b>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎟️ بتل‌پس VIP", callback_data="menu:battlepass"),
                InlineKeyboardButton(text="🤝 لینک دعوت من", callback_data="eco:referral"),
            ],
            [InlineKeyboardButton(text="🏠 بازگشت به منوی اصلی", callback_data="menu:main")],
        ]
    )
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data == "menu:tribe")
async def cb_tribe(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    tribe = db_user.tribe
    members_count = (
        await session.execute(
            select(func.count(User.id)).where(User.tribe_id == tribe.id)
        )
    ).scalar_one()

    commander = (
        await session.execute(
            select(User).where(
                User.tribe_id == tribe.id,
                User.role == UserRole.COMMANDER.value,
            )
        )
    ).scalar_one_or_none()
    commander_name = html.escape(commander.full_name) if commander else "تعیین نشده"

    deputies = list(
        (
            await session.execute(
                select(User)
                .where(
                    User.tribe_id == tribe.id,
                    User.role == UserRole.DEPUTY.value,
                )
                .order_by(User.id)
            )
        ).scalars().all()
    )
    deputies_text = (
        "، ".join(html.escape(d.full_name) for d in deputies)
        if deputies
        else "تعیین نشده"
    )

    terr_b = await get_tribe_territory_bonuses(session, tribe.id)
    tech_b = await get_tribe_tech_bonuses(session, tribe.id)
    shared_items = await get_tribe_shared_equipment(session, tribe.id)
    shared_qty = sum(s.quantity for s in shared_items)

    status_text = (
        "🟢 فعال"
        if tribe.status == TribeStatus.ACTIVE.value
        else "🔴 سقوط‌کرده"
    )
    pin_block = (
        f"📌 <b>دستور عملیاتی فرمانده:</b>\n<i>{html.escape(tribe.pinned_order)}</i>\n━━━━━━━━━━━━━━━━━━━━\n"
        if tribe.pinned_order
        else ""
    )

    text = (
        f"🏰 <b>پروفایل قبیله {tribe.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{pin_block}"
        f"📡 وضعیت: <b>{status_text}</b> | 🎨 رنگ: <b>{tribe.color_name}</b>\n"
        f"👑 فرمانده: <b>{commander_name}</b>\n"
        f"🎖 معاون‌ها: <b>{deputies_text}</b>\n"
        f"👥 تعداد اعضا: <b>{members_count:,} نفر</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"❤️ پایداری پایگاه: <b>{tribe.base_hp:,} / {tribe.max_hp:,}</b>\n"
        f"🏦 خزانه مشترک: <b>{tribe.treasury:,} SC</b> | 🏛️ دفاع مشترک: <b>{shared_qty} واحد</b>\n"
        f"⚔️ حمله کل: <b>{tribe.attack_power:,}</b> | 🛡️ دفاع کل: <b>{tribe.defense_power:,}</b>\n"
        f"✨ بونوس‌های فعال قبیله: "
        f"⚔️+{terr_b['attack'] + tech_b['attack']}% | "
        f"🛡️+{terr_b['defense'] + tech_b['defense']}% | "
        f"💰+{terr_b['income'] + tech_b['income']}%\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏆 پیروزی: <b>{tribe.wins:,}</b> | 💀 شکست: <b>{tribe.losses:,}</b> | ⭐ امتیاز: <b>{tribe.total_score:,}</b>"
    )

    rows = []
    if db_user.role == UserRole.COMMANDER.value:
        rows.append(
            [InlineKeyboardButton(text="👑 ورود به پنل فرمانده", callback_data="cmd:panel")]
        )
    elif db_user.role == UserRole.DEPUTY.value:
        rows.append(
            [InlineKeyboardButton(text="🎖 ورود به پنل معاون", callback_data="cmd:panel")]
        )
    rows.append(
        [
            InlineKeyboardButton(text="🔬 فناوری‌های قبیله", callback_data="trb:tech_menu"),
            InlineKeyboardButton(text="🏛️ زرادخانه مشترک", callback_data="trb:shared_menu"),
        ]
    )
    rows.append(
        [InlineKeyboardButton(text="🏠 بازگشت به منوی اصلی", callback_data="menu:main")]
    )

    try:
        await callback.message.edit_text(
            text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


# ════════════════════ پنل فرمانده و معاون قبیله ════════════════════


def _commander_panel_kb(is_commander: bool) -> InlineKeyboardMarkup:
    rows = []
    if is_commander:
        rows.append(
            [
                InlineKeyboardButton(
                    text="🎖 مدیریت معاون‌ها",
                    callback_data="cmd:deputies:0",
                ),
                InlineKeyboardButton(
                    text="🔎 جستجوی معاون",
                    callback_data="cmd:deputy_search",
                ),
            ]
        )
    rows.extend(
        [
            [
                InlineKeyboardButton(text="🔧 تعمیر پایگاه (HP)", callback_data="trb:repair_menu"),
                InlineKeyboardButton(text="🔰 سپر اضطراری", callback_data="trb:shield"),
            ],
            [
                InlineKeyboardButton(text="🏛️ زرادخانه مشترک", callback_data="trb:shared_menu"),
                InlineKeyboardButton(text="🔬 فناوری‌ها (Tech)", callback_data="trb:tech_menu"),
            ],
            [
                InlineKeyboardButton(text="📌 دستور پین‌شده", callback_data="trb:pin_ask"),
                InlineKeyboardButton(text="📣 فراخوان اعضا", callback_data="trb:ping_ask"),
            ],
            [
                InlineKeyboardButton(text="⚔️ حمله گروهی", callback_data="menu:attack"),
                InlineKeyboardButton(text="🗺️ تصرف قلمرو", callback_data="map:neutral"),
            ],
            [
                InlineKeyboardButton(text="🤝 دیپلماسی", callback_data="menu:diplomacy"),
                InlineKeyboardButton(text="📰 بیانیه رسمی", callback_data="menu:media"),
            ],
            [
                InlineKeyboardButton(text="👥 لیست اعضا", callback_data="cmd:members:0"),
                InlineKeyboardButton(text="🏰 پروفایل قبیله", callback_data="menu:tribe"),
            ],
            [
                InlineKeyboardButton(text="🏠 بازگشت به منوی اصلی", callback_data="menu:main"),
            ],
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "cmd:panel")
async def cb_commander_panel(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext | None = None,
) -> None:
    if not _is_leader(db_user):
        await callback.answer(
            "⛔ این پنل فقط برای فرمانده و معاون قبیله فعال است.", show_alert=True
        )
        return

    if state:
        await state.clear()

    tribe = db_user.tribe
    members_count = int(
        (
            await session.execute(
                select(func.count(User.id)).where(User.tribe_id == tribe.id)
            )
        ).scalar_one()
    )
    deputies = list(
        (
            await session.execute(
                select(User)
                .where(
                    User.tribe_id == tribe.id,
                    User.role == UserRole.DEPUTY.value,
                )
                .order_by(User.id)
            )
        ).scalars().all()
    )
    deputies_lines = (
        "\n".join(
            f"   • <b>{html.escape(d.full_name)}</b> (@{d.username or '-'})"
            for d in deputies
        )
        if deputies
        else "   • هنوز معاونی انتخاب نشده است."
    )

    is_commander = db_user.role == UserRole.COMMANDER.value
    title = "👑 <b>پنل فرمانده قبیله</b>" if is_commander else "🎖 <b>پنل معاون قبیله</b>"

    text = (
        f"{title} — <b>{tribe.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏦 خزانه قبیله: <b>{tribe.treasury:,} SC</b>\n"
        f"❤️ پایداری پایگاه: <b>{tribe.base_hp:,} / {tribe.max_hp:,}</b>\n"
        f"⚔️ حمله کل: <b>{tribe.attack_power:,}</b> | 🛡️ دفاع کل: <b>{tribe.defense_power:,}</b>\n"
        f"👥 کل اعضا: <b>{members_count:,} نفر</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🎖 <b>معاون‌های فعلی ({len(deputies)}/{MAX_DEPUTIES}):</b>\n"
        f"{deputies_lines}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"از دکمه‌های زیر خزانه، فناوری‌ها و عملیات قبیله را مدیریت کنید:"
    )

    kb = _commander_panel_kb(is_commander)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=kb)
    await callback.answer()


# ════════════════════ مدیریت خزانه: تعمیر، سپر، زرادخانه مشترک و فناوری ════════════════════


@router.callback_query(F.data == "trb:repair_menu")
async def cb_trb_repair_menu(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if not _is_leader(db_user):
        await callback.answer("⛔ فقط فرمانده و معاون مجاز هستند.", show_alert=True)
        return
    tribe = db_user.tribe
    cost_10 = await get_setting_int(session, "tribe_repair_cost_per_10hp", 50)
    missing = max(0, tribe.max_hp - tribe.base_hp)
    full_cost = int((missing * cost_10 + 9) // 10) if missing > 0 else 0

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"🔧 +100 HP ({cost_10 * 10:,} SC)", callback_data="trb:repair_do:100"),
                InlineKeyboardButton(text=f"🔧 +300 HP ({cost_10 * 30:,} SC)", callback_data="trb:repair_do:300"),
            ],
            [
                InlineKeyboardButton(
                    text=f"❤️ تعمیر کامل تا {tribe.max_hp:,} HP (~{full_cost:,} SC)",
                    callback_data="trb:repair_do:full",
                )
            ],
            [InlineKeyboardButton(text="🔙 پنل فرمانده", callback_data="cmd:panel")],
        ]
    )
    await callback.message.edit_text(
        f"🔧 <b>تعمیر پایگاه قبیله {tribe.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"❤️ پایداری فعلی: <b>{tribe.base_hp:,} / {tribe.max_hp:,} HP</b> (خسارت: {missing:,})\n"
        f"🏦 موجودی خزانه: <b>{tribe.treasury:,} SC</b>\n"
        f"💵 تعرفه تعمیر: <b>{cost_10:,} SC</b> به ازای هر ۱۰ واحد HP",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("trb:repair_do:"))
async def cb_trb_repair_do(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if not _is_leader(db_user):
        return
    raw = callback.data.split(":")[2]
    amount = None if raw == "full" else int(raw)
    try:
        res = await repair_tribe_base(session, db_user.id, amount)
    except TribeError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await session.refresh(db_user.tribe)
    await callback.answer(
        f"✅ +{res['repaired_hp']:,} HP تعمیر شد! (-{res['cost']:,} SC از خزانه)",
        show_alert=True,
    )
    await cb_trb_repair_menu(callback, session, db_user)


@router.callback_query(F.data == "trb:shield")
async def cb_trb_shield(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if not _is_leader(db_user):
        await callback.answer("⛔ فقط فرمانده و معاون مجاز هستند.", show_alert=True)
        return
    try:
        res = await activate_emergency_shield(session, db_user.id)
    except TribeError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await session.refresh(db_user.tribe)
    await callback.answer(
        f"🔰 سپر اضطراری {res['hours']} ساعته فعال شد! (-{res['cost']:,} SC از خزانه)",
        show_alert=True,
    )
    await cb_commander_panel(callback, session, db_user)


@router.callback_query(F.data == "trb:tech_menu")
async def cb_trb_tech_menu(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    tribe = db_user.tribe
    levels = await get_tribe_upgrades_map(session, tribe.id)
    is_ldr = _is_leader(db_user)

    builder = InlineKeyboardBuilder()
    lines = [
        f"🔬 <b>مرکز پژوهش و فناوری قبیله {tribe.name}</b>\n"
        f"🏦 خزانه قبیله: <b>{tribe.treasury:,} SC</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    ]
    for code, info in TRIBE_TECH_CATALOG.items():
        lvl = levels.get(code, 0)
        if lvl < info["max_level"]:
            cost = calc_tech_upgrade_cost(code, lvl)
            cost_str = f"ارتقا به سطح {lvl + 1}: <b>{cost:,} SC</b>"
            if is_ldr:
                builder.button(
                    text=f"⬆️ {info['title']} (Lv.{lvl}→{lvl + 1} | {cost:,} SC)",
                    callback_data=f"trb:tech_up:{code}",
                )
        else:
            cost_str = "🏆 <b>حداکثر سطح</b>"
        lines.append(
            f"• <b>{info['title']}</b> — سطح <b>{lvl}/{info['max_level']}</b>\n"
            f"   └ {info['desc']} | {cost_str}"
        )

    builder.adjust(1)
    if is_ldr:
        builder.row(InlineKeyboardButton(text="🔙 پنل فرمانده", callback_data="cmd:panel"))
    builder.row(InlineKeyboardButton(text="🏰 پروفایل قبیله", callback_data="menu:tribe"))

    await callback.message.edit_text("\n".join(lines), reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("trb:tech_up:"))
async def cb_trb_tech_up(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if not _is_leader(db_user):
        await callback.answer("⛔ فقط فرمانده و معاون مجاز به ارتقای فناوری هستند.", show_alert=True)
        return
    code = callback.data.split(":")[2]
    try:
        res = await upgrade_tribe_tech(session, db_user.id, code)
    except TribeError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await session.refresh(db_user.tribe)
    await callback.answer(
        f"🔬 {res['title']} به سطح {res['new_level']} ارتقا یافت! (-{res['cost']:,} SC)",
        show_alert=True,
    )
    await cb_trb_tech_menu(callback, session, db_user)


@router.callback_query(F.data == "trb:shared_menu")
async def cb_trb_shared_menu(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    tribe = db_user.tribe
    shared = await get_tribe_shared_equipment(session, tribe.id)
    is_ldr = _is_leader(db_user)

    lines = [
        f"🏛️ <b>زرادخانه دفاع مشترک قبیله {tribe.name}</b>\n"
        f"🏦 خزانه قبیله: <b>{tribe.treasury:,} SC</b> | 🛡️ دفاع کل: <b>{tribe.defense_power:,}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    ]
    if not shared:
        lines.append("هنوز هیچ تجهیز دفاعی مشترکی از خزانه خریداری نشده است.")
    else:
        for st in shared:
            lines.append(
                f"• 🛡️ <b>{st.catalog.name}</b> × <b>{st.quantity}</b> "
                f"(دفاع کل: {st.catalog.base_defense * st.quantity:,})"
            )

    builder = InlineKeyboardBuilder()
    if is_ldr:
        lines.append("\n🛒 <b>خرید تجهیز دفاعی مشترک از خزانه قبیله:</b>")
        catalog_items = list(
            (
                await session.execute(
                    select(EquipmentCatalog)
                    .where(
                        EquipmentCatalog.is_active.is_(True),
                        EquipmentCatalog.base_defense > 0,
                    )
                    .order_by(EquipmentCatalog.buy_price)
                )
            ).scalars().all()
        )
        for eq in catalog_items:
            builder.button(
                text=f"➕ {eq.name} (🛡️{eq.base_defense} | {eq.buy_price:,} SC)",
                callback_data=f"trb:sh_buy:{eq.id}",
            )
        builder.adjust(2)
        builder.row(InlineKeyboardButton(text="🔙 پنل فرمانده", callback_data="cmd:panel"))
    builder.row(InlineKeyboardButton(text="🏰 پروفایل قبیله", callback_data="menu:tribe"))

    await callback.message.edit_text("\n".join(lines), reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("trb:sh_buy:"))
async def cb_trb_shared_buy(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if not _is_leader(db_user):
        await callback.answer("⛔ فقط فرمانده و معاون مجاز هستند.", show_alert=True)
        return
    cat_id = int(callback.data.split(":")[2])
    try:
        res = await buy_shared_defense_equipment(session, db_user.id, cat_id, 1)
    except TribeError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await session.refresh(db_user.tribe)
    await callback.answer(
        f"✅ ۱× {res['name']} به دفاع مشترک اضافه شد! (دفاع کل: {res['tribe_defense']:,})",
        show_alert=True,
    )
    await cb_trb_shared_menu(callback, session, db_user)


# ════════════════════ دستور پین‌شده و فراخوان اضطراری فرمانده ════════════════════


@router.callback_query(F.data == "trb:pin_ask")
async def cb_trb_pin_ask(
    callback: CallbackQuery, db_user: User | None, state: FSMContext
) -> None:
    if not _is_leader(db_user):
        await callback.answer("⛔ فقط فرمانده و معاون مجاز هستند.", show_alert=True)
        return
    await state.set_state(CommanderFSM.waiting_pinned_order)
    current = (
        f"\nدستور فعلی:\n<i>{html.escape(db_user.tribe.pinned_order)}</i>\n"
        if db_user.tribe.pinned_order
        else ""
    )
    await callback.message.edit_text(
        f"📌 <b>ثبت دستور عملیاتی پین‌شده قبیله</b>\n"
        f"{current}\n"
        f"متن دستور را ارسال کنید تا در صفحه «🏰 قبیله من» برای همه اعضا نمایش داده شود "
        f"(برای پاک کردن، عدد <code>0</code> بفرستید):",
        reply_markup=get_cancel_fsm_keyboard("cmd:panel"),
    )
    await callback.answer()


@router.message(CommanderFSM.waiting_pinned_order)
async def msg_trb_pinned_order(
    message: Message,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if not _is_leader(db_user) or not message.text:
        await state.clear()
        return
    await state.clear()
    try:
        new_pin = await set_tribe_pinned_order(session, db_user.id, message.text)
    except TribeError as err:
        await message.answer(f"❌ {err}", reply_markup=_commander_panel_kb(db_user.role == UserRole.COMMANDER.value))
        return

    msg = "✅ دستور پین‌شده قبیله پاک شد." if not new_pin else f"📌 <b>دستور عملیاتی قبیله ثبت شد:</b>\n<i>{html.escape(new_pin)}</i>"
    await message.answer(
        msg, reply_markup=_commander_panel_kb(db_user.role == UserRole.COMMANDER.value)
    )


@router.callback_query(F.data == "trb:ping_ask")
async def cb_trb_ping_ask(
    callback: CallbackQuery, db_user: User | None, state: FSMContext
) -> None:
    if not _is_leader(db_user):
        await callback.answer("⛔ فقط فرمانده و معاون مجاز هستند.", show_alert=True)
        return
    await state.set_state(CommanderFSM.waiting_ping_text)
    await callback.message.edit_text(
        "📣 <b>فراخوان اضطراری اعضای قبیله</b>\n\n"
        "متن پیام فوری را بفرستید تا به پیوی تمام اعضای قبیله ارسال شود (کول‌داون: هر ۶ ساعت یک‌بار):",
        reply_markup=get_cancel_fsm_keyboard("cmd:panel"),
    )
    await callback.answer()


@router.message(CommanderFSM.waiting_ping_text)
async def msg_trb_ping_text(
    message: Message,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
    bot: Bot,
) -> None:
    if not _is_leader(db_user) or not message.text:
        await state.clear()
        return
    await state.clear()
    try:
        res = await trigger_tribe_emergency_ping(session, db_user.id, message.text)
    except TribeError as err:
        await message.answer(f"❌ {err}", reply_markup=_commander_panel_kb(db_user.role == UserRole.COMMANDER.value))
        return

    ping_msg = (
        f"🚨📣 <b>فراخوان فوری قبیله {res['tribe_name']}!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 از طرف: <b>{html.escape(res['sender_name'])}</b>\n\n"
        f"{html.escape(res['body'])}"
    )
    sent = 0
    for tg_id in res["member_tg_ids"]:
        try:
            await bot.send_message(tg_id, ping_msg)
            sent += 1
            await asyncio.sleep(0.04)
        except Exception:
            pass

    await message.answer(
        f"✅ فراخوان فوری برای <b>{sent:,} نفر</b> از اعضای قبیله ارسال شد!",
        reply_markup=_commander_panel_kb(db_user.role == UserRole.COMMANDER.value),
    )


# ════════════════════ مدیریت معاون‌ها و اعضای قبیله ════════════════════


@router.callback_query(F.data.startswith("cmd:deputies:"))
async def cb_cmd_deputies(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None or db_user.role != UserRole.COMMANDER.value:
        await callback.answer(
            "⛔ فقط فرمانده قبیله می‌تواند معاون انتخاب یا عزل کند.", show_alert=True
        )
        return

    page = max(0, int(callback.data.split(":")[2]))
    text, kb = await _build_deputies_view(session, db_user, page)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("cmd:tog_dep:"))
async def cb_cmd_toggle_deputy(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None or db_user.role != UserRole.COMMANDER.value:
        await callback.answer(
            "⛔ فقط فرمانده قبیله مجاز به تغییر معاون‌هاست.", show_alert=True
        )
        return

    parts = callback.data.split(":")
    target_id = int(parts[2])
    page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0

    target = (
        await session.execute(
            select(User).where(User.id == target_id).with_for_update()
        )
    ).scalar_one_or_none()

    if not target or target.tribe_id != db_user.tribe_id:
        await callback.answer("❌ این بازیکن عضو قبیله شما نیست.", show_alert=True)
        return
    if target.id == db_user.id or target.role == UserRole.COMMANDER.value:
        await callback.answer("❌ امکان تغییر سمت فرمانده وجود ندارد.", show_alert=True)
        return

    if target.role == UserRole.DEPUTY.value:
        target.role = UserRole.MEMBER.value
        await session.commit()
        notify_text = (
            f"📢 <b>اطلاعیه قبیله {db_user.tribe.name}</b>\n"
            f"سمت معاونت شما توسط فرمانده قبیله به پایان رسید و هم‌اکنون <b>سرباز رسمی</b> هستید."
        )
        alert_msg = f"✅ {target.full_name} از معاونت عزل شد."
    else:
        deputy_count = int(
            (
                await session.execute(
                    select(func.count(User.id)).where(
                        User.tribe_id == db_user.tribe_id,
                        User.role == UserRole.DEPUTY.value,
                    )
                )
            ).scalar_one()
        )
        if deputy_count >= MAX_DEPUTIES:
            await callback.answer(
                f"❌ حداکثر {MAX_DEPUTIES} معاون می‌توانید هم‌زمان داشته باشید! ابتدا یکی را عزل کنید.",
                show_alert=True,
            )
            return
        target.role = UserRole.DEPUTY.value
        await session.commit()
        notify_text = (
            f"🎖 <b>تبریک! شما معاون قبیله {db_user.tribe.name} شدید!</b>\n"
            f"فرمانده قبیله شما را به عنوان <b>معاون / سخنگو</b> منصوب کرد.\n"
            f"اکنون دسترسی پنل معاون، تعمیر پایگاه، فناوری‌ها، حمله گروهی و تصرف قلمرو برای شما فعال شده است (/start را بزنید)."
        )
        alert_msg = f"🎖 {target.full_name} به عنوان معاون قبیله منصوب شد!"

    try:
        await bot.send_message(target.telegram_id, notify_text)
    except Exception:
        pass

    await callback.answer(alert_msg, show_alert=True)
    text, kb = await _build_deputies_view(session, db_user, page)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "cmd:deputy_search")
async def cb_cmd_deputy_search(
    callback: CallbackQuery,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None or db_user.role != UserRole.COMMANDER.value:
        await callback.answer("⛔ فقط فرمانده قبیله مجاز است.", show_alert=True)
        return

    await state.set_state(CommanderFSM.waiting_deputy_query)
    await callback.message.edit_text(
        "🔎 <b>جستجوی عضو قبیله برای انتصاب/عزل معاون</b>\n\n"
        "شناسه عددی تلگرام یا یوزرنیم (مثلاً <code>@username</code>) یکی از اعضای قبیله خود را ارسال کنید:",
        reply_markup=get_cancel_fsm_keyboard("cmd:panel"),
    )
    await callback.answer()


@router.message(CommanderFSM.waiting_deputy_query)
async def msg_cmd_deputy_search(
    message: Message,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None or db_user.role != UserRole.COMMANDER.value or not message.text:
        await state.clear()
        return

    target = await find_user_by_identifier(session, message.text)
    await state.clear()

    if not target or target.tribe_id != db_user.tribe_id:
        await message.answer(
            "❌ بازیکنی با این مشخصات در قبیله شما یافت نشد.",
            reply_markup=_commander_panel_kb(True),
        )
        return

    if target.id == db_user.id or target.role == UserRole.COMMANDER.value:
        await message.answer(
            "❌ نمی‌توانید سمت خود فرمانده را تغییر دهید.",
            reply_markup=_commander_panel_kb(True),
        )
        return

    action_text = (
        "❌ عزل از معاونت"
        if target.role == UserRole.DEPUTY.value
        else "🎖 انتصاب به عنوان معاون"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=action_text, callback_data=f"cmd:tog_dep:{target.id}:0"
                )
            ],
            [InlineKeyboardButton(text="🔙 بازگشت به پنل فرمانده", callback_data="cmd:panel")],
        ]
    )
    await message.answer(
        f"👤 <b>عضو قبیله یافت شد:</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"نام: <b>{html.escape(target.full_name)}</b> (@{target.username or '-'})\n"
        f"سمت فعلی: <b>{ROLE_LABELS.get(target.role, target.role)}</b>\n"
        f"⚔️ حمله: <b>{target.personal_attack:,}</b> | 🛡️ دفاع: <b>{target.personal_defense:,}</b>",
        reply_markup=kb,
    )


@router.callback_query(F.data.startswith("cmd:members:"))
async def cb_cmd_members(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if not _is_leader(db_user):
        await callback.answer("⛔ دسترسی غیرمجاز.", show_alert=True)
        return

    page = max(0, int(callback.data.split(":")[2]))
    total = int(
        (
            await session.execute(
                select(func.count(User.id)).where(User.tribe_id == db_user.tribe_id)
            )
        ).scalar_one()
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
                .where(User.tribe_id == db_user.tribe_id)
                .order_by(
                    role_order,
                    (User.personal_attack + User.personal_defense).desc(),
                    User.id.asc(),
                )
                .offset(page * MEMBERS_PAGE_SIZE)
                .limit(MEMBERS_PAGE_SIZE)
            )
        ).scalars().all()
    )

    icons = {
        UserRole.COMMANDER.value: "👑",
        UserRole.DEPUTY.value: "🎖",
        UserRole.MEMBER.value: "🪖",
    }
    total_pages = max(1, (total + MEMBERS_PAGE_SIZE - 1) // MEMBERS_PAGE_SIZE)
    lines = [
        f"👥 <b>اعضای قبیله {db_user.tribe.name}</b> ({total:,} نفر | صفحه {page + 1}/{total_pages})\n━━━━━━━━━━━━━━━━━━━━"
    ]
    for idx, m in enumerate(members, start=page * MEMBERS_PAGE_SIZE + 1):
        ic = icons.get(m.role, "🪖")
        uname = f" @{m.username}" if m.username else ""
        rank = get_military_rank(m.xp)
        lines.append(
            f"{idx}. {ic}{rank['icon']} <b>{html.escape(m.full_name)}</b>{uname} — ⚔️{m.personal_attack:,} | 🛡️{m.personal_defense:,}"
        )

    rows = []
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ قبلی", callback_data=f"cmd:members:{page - 1}"))
    if (page + 1) * MEMBERS_PAGE_SIZE < total:
        nav.append(InlineKeyboardButton(text="بعدی ➡️", callback_data=f"cmd:members:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="🔙 بازگشت به پنل فرمانده", callback_data="cmd:panel")])

    try:
        await callback.message.edit_text(
            "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data == "menu:support")
async def cb_support(callback: CallbackQuery, db_user: User | None) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    text = (
        f"🛟 <b>پشتیبانی SALAM WAR</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"در صورت مشاهده باگ، مشکل مالی یا گزارش تخلف، شناسه عددی خود را برای مدیریت ارسال کنید:\n\n"
        f"🆔 شناسه شما: <code>{db_user.telegram_id}</code>\n"
        f"🏰 قبیله شما: <b>{db_user.tribe.name}</b>"
    )
    try:
        await callback.message.edit_text(
            text, reply_markup=get_back_to_main_keyboard()
        )
    except TelegramBadRequest:
        pass
    await callback.answer()