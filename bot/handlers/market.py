import math

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.keyboards.market import (
    get_category_items_keyboard,
    get_inventory_item_keyboard,
    get_inventory_list_keyboard,
    get_item_buy_keyboard,
    get_market_hub_keyboard,
    get_sell_confirm_keyboard,
)
from bot.services.economy_service import get_setting_float
from bot.services.market_service import (
    MarketError,
    buy_equipment,
    calc_unit_power,
    calc_unit_resale,
    calc_upgrade_cost,
    get_catalog_by_category,
    get_user_inventory,
    get_user_owned_count,
    sell_equipment,
    upgrade_equipment_unit,
)
from db.models import (
    CATEGORY_LABELS,
    EQUIP_STATUS_LABELS,
    EquipmentCatalog,
    EquipmentStatus,
    User,
    UserEquipment,
)

router = Router(name="market_router")


def _power_str(atk: int, dfn: int) -> str:
    parts = []
    if atk > 0:
        parts.append(f"⚔️ حمله: <b>{atk:,}</b>")
    if dfn > 0:
        parts.append(f"🛡️ دفاع: <b>{dfn:,}</b>")
    return " | ".join(parts) if parts else "۰"


@router.callback_query(F.data == "menu:market")
async def cb_market_hub(callback: CallbackQuery, db_user: User | None) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    text = (
        f"🛒 <b>فروشگاه تسلیحات نظامی SALAM WAR</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 موجودی آزاد شما: <b>{db_user.salam_coin:,} SC</b>\n"
        f"⚔️ قدرت حمله شخصی: <b>{db_user.personal_attack:,}</b>\n"
        f"🛡️ قدرت دفاع شخصی: <b>{db_user.personal_defense:,}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>موشک‌ها:</b> قدرت تهاجمی بالا برای عملیات حمله\n"
        f"• <b>جنگنده‌ها:</b> چندمنظوره (تهاجمی + پشتیبانی دفاعی)\n"
        f"• <b>پدافندها:</b> تقویت قدرت دفاعی قبیله\n\n"
        f"دسته مورد نظر یا انبار تسلیحات خود را انتخاب کنید:"
    )
    try:
        await callback.message.edit_text(text, reply_markup=get_market_hub_keyboard())
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("mkt:cat:"))
async def cb_market_category(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    category = callback.data.split(":")[2]
    items = await get_catalog_by_category(session, category)
    if not items:
        await callback.answer("تجهیزی در این دسته یافت نشد.", show_alert=True)
        return

    cat_title = CATEGORY_LABELS.get(category, category)
    lines = [
        f"🛒 <b>فروشگاه — {cat_title}</b>\n"
        f"💰 موجودی شما: <b>{db_user.salam_coin:,} SC</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    ]
    for item in items:
        lines.append(
            f"🔹 <b>{item.name}</b> (رده {item.tier}) — 💵 <b>{item.buy_price:,} SC</b>\n"
            f"   └ {_power_str(item.base_attack, item.base_defense)}"
        )

    try:
        await callback.message.edit_text(
            "\n".join(lines),
            reply_markup=get_category_items_keyboard(items),
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("mkt:item:"))
async def cb_market_item_detail(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    catalog_id = int(callback.data.split(":")[2])
    item = await session.get(EquipmentCatalog, catalog_id)
    if not item or not item.is_active:
        await callback.answer("این تجهیز در دسترس نیست.", show_alert=True)
        return

    owned = await get_user_owned_count(session, db_user.id, item.id)
    cat_title = CATEGORY_LABELS.get(item.category, item.category)

    text = (
        f"🎯 <b>مشخصات تجهیز: {item.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📂 دسته: <b>{cat_title}</b> | رده: <b>{item.tier}</b>\n"
        f"💵 قیمت خرید: <b>{item.buy_price:,} SC</b>\n"
        f"💸 ارزش فروش مجدد (سطح ۱): <b>{item.resale_price:,} SC</b>\n"
        f"⚡ قدرت پایه: {_power_str(item.base_attack, item.base_defense)}\n"
        f"⬆️ سقف ارتقا: <b>سطح {item.max_level}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🎒 موجودی فعلی شما از این تجهیز: <b>{owned:,} عدد</b>\n"
        f"💰 موجودی کیف پول: <b>{db_user.salam_coin:,} SC</b>"
    )
    try:
        await callback.message.edit_text(text, reply_markup=get_item_buy_keyboard(item))
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("mkt:buy:"))
async def cb_market_buy(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    parts = callback.data.split(":")
    catalog_id = int(parts[2])
    qty = int(parts[3])

    try:
        res = await buy_equipment(session, db_user.id, catalog_id, qty)
    except MarketError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await session.refresh(db_user)
    item = await session.get(EquipmentCatalog, catalog_id)
    owned = await get_user_owned_count(session, db_user.id, catalog_id)

    await callback.answer(
        f"✅ {res['quantity']} عدد {res['name']} خریداری شد! (-{res['total_cost']:,} SC)",
        show_alert=True,
    )

    if item:
        cat_title = CATEGORY_LABELS.get(item.category, item.category)
        text = (
            f"✅ <b>خرید موفق: {res['quantity']} عدد {res['name']}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"📂 دسته: <b>{cat_title}</b> | رده: <b>{item.tier}</b>\n"
            f"💵 قیمت واحد: <b>{item.buy_price:,} SC</b>\n"
            f"⚡ قدرت پایه: {_power_str(item.base_attack, item.base_defense)}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🎒 موجودی جدید شما از این تجهیز: <b>{owned:,} عدد</b>\n"
            f"💰 موجودی کیف پول: <b>{res['balance']:,} SC</b>\n"
            f"⚔️ حمله شخصی: <b>{res['personal_attack']:,}</b> | 🛡️ دفاع شخصی: <b>{res['personal_defense']:,}</b>"
        )
        try:
            await callback.message.edit_text(text, reply_markup=get_item_buy_keyboard(item))
        except TelegramBadRequest:
            pass


# ────────────────── انبار تسلیحات بازیکن ──────────────────
@router.callback_query(F.data.startswith("inv:list:"))
async def cb_inventory_list(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    page = max(1, int(callback.data.split(":")[2]))
    per_page = 8
    stacks, total = await get_user_inventory(session, db_user.id, page, per_page)

    if total == 0:
        await callback.answer(
            "انبار تسلیحات شما خالی است! ابتدا از فروشگاه تجهیز خریداری کنید.",
            show_alert=True,
        )
        return

    step_pct = await get_setting_float(session, "upgrade_power_step_percent", 20.0)
    total_pages = max(1, math.ceil(total / per_page))

    lines = [
        f"🎒 <b>انبار تسلیحات شخصی شما</b>\n"
        f"⚔️ حمله کل: <b>{db_user.personal_attack:,}</b> | 🛡️ دفاع کل: <b>{db_user.personal_defense:,}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"برای ارتقا یا فروش، روی هر ردیف کلیک کنید:"
    ]
    for st in stacks:
        atk = calc_unit_power(st.catalog.base_attack, st.level, step_pct) * st.quantity
        dfn = calc_unit_power(st.catalog.base_defense, st.level, step_pct) * st.quantity
        st_label = EQUIP_STATUS_LABELS.get(st.status, st.status)
        lines.append(
            f"• <b>{st.catalog.name}</b> (سطح {st.level}) × <b>{st.quantity}</b>\n"
            f"  └ {st_label} | {_power_str(atk, dfn)}"
        )

    try:
        await callback.message.edit_text(
            "\n".join(lines),
            reply_markup=get_inventory_list_keyboard(stacks, page, total_pages),
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


async def _render_inventory_item(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
    stack_id: int,
    banner: str = "",
) -> None:
    st = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.id == stack_id,
                UserEquipment.user_id == db_user.id,
                UserEquipment.is_shared.is_(False),
            )
        )
    ).scalar_one_or_none()

    if not st or st.quantity < 1:
        await callback.answer("این تجهیز دیگر در انبار موجود نیست.", show_alert=True)
        return

    step_pct = await get_setting_float(session, "upgrade_power_step_percent", 20.0)
    cost_mult = await get_setting_float(session, "upgrade_cost_multiplier", 0.45)

    unit_atk = calc_unit_power(st.catalog.base_attack, st.level, step_pct)
    unit_def = calc_unit_power(st.catalog.base_defense, st.level, step_pct)
    unit_resale = calc_unit_resale(st.catalog.resale_price, st.level)

    upgrade_cost = None
    next_info = "🏆 حداکثر سطح ارتقا"
    if st.level < st.catalog.max_level:
        upgrade_cost = calc_upgrade_cost(st.catalog.buy_price, st.level, cost_mult)
        next_atk = calc_unit_power(st.catalog.base_attack, st.level + 1, step_pct)
        next_def = calc_unit_power(st.catalog.base_defense, st.level + 1, step_pct)
        next_info = (
            f"سطح {st.level + 1} ({_power_str(next_atk, next_def)}) — هزینه: <b>{upgrade_cost:,} SC</b>"
        )

    header = f"{banner}\n━━━━━━━━━━━━━━━━━━━━\n" if banner else ""
    text = (
        f"{header}"
        f"🔧 <b>مدیریت تجهیز: {st.catalog.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📌 وضعیت: <b>{EQUIP_STATUS_LABELS.get(st.status, st.status)}</b>\n"
        f"📊 سطح فعلی: <b>{st.level} / {st.catalog.max_level}</b> | تعداد: <b>{st.quantity:,} عدد</b>\n"
        f"⚡ قدرت هر واحد: {_power_str(unit_atk, unit_def)}\n"
        f"💥 قدرت مجموع این ردیف: {_power_str(unit_atk * st.quantity, unit_def * st.quantity)}\n"
        f"💸 ارزش فروش هر واحد: <b>{unit_resale:,} SC</b>\n"
        f"⬆️ ارتقای بعدی: {next_info}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💰 موجودی آزاد شما: <b>{db_user.salam_coin:,} SC</b>"
    )
    try:
        await callback.message.edit_text(
            text,
            reply_markup=get_inventory_item_keyboard(st, upgrade_cost),
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.startswith("inv:item:"))
async def cb_inventory_item(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return
    stack_id = int(callback.data.split(":")[2])
    await _render_inventory_item(callback, session, db_user, stack_id)
    await callback.answer()


@router.callback_query(F.data.startswith("inv:upg:"))
async def cb_inventory_upgrade(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    stack_id = int(callback.data.split(":")[2])
    try:
        res = await upgrade_equipment_unit(session, db_user.id, stack_id)
    except MarketError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await session.refresh(db_user)
    await callback.answer(
        f"⬆️ ۱ عدد {res['name']} به سطح {res['new_level']} ارتقا یافت!",
        show_alert=True,
    )
    await _render_inventory_item(
        callback,
        session,
        db_user,
        res["target_stack_id"],
        banner=f"✅ ارتقای {res['name']} به سطح {res['new_level']} انجام شد (-{res['cost']:,} SC)",
    )


@router.callback_query(F.data.startswith("inv:sell_ask:"))
async def cb_inventory_sell_ask(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    parts = callback.data.split(":")
    stack_id = int(parts[2])
    mode = parts[3]  # "one" یا "all"

    st = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.id == stack_id,
                UserEquipment.user_id == db_user.id,
                UserEquipment.is_shared.is_(False),
            )
        )
    ).scalar_one_or_none()

    if not st or st.status != EquipmentStatus.FREE.value:
        await callback.answer("این تجهیز قابل فروش نیست.", show_alert=True)
        return

    qty = st.quantity if mode == "all" else 1
    payout = calc_unit_resale(st.catalog.resale_price, st.level) * qty

    text = (
        f"💸 <b>تأیید فروش تسلیحات</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"تجهیز: <b>{st.catalog.name} (سطح {st.level})</b>\n"
        f"تعداد فروش: <b>{qty:,} عدد</b>\n"
        f"مبلغ واریزی به کیف پول شما: <b>{payout:,} SC</b>\n\n"
        f"آیا از فروش مطمئن هستید؟"
    )
    await callback.message.edit_text(
        text, reply_markup=get_sell_confirm_keyboard(st.id, mode)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("inv:sell_do:"))
async def cb_inventory_sell_do(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
) -> None:
    if db_user is None:
        return

    parts = callback.data.split(":")
    stack_id = int(parts[2])
    sell_all = parts[3] == "all"

    try:
        res = await sell_equipment(session, db_user.id, stack_id, sell_all=sell_all)
    except MarketError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await session.refresh(db_user)
    await callback.answer(
        f"✅ {res['sold_qty']} عدد {res['name']} فروخته شد (+{res['payout']:,} SC)",
        show_alert=True,
    )

    if res["remaining"] > 0:
        await _render_inventory_item(
            callback,
            session,
            db_user,
            stack_id,
            banner=f"💸 {res['sold_qty']} عدد {res['name']} به مبلغ {res['payout']:,} SC فروخته شد.",
        )
    else:
        await callback.message.edit_text(
            f"✅ <b>فروش انجام شد!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"فروش <b>{res['sold_qty']} عدد {res['name']} (سطح {res['level']})</b>\n"
            f"💵 مبلغ دریافتی: <b>+{res['payout']:,} SC</b>\n"
            f"💰 موجودی جدید شما: <b>{res['balance']:,} SC</b>",
            reply_markup=get_market_hub_keyboard(),
        )