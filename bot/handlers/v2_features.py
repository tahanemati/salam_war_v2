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
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.keyboards.inline import get_cancel_fsm_keyboard
from bot.services.economy_service import ensure_utc, get_setting_int, utcnow
from bot.services.media_service import broadcast_news_to_channel
from bot.services.v2_features_service import (
    V2FeatureError,
    buy_black_market_listing,
    cancel_player_listing,
    claim_convoy_event,
    create_player_listing,
    get_spy_cost_for_user,
    list_active_world_events,
    list_black_market,
    run_spy_operation,
)
from db.models import (
    BlackMarketListing,
    EquipmentStatus,
    Tribe,
    User,
    UserEquipment,
)

router = Router(name="v2_features_router")


class BlackMarketFSM(StatesGroup):
    waiting_price = State()


# ════════════════════ ۱. عملیات جاسوسی ════════════════════


@router.callback_query(F.data.startswith("v2:spy:"))
async def cb_spy_ask(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    target_id = int(callback.data.split(":")[2])
    target = await session.get(Tribe, target_id)
    if not target:
        await callback.answer("قبیله هدف یافت نشد.", show_alert=True)
        return

    cost, is_vip = await get_spy_cost_for_user(session, db_user)
    detect_pct = await get_setting_int(session, "spy_detect_chance_percent", 25)
    vip_note = " (👑 با ۳۰٪ تخفیف بتل‌پس VIP!)" if is_vip else ""

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"🕵️ اعزام جاسوس ({cost:,} SC)",
                    callback_data=f"v2:spy_do:{target.id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔙 بازگشت به هدف", callback_data=f"atk:target:{target.id}"
                )
            ],
        ]
    )
    await callback.message.edit_text(
        f"🕵️ <b>عملیات جاسوسی علیه قبیله {target.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 هزینه اعزام جاسوس: <b>{cost:,} SC</b>{vip_note}\n"
        f"💰 موجودی آزاد شما: <b>{db_user.salam_coin:,} SC</b>\n"
        f"⏱ اعتبار گزارش برای کل قبیله: <b>۲ ساعت</b>\n"
        f"⚠️ احتمال لو رفتن به فرمانده دشمن: <b>{detect_pct}%</b>\n\n"
        f"با اجرای جاسوسی، قدرت دفاعی دقیق، خزانه و لیست پدافندهای مستقر دشمن برای کل قبیله شما آشکار می‌شود.",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("v2:spy_do:"))
async def cb_spy_do(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None:
        return
    target_id = int(callback.data.split(":")[2])
    try:
        res = await run_spy_operation(session, db_user.id, target_id)
    except V2FeatureError as err:
        await callback.answer(str(err), show_alert=True)
        return

    if res["was_detected"]:
        alert_txt = (
            f"🚨🕵️ <b>هشدار امنیتی! جاسوس دشمن شناسایی شد!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"جاسوسان قبیله <b>{res['attacker_tribe_name']}</b> اطلاعات دفاعی قبیله شما را رصد کردند!\n"
            f"<i>احتمال حمله قریب‌الوقوع وجود دارد — پدافندها را آماده کنید.</i>"
        )
        for tg_id in res["alert_tg_ids"]:
            try:
                await bot.send_message(tg_id, alert_txt)
            except Exception:
                pass

    p = res["payload"]
    def_lines = (
        "\n".join(f"   • 🛡️ {name}: <b>{qty}×</b>" for name, qty in p["def_items"])
        if p["def_items"]
        else "   • هیچ پدافندی مستقر نیست!"
    )
    detect_line = (
        "⚠️ <b>وضعیت عملیات:</b> جاسوس شناسایی شد و به فرمانده دشمن هشدار رفت!"
        if res["was_detected"]
        else "🟢 <b>وضعیت عملیات:</b> کاملاً مخفیانه انجام شد (دشمن متوجه نشد)."
    )

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⚔️ رفتن به صفحه حمله به هدف",
                    callback_data=f"atk:target:{target_id}",
                )
            ],
            [InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main")],
        ]
    )
    await callback.message.edit_text(
        f"🕵️ <b>گزارش محرمانه اطلاعاتی — {p['target_name']}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"❤️ پایداری پایگاه: <b>{p['base_hp']:,} / {p['max_hp']:,}</b>\n"
        f"🛡️ قدرت دفاعی دقیق: <b>{p['defense_power']:,}</b>\n"
        f"⚔️ کل توان تهاجمی: <b>{p['attack_power']:,}</b>\n"
        f"🏦 خزانه دقیق دشمن: <b>{p['treasury']:,} SC</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔍 <b>پدافندهای مستقر شناسایی‌شده:</b>\n"
        f"{def_lines}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{detect_line}\n"
        f"🎖 پاداش تجربه: <b>+{res['xp_gain']} XP</b> | هزینه: -{res['cost']:,} SC",
        reply_markup=kb,
    )
    await callback.answer("🕵️ گزارش جاسوسی آماده شد!")


# ════════════════════ ۲. بازار سیاه و حراجی بازیکنان ════════════════════


async def _render_black_market(
    callback: CallbackQuery, session: AsyncSession, db_user: User
) -> None:
    sys_deals, p2p_deals = await list_black_market(session)
    now = utcnow()
    builder = InlineKeyboardBuilder()

    lines = [
        f"🏴‍☠️ <b>بازار سیاه و حراجی SALAM WAR</b>\n"
        f"💰 موجودی آزاد شما: <b>{db_user.salam_coin:,} SC</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔥 <b>پیشنهادهای ویژه سیستم (تخفیف‌دار و محدود):</b>"
    ]
    if not sys_deals:
        lines.append("• همه کالاهای ویژه این نوبت فروخته شده‌اند.")
    else:
        for d in sys_deals:
            rem_mins = (
                max(1, int((ensure_utc(d.expires_at) - now).total_seconds() // 60))
                if d.expires_at
                else 0
            )
            lines.append(
                f"• ⚡ <b>{d.catalog.name} (Lv.{d.level})</b> — 💵 <b>{d.price:,} SC</b> "
                f"(موجودی: {d.quantity} | ⏳ {rem_mins} دقیقه)"
            )
            builder.button(
                text=f"🔥 خرید {d.catalog.name} Lv.{d.level} ({d.price:,} SC)",
                callback_data=f"bm:buy:{d.id}",
            )

    lines.append("\n🤝 <b>حراجی تسلیحات بازیکنان (P2P):</b>")
    if not p2p_deals:
        lines.append("• هنوز بازیکنی تجهیزی برای فروش نگذاشته است.")
    else:
        for d in p2p_deals:
            sname = html.escape(d.seller.full_name[:14]) if d.seller else "بازیکن"
            lines.append(
                f"• 🏷 <b>{d.catalog.name} (Lv.{d.level})</b> — 💵 <b>{d.price:,} SC</b> (فروشنده: {sname})"
            )
            builder.button(
                text=f"🛒 {d.catalog.name} Lv.{d.level} ({d.price:,} SC)",
                callback_data=f"bm:buy:{d.id}",
            )

    builder.adjust(1)
    builder.row(
        InlineKeyboardButton(text="➕ ثبت آگهی فروش تجهیز", callback_data="bm:sell_pick"),
        InlineKeyboardButton(text="📂 آگهی‌های من", callback_data="bm:my"),
    )
    builder.row(
        InlineKeyboardButton(text="🔄 بروزرسانی", callback_data="menu:black_market"),
        InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main"),
    )

    try:
        await callback.message.edit_text(
            "\n".join(lines), reply_markup=builder.as_markup()
        )
    except TelegramBadRequest:
        await callback.message.answer(
            "\n".join(lines), reply_markup=builder.as_markup()
        )


@router.callback_query(F.data == "menu:black_market")
async def cb_bm_hub(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return
    await state.clear()
    await _render_black_market(callback, session, db_user)
    await callback.answer()


@router.callback_query(F.data.startswith("bm:buy:"))
async def cb_bm_buy(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None:
        return
    listing_id = int(callback.data.split(":")[2])
    try:
        res = await buy_black_market_listing(session, db_user.id, listing_id)
    except V2FeatureError as err:
        await callback.answer(str(err), show_alert=True)
        return

    if res["seller_notify"]:
        s_tg, s_msg = res["seller_notify"]
        try:
            await bot.send_message(s_tg, s_msg)
        except Exception:
            pass

    await session.refresh(db_user)
    await callback.answer(
        f"✅ ۱× {res['name']} (Lv.{res['level']}) به مبلغ {res['price']:,} SC خریداری شد!",
        show_alert=True,
    )
    await _render_black_market(callback, session, db_user)


@router.callback_query(F.data == "bm:sell_pick")
async def cb_bm_sell_pick(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    stacks = list(
        (
            await session.execute(
                select(UserEquipment)
                .options(selectinload(UserEquipment.catalog))
                .where(
                    UserEquipment.user_id == db_user.id,
                    UserEquipment.is_shared.is_(False),
                    UserEquipment.status == EquipmentStatus.FREE.value,
                    UserEquipment.quantity > 0,
                )
                .order_by(UserEquipment.level.desc(), UserEquipment.catalog_id)
            )
        ).scalars().all()
    )
    if not stacks:
        await callback.answer("هیچ تجهیز آزادی در انبار برای فروش ندارید!", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    for st in stacks:
        builder.button(
            text=f"🏷 {st.catalog.name} (Lv.{st.level}) ×{st.quantity} | پایه: {st.catalog.buy_price:,}",
            callback_data=f"bm:sell_item:{st.id}",
        )
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 بازار سیاه", callback_data="menu:black_market"))

    await callback.message.edit_text(
        "➕ <b>ثبت آگهی فروش در بازار سیاه</b>\n"
        "کدام تجهیز آزاد انبار را می‌خواهید (۱ عدد) برای فروش بگذارید؟\n"
        "<i>(۵٪ کارمزد هنگام فروش کسر می‌شود.)</i>",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("bm:sell_item:"))
async def cb_bm_sell_item(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    state: FSMContext,
) -> None:
    if db_user is None:
        return
    stack_id = int(callback.data.split(":")[2])
    st = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.id == stack_id,
                UserEquipment.user_id == db_user.id,
                UserEquipment.status == EquipmentStatus.FREE.value,
            )
        )
    ).scalar_one_or_none()
    if not st:
        await callback.answer("تجهیز یافت نشد.", show_alert=True)
        return

    await state.set_state(BlackMarketFSM.waiting_price)
    await state.update_data(stack_id=st.id)
    await callback.message.edit_text(
        f"💵 <b>قیمت‌گذاری {st.catalog.name} (سطح {st.level})</b>\n"
        f"قیمت خرید فروشگاه: <b>{st.catalog.buy_price:,} SC</b>\n\n"
        f"قیمت پیشنهادی خود را به سکه (عدد صحیح) ارسال کنید:",
        reply_markup=get_cancel_fsm_keyboard("menu:black_market"),
    )
    await callback.answer()


@router.message(BlackMarketFSM.waiting_price)
async def msg_bm_price(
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
            reply_markup=get_cancel_fsm_keyboard("menu:black_market"),
        )
        return

    data = await state.get_data()
    stack_id = data["stack_id"]
    await state.clear()

    try:
        res = await create_player_listing(session, db_user.id, stack_id, int(raw))
    except V2FeatureError as err:
        await message.answer(
            f"❌ {err}",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="🔙 بازار سیاه", callback_data="menu:black_market")]
                ]
            ),
        )
        return

    await message.answer(
        f"✅ <b>آگهی #{res['listing_id']} در بازار سیاه ثبت شد!</b>\n"
        f"تجهیز: <b>{res['name']} (Lv.{res['level']})</b>\n"
        f"💵 قیمت: <b>{res['price']:,} SC</b>\n"
        f"به محض فروش، مبلغ آن به کیف پول شما واریز و اطلاع داده می‌شود.",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🏴‍☠️ ورود به بازار سیاه", callback_data="menu:black_market")]
            ]
        ),
    )


@router.callback_query(F.data == "bm:my")
async def cb_bm_my(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    rows = list(
        (
            await session.execute(
                select(BlackMarketListing)
                .options(selectinload(BlackMarketListing.catalog))
                .where(
                    BlackMarketListing.seller_user_id == db_user.id,
                    BlackMarketListing.status == "active",
                )
                .order_by(desc(BlackMarketListing.id))
            )
        ).scalars().all()
    )
    if not rows:
        await callback.answer("شما هیچ آگهی فعالی در بازار سیاه ندارید.", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    for r in rows:
        builder.button(
            text=f"❌ لغو #{r.id} | {r.catalog.name} Lv.{r.level} ({r.price:,} SC)",
            callback_data=f"bm:cancel:{r.id}",
        )
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 بازار سیاه", callback_data="menu:black_market"))
    await callback.message.edit_text(
        "📂 <b>آگهی‌های فعال شما در بازار سیاه</b>\nبرای پس‌گرفتن تجهیز به انبار، روی آن کلیک کنید:",
        reply_markup=builder.as_markup(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("bm:cancel:"))
async def cb_bm_cancel(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    lid = int(callback.data.split(":")[2])
    try:
        res = await cancel_player_listing(session, db_user.id, lid)
    except V2FeatureError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await callback.answer(
        f"✅ {res['name']} (Lv.{res['level']}) به انبار شما بازگشت!", show_alert=True
    )
    await _render_black_market(callback, session, db_user)


# ════════════════════ ۳. رویدادهای زنده سرور (World Events) ════════════════════


@router.callback_query(F.data == "menu:events")
async def cb_events_hub(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    events = await list_active_world_events(session)
    now = utcnow()
    builder = InlineKeyboardBuilder()

    lines = [
        "🎉 <b>رویدادهای زنده سرور SALAM WAR</b>\n"
        "━━━━━━━━━━━━━━━━━━━━"
    ]
    if not events:
        lines.append(
            "در حال حاضر هیچ رویداد زنده فعالی در جریان نیست.\n\n"
            "<i>💡 رویدادها (ساعت طلایی ۲×، کاروان تدارکاتی و شورش پایتخت طلایی) "
            "به‌طور دوره‌ای توسط مدیریت فعال می‌شوند و در کانال اخبار اعلام می‌گردند!</i>"
        )
    else:
        for ev in events:
            rem_mins = max(1, int((ensure_utc(ev.ends_at) - now).total_seconds() // 60))
            lines.append(
                f"🔥 <b>{html.escape(ev.title)}</b>\n"
                f"   └ {html.escape(ev.description)}\n"
                f"   └ ⏳ زمان باقی‌مانده: <b>{rem_mins} دقیقه</b>"
            )
            if ev.event_type == "convoy" and ev.winner_tribe_id is None:
                builder.button(
                    text=f"🚛 تسخیر کاروان ({ev.reward_coins:,} SC)!",
                    callback_data=f"ev:convoy_claim:{ev.id}",
                )
            elif ev.event_type == "double_hourly":
                builder.button(
                    text="⚡ دریافت درآمد ساعتی ۲ برابری!",
                    callback_data="eco:hourly",
                )
            elif ev.event_type == "rebellion":
                builder.button(
                    text="🗺️ رفتن به تصرف پایتخت طلایی N08",
                    callback_data="map:neutral",
                )

    builder.adjust(1)
    builder.row(
        InlineKeyboardButton(text="🔄 بروزرسانی", callback_data="menu:events"),
        InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main"),
    )

    try:
        await callback.message.edit_text(
            "\n\n".join(lines), reply_markup=builder.as_markup()
        )
    except TelegramBadRequest:
        await callback.message.answer(
            "\n\n".join(lines), reply_markup=builder.as_markup()
        )
    await callback.answer()


@router.callback_query(F.data.startswith("ev:convoy_claim:"))
async def cb_convoy_claim(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None:
        return
    ev_id = int(callback.data.split(":")[2])
    try:
        res = await claim_convoy_event(session, db_user.id, ev_id)
    except V2FeatureError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await broadcast_news_to_channel(bot, res["news_body"])
    await callback.answer(
        f"🚛🎉 کاروان تسخیر شد! +{res['to_player']:,} SC برای تو و +{res['to_treasury']:,} SC برای خزانه {res['tribe_name']}!",
        show_alert=True,
    )
    await cb_events_hub(callback, session, db_user)