import json
import random
from datetime import timedelta

from sqlalchemy import desc, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.config import settings
from bot.services.combat_service import _merge_or_create_stack
from bot.services.economy_service import (
    ensure_utc,
    get_setting_float,
    get_setting_int,
    new_idempotency_key,
    utcnow,
)
from bot.services.market_service import calc_unit_power, recalculate_user_power
from bot.services.media_service import record_news_event
from bot.services.progression_service import grant_user_xp, is_battlepass_active
from db.models import (
    AuditLog,
    BlackMarketListing,
    EquipmentCatalog,
    EquipmentStatus,
    SeasonArchive,
    SpyReport,
    Territory,
    Transaction,
    Tribe,
    TribeStatus,
    TxType,
    User,
    UserEquipment,
    UserRole,
    WorldEvent,
)


class V2FeatureError(Exception):
    """خطای قابل نمایش در سیستم جاسوسی، بازار سیاه، رویدادها و فصل‌بندی."""


# ════════════════════ ۱. سیستم جاسوسی و مه جنگ ════════════════════


async def get_spy_cost_for_user(session: AsyncSession, user: User) -> tuple[int, bool]:
    base_cost = await get_setting_int(session, "spy_cost_coins", 750)
    is_vip = is_battlepass_active(user)
    cost = int(round(base_cost * 0.70)) if is_vip else base_cost
    return max(0, cost), is_vip


async def run_spy_operation(
    session: AsyncSession, user_id: int, target_tribe_id: int
) -> dict:
    user = (
        await session.execute(
            select(User)
            .options(selectinload(User.tribe))
            .where(User.id == user_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise V2FeatureError("کاربر یافت نشد.")

    if user.tribe_id == target_tribe_id:
        raise V2FeatureError("امکان جاسوسی روی قبیله خودتان وجود ندارد.")

    target = await session.get(Tribe, target_tribe_id)
    if not target or target.status != TribeStatus.ACTIVE.value:
        raise V2FeatureError("قبیله هدف فعال نیست.")

    cost, is_vip = await get_spy_cost_for_user(session, user)
    if user.salam_coin < cost:
        raise V2FeatureError(
            f"موجودی کافی نیست! هزینه عملیات جاسوسی: {cost:,} SC"
            + (" (با ۳۰٪ تخفیف VIP)" if is_vip else "")
        )

    user.salam_coin -= cost
    xp_gain = await grant_user_xp(session, user, 25)

    # گردآوری اطلاعات دقیق دفاعی هدف
    def_stacks = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.tribe_id == target.id,
                UserEquipment.status == EquipmentStatus.DEFENSE.value,
                UserEquipment.quantity > 0,
            )
        )
    ).scalars().all()

    equip_summary: dict[str, int] = {}
    for st in def_stacks:
        key = f"{st.catalog.name} (Lv.{st.level})"
        equip_summary[key] = equip_summary.get(key, 0) + st.quantity

    top_def_items = sorted(equip_summary.items(), key=lambda x: x[1], reverse=True)[:8]

    detect_pct = await get_setting_int(session, "spy_detect_chance_percent", 25)
    was_detected = random.randint(1, 100) <= detect_pct

    now = utcnow()
    expires_at = now + timedelta(hours=2)
    payload = {
        "target_name": target.name,
        "base_hp": target.base_hp,
        "max_hp": target.max_hp,
        "defense_power": target.defense_power,
        "attack_power": target.attack_power,
        "treasury": target.treasury,
        "def_items": top_def_items,
    }

    report = SpyReport(
        user_id=user.id,
        attacker_tribe_id=user.tribe_id,
        target_tribe_id=target.id,
        payload_json=json.dumps(payload, ensure_ascii=False),
        was_detected=was_detected,
        expires_at=expires_at,
    )
    session.add(report)
    session.add(
        Transaction(
            idempotency_key=new_idempotency_key(f"spy:{user.id}:{target.id}"),
            user_id=user.id,
            tribe_id=user.tribe_id,
            tx_type=TxType.SPY_COST.value,
            amount=-cost,
            fee=0,
            balance_after=user.salam_coin,
            description=f"عملیات جاسوسی علیه {target.name} (+{xp_gain} XP)",
        )
    )

    alert_tg_ids: list[int] = []
    if was_detected:
        alert_tg_ids = list(
            (
                await session.execute(
                    select(User.telegram_id).where(
                        User.tribe_id == target.id,
                        User.role.in_([UserRole.COMMANDER.value, UserRole.DEPUTY.value]),
                        User.is_banned.is_(False),
                    )
                )
            ).scalars().all()
        )

    await session.commit()
    return {
        "cost": cost,
        "xp_gain": xp_gain,
        "payload": payload,
        "was_detected": was_detected,
        "attacker_tribe_name": user.tribe.name,
        "alert_tg_ids": alert_tg_ids,
        "balance": user.salam_coin,
    }


# ════════════════════ ۲. بازار سیاه و حراجی بازیکنان ════════════════════


async def ensure_system_black_market(
    session: AsyncSession, force: bool = False
) -> int:
    """تولید خودکار ۳ پیشنهاد تخفیف‌دار ۶ ساعته در بازار سیاه."""
    now = utcnow()

    # منقضی کردن پیشنهادهای زمان‌گذشته
    await session.execute(
        update(BlackMarketListing)
        .where(
            BlackMarketListing.is_system.is_(True),
            BlackMarketListing.status == "active",
            BlackMarketListing.expires_at <= now,
        )
        .values(status="expired")
    )

    if force:
        await session.execute(
            update(BlackMarketListing)
            .where(
                BlackMarketListing.is_system.is_(True),
                BlackMarketListing.status == "active",
            )
            .values(status="expired")
        )

    active_sys = int(
        (
            await session.execute(
                select(func.count(BlackMarketListing.id)).where(
                    BlackMarketListing.is_system.is_(True),
                    BlackMarketListing.status == "active",
                    BlackMarketListing.expires_at > now,
                )
            )
        ).scalar_one()
    )
    if active_sys > 0 and not force:
        await session.commit()
        return active_sys

    catalog_items = list(
        (
            await session.execute(
                select(EquipmentCatalog).where(
                    EquipmentCatalog.is_active.is_(True),
                    EquipmentCatalog.tier >= 2,
                )
            )
        ).scalars().all()
    )
    if not catalog_items:
        return 0

    chosen = random.sample(catalog_items, k=min(3, len(catalog_items)))
    expires = now + timedelta(hours=6)

    for eq in chosen:
        # ۳۰٪ تخفیف ویژه بازار سیاه (شانس ۴۰٪ برای سطح ۲!)
        lvl = 2 if random.random() < 0.40 else 1
        discount = random.uniform(0.68, 0.78)
        price = max(200, int(round(eq.buy_price * discount / 50) * 50))
        qty = random.randint(2, 5)
        session.add(
            BlackMarketListing(
                seller_user_id=None,
                catalog_id=eq.id,
                level=lvl,
                quantity=qty,
                price=price,
                is_system=True,
                status="active",
                expires_at=expires,
            )
        )

    await session.commit()
    return len(chosen)


async def list_black_market(
    session: AsyncSession,
) -> tuple[list[BlackMarketListing], list[BlackMarketListing]]:
    await ensure_system_black_market(session, force=False)
    now = utcnow()

    sys_deals = list(
        (
            await session.execute(
                select(BlackMarketListing)
                .options(selectinload(BlackMarketListing.catalog))
                .where(
                    BlackMarketListing.is_system.is_(True),
                    BlackMarketListing.status == "active",
                    BlackMarketListing.quantity > 0,
                    BlackMarketListing.expires_at > now,
                )
                .order_by(BlackMarketListing.id)
            )
        ).scalars().all()
    )

    p2p_deals = list(
        (
            await session.execute(
                select(BlackMarketListing)
                .options(
                    selectinload(BlackMarketListing.catalog),
                    selectinload(BlackMarketListing.seller),
                )
                .where(
                    BlackMarketListing.is_system.is_(False),
                    BlackMarketListing.status == "active",
                    BlackMarketListing.quantity > 0,
                )
                .order_by(desc(BlackMarketListing.id))
                .limit(12)
            )
        ).scalars().all()
    )
    return sys_deals, p2p_deals


async def create_player_listing(
    session: AsyncSession, user_id: int, stack_id: int, price: int
) -> dict:
    if price < 100:
        raise V2FeatureError("حداقل قیمت ثبت آگهی ۱۰۰ سکه است.")

    active_my = int(
        (
            await session.execute(
                select(func.count(BlackMarketListing.id)).where(
                    BlackMarketListing.seller_user_id == user_id,
                    BlackMarketListing.status == "active",
                )
            )
        ).scalar_one()
    )
    if active_my >= 5:
        raise V2FeatureError("حداکثر ۵ آگهی هم‌زمان در بازار سیاه می‌توانید ثبت کنید.")

    stack = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.id == stack_id,
                UserEquipment.user_id == user_id,
                UserEquipment.is_shared.is_(False),
                UserEquipment.status == EquipmentStatus.FREE.value,
                UserEquipment.quantity > 0,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not stack:
        raise V2FeatureError("این تجهیز آزاد در انبار شما یافت نشد.")

    max_allowed = int(stack.catalog.buy_price * (1 + stack.level) * 2)
    if price > max_allowed:
        raise V2FeatureError(
            f"سقف قیمت مجاز برای این تجهیز {max_allowed:,} SC است."
        )

    cat_id = stack.catalog_id
    cat_name = stack.catalog.name
    level = stack.level

    # ۱ واحد از انبار کسر و در بازار سیاه امانت گذاشته می‌شود
    stack.quantity -= 1
    if stack.quantity == 0:
        await session.delete(stack)

    listing = BlackMarketListing(
        seller_user_id=user_id,
        catalog_id=cat_id,
        level=level,
        quantity=1,
        price=price,
        is_system=False,
        status="active",
        expires_at=None,
    )
    session.add(listing)
    await session.flush()
    await recalculate_user_power(session, user_id)
    await session.commit()

    return {
        "listing_id": listing.id,
        "name": cat_name,
        "level": level,
        "price": price,
    }


async def cancel_player_listing(
    session: AsyncSession, user_id: int, listing_id: int
) -> dict:
    listing = (
        await session.execute(
            select(BlackMarketListing)
            .options(selectinload(BlackMarketListing.catalog))
            .where(
                BlackMarketListing.id == listing_id,
                BlackMarketListing.seller_user_id == user_id,
                BlackMarketListing.is_system.is_(False),
                BlackMarketListing.status == "active",
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not listing:
        raise V2FeatureError("این آگهی دیگر فعال نیست.")

    user = await session.get(User, user_id)
    listing.status = "cancelled"
    await _merge_or_create_stack(
        session=session,
        user_id=user.id,
        tribe_id=user.tribe_id,
        is_shared=False,
        catalog_id=listing.catalog_id,
        level=listing.level,
        quantity=listing.quantity,
        status=EquipmentStatus.FREE.value,
        operation_id=None,
    )
    await session.flush()
    await recalculate_user_power(session, user.id)
    await session.commit()

    return {"name": listing.catalog.name, "level": listing.level}


async def buy_black_market_listing(
    session: AsyncSession, buyer_user_id: int, listing_id: int
) -> dict:
    listing = (
        await session.execute(
            select(BlackMarketListing)
            .options(selectinload(BlackMarketListing.catalog))
            .where(
                BlackMarketListing.id == listing_id,
                BlackMarketListing.status == "active",
                BlackMarketListing.quantity > 0,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not listing:
        raise V2FeatureError("این پیشنهاد فروخته شده یا منقضی شده است.")

    if listing.expires_at and ensure_utc(listing.expires_at) <= utcnow():
        listing.status = "expired"
        await session.commit()
        raise V2FeatureError("مهلت این پیشنهاد به پایان رسیده است.")

    if not listing.is_system and listing.seller_user_id == buyer_user_id:
        raise V2FeatureError("نمی‌توانید آگهی خودتان را بخرید! از بخش «آگهی‌های من» آن را لغو کنید.")

    # قفل ایمن خریدار (و فروشنده در صورت P2P)
    user_ids = [buyer_user_id]
    if listing.seller_user_id:
        user_ids.append(listing.seller_user_id)
    locked_rows = (
        await session.execute(
            select(User)
            .where(User.id.in_(sorted(set(user_ids))))
            .order_by(User.id)
            .with_for_update()
        )
    ).scalars().all()
    umap = {u.id: u for u in locked_rows}

    buyer = umap.get(buyer_user_id)
    if not buyer:
        raise V2FeatureError("کاربر یافت نشد.")

    price = listing.price
    if buyer.salam_coin < price:
        raise V2FeatureError(
            f"موجودی آزاد کافی نیست! قیمت: {price:,} SC | موجودی شما: {buyer.salam_coin:,} SC"
        )

    buyer.salam_coin -= price
    listing.quantity -= 1
    if listing.quantity <= 0:
        listing.status = "sold"

    await _merge_or_create_stack(
        session=session,
        user_id=buyer.id,
        tribe_id=buyer.tribe_id,
        is_shared=False,
        catalog_id=listing.catalog_id,
        level=listing.level,
        quantity=1,
        status=EquipmentStatus.FREE.value,
        operation_id=None,
    )

    session.add(
        Transaction(
            idempotency_key=new_idempotency_key(f"bm_buy:{listing.id}:{buyer.id}"),
            user_id=buyer.id,
            counterparty_id=listing.seller_user_id,
            tribe_id=buyer.tribe_id,
            tx_type=TxType.BLACK_MARKET_BUY.value,
            amount=-price,
            fee=0,
            balance_after=buyer.salam_coin,
            description=f"خرید ۱× {listing.catalog.name} (Lv.{listing.level}) از بازار سیاه",
        )
    )

    seller_notify: tuple[int, str] | None = None
    if not listing.is_system and listing.seller_user_id:
        seller = umap.get(listing.seller_user_id)
        if seller:
            fee_pct = await get_setting_float(session, "black_market_fee_percent", 5.0)
            fee = max(1, int(price * fee_pct / 100.0)) if fee_pct > 0 else 0
            net_payout = max(0, price - fee)
            seller.salam_coin += net_payout
            session.add(
                Transaction(
                    idempotency_key=new_idempotency_key(f"bm_sell:{listing.id}:{seller.id}"),
                    user_id=seller.id,
                    counterparty_id=buyer.id,
                    tribe_id=seller.tribe_id,
                    tx_type=TxType.BLACK_MARKET_SELL.value,
                    amount=net_payout,
                    fee=fee,
                    balance_after=seller.salam_coin,
                    description=f"فروش ۱× {listing.catalog.name} (Lv.{listing.level}) در بازار سیاه (کارمزد {fee:,})",
                )
            )
            seller_notify = (
                seller.telegram_id,
                f"🏴‍☠️💰 <b>آگهی شما در بازار سیاه فروخته شد!</b>\n"
                f"تجهیز: <b>{listing.catalog.name} (Lv.{listing.level})</b>\n"
                f"💵 دریافتی خالص پس از کارمزد: <b>+{net_payout:,} SC</b>\n"
                f"💰 موجودی جدید شما: <b>{seller.salam_coin:,} SC</b>",
            )

    await session.flush()
    await recalculate_user_power(session, buyer.id)
    await session.commit()

    return {
        "name": listing.catalog.name,
        "level": listing.level,
        "price": price,
        "balance": buyer.salam_coin,
        "seller_notify": seller_notify,
    }


# ════════════════════ ۳. رویدادهای زنده سرور (World Events) ════════════════════


async def list_active_world_events(session: AsyncSession) -> list[WorldEvent]:
    now = utcnow()
    rows = (
        await session.execute(
            select(WorldEvent)
            .where(WorldEvent.is_active.is_(True), WorldEvent.ends_at > now)
            .order_by(desc(WorldEvent.id))
        )
    ).scalars().all()
    return list(rows)


async def create_world_event(
    session: AsyncSession,
    admin_tg_id: int,
    event_type: str,
    hours: int = 2,
    reward_coins: int = 12000,
) -> dict:
    now = utcnow()
    ends_at = now + timedelta(hours=hours)

    if event_type == "double_hourly":
        title = "⚡ ساعت طلایی اقتصاد (۲× درآمد ساعتی)"
        desc_txt = (
            f"به مدت {hours} ساعت، درآمد ساعتی تمام بازیکنان در کل سرور ۲ برابر محاسبه می‌شود!"
        )
        ev = WorldEvent(
            event_type="double_hourly",
            title=title,
            description=desc_txt,
            multiplier=2.0,
            reward_coins=0,
            is_active=True,
            starts_at=now,
            ends_at=ends_at,
        )
        session.add(ev)
        news_body = (
            f"🎉⚡ <b>رویداد زنده سرور آغاز شد!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"<b>{title}</b>\n"
            f"{desc_txt}\n"
            f"همین الان از بخش «🏦 بانک و اقتصاد» درآمد ساعتی ۲ برابری بگیرید!"
        )
    elif event_type == "convoy":
        title = f"🚛 کاروان تدارکاتی طلایی ({reward_coins:,} SC)"
        desc_txt = (
            f"یک کاروان ارزشمند وارد نقشه شده است! اولین بازیکن با قدرت حمله ۲۰۰+ که به آن یورش ببرد، "
            f"۶۰٪ غنیمت به خزانه قبیله‌اش و ۴۰٪ مستقیم به کیف پول خودش واریز می‌شود (+۱۰۰ امتیاز قبیله)."
        )
        ev = WorldEvent(
            event_type="convoy",
            title=title,
            description=desc_txt,
            multiplier=1.0,
            reward_coins=reward_coins,
            is_active=True,
            starts_at=now,
            ends_at=ends_at,
        )
        session.add(ev)
        news_body = (
            f"🚨🚛 <b>رویداد زنده: کاروان تدارکاتی وارد منطقه شد!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"💰 گنجینه کاروان: <b>{reward_coins:,} SC</b> + ⭐ ۱۰۰ امتیاز قبیله!\n"
            f"سریع به بخش <b>«🎉 رویدادهای زنده»</b> بروید و قبل از بقیه قبایل کاروان را تسخیر کنید!"
        )
    elif event_type == "rebellion":
        n08 = (
            await session.execute(select(Territory).where(Territory.code == "N08"))
        ).scalar_one_or_none()
        if n08:
            n08.owner_tribe_id = None
            n08.protected_until = None
            n08.is_contested = False
        title = "🔥 شورش در پایتخت طلایی سلام (N08)"
        desc_txt = (
            "شورشیان کنترل پایتخت طلایی سلام (N08 — +۱۰٪ کل امتیاز) را از دست مالک قبلی خارج کردند! "
            "این منطقه هم‌اکنون آزاد شده و اولین قبیله‌ای که از نقشه آن را تصرف کند صاحبش می‌شود."
        )
        ev = WorldEvent(
            event_type="rebellion",
            title=title,
            description=desc_txt,
            multiplier=1.0,
            reward_coins=0,
            target_territory_id=n08.id if n08 else None,
            is_active=True,
            starts_at=now,
            ends_at=ends_at,
        )
        session.add(ev)
        news_body = (
            f"🔥🏰 <b>رویداد زنده: شورش در پایتخت طلایی سلام (N08)!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"{desc_txt}"
        )
    else:
        raise V2FeatureError("نوع رویداد نامعتبر است.")

    await record_news_event(
        session,
        category="event",
        title=title,
        body=desc_txt,
        published=bool(settings.NEWS_CHANNEL_ID),
    )
    session.add(
        AuditLog(
            actor_tg_id=admin_tg_id,
            action="world_event_start",
            details=f"type={event_type} hours={hours} reward={reward_coins}",
        )
    )
    await session.commit()
    return {"event": ev, "news_body": news_body}


async def claim_convoy_event(
    session: AsyncSession, user_id: int, event_id: int
) -> dict:
    now = utcnow()
    ev = (
        await session.execute(
            select(WorldEvent)
            .where(
                WorldEvent.id == event_id,
                WorldEvent.event_type == "convoy",
                WorldEvent.is_active.is_(True),
                WorldEvent.ends_at > now,
                WorldEvent.winner_tribe_id.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not ev:
        raise V2FeatureError("این کاروان قبلاً توسط قبیله دیگری تسخیر شده یا منقضی شده است!")

    user = (
        await session.execute(
            select(User)
            .options(selectinload(User.tribe))
            .where(User.id == user_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise V2FeatureError("کاربر یافت نشد.")

    if user.personal_attack < 200:
        raise V2FeatureError(
            f"برای یورش به کاروان حداقل ۲۰۰ قدرت حمله شخصی نیاز دارید (قدرت فعلی شما: {user.personal_attack:,})."
        )

    tribe = (
        await session.execute(
            select(Tribe).where(Tribe.id == user.tribe_id).with_for_update()
        )
    ).scalar_one()
    if tribe.status != TribeStatus.ACTIVE.value:
        raise V2FeatureError("قبیله سقوط‌کرده نمی‌تواند کاروان را تسخیر کند.")

    to_treasury = int(ev.reward_coins * 0.60)
    to_player = ev.reward_coins - to_treasury

    tribe.treasury += to_treasury
    tribe.total_score += 100
    user.salam_coin += to_player
    xp_gain = await grant_user_xp(session, user, 120)

    ev.winner_tribe_id = tribe.id
    ev.is_active = False

    session.add(
        Transaction(
            idempotency_key=f"convoy:{ev.id}:{user.id}",
            user_id=user.id,
            tribe_id=tribe.id,
            tx_type=TxType.EVENT_REWARD.value,
            amount=to_player,
            fee=0,
            balance_after=user.salam_coin,
            description=f"تسخیر {ev.title} (+{to_treasury:,} SC خزانه قبیله)",
        )
    )
    news_body = (
        f"🚛🏆 <b>کاروان تدارکاتی تسخیر شد!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"بازیکن <b>{user.full_name}</b> از قبیله <b>{tribe.name}</b> کاروان را تصرف کرد!\n"
        f"🏦 سهم خزانه {tribe.name}: <b>+{to_treasury:,} SC</b> (+۱۰۰ امتیاز)\n"
        f"💰 پاداش فاتح: <b>+{to_player:,} SC</b>"
    )
    await record_news_event(
        session,
        category="event",
        title=f"تسخیر کاروان توسط {tribe.name}",
        body=news_body,
        published=bool(settings.NEWS_CHANNEL_ID),
    )
    await session.commit()

    return {
        "to_treasury": to_treasury,
        "to_player": to_player,
        "xp_gain": xp_gain,
        "tribe_name": tribe.name,
        "news_body": news_body,
    }


async def stop_all_world_events(session: AsyncSession, admin_tg_id: int) -> int:
    res = await session.execute(
        update(WorldEvent).where(WorldEvent.is_active.is_(True)).values(is_active=False)
    )
    session.add(AuditLog(actor_tg_id=admin_tg_id, action="world_event_stop_all", details=""))
    await session.commit()
    return int(res.rowcount or 0)


# ════════════════════ ۴. فصل‌بندی و تالار افتخارات (Seasons) ════════════════════


async def list_season_archives(session: AsyncSession) -> list[SeasonArchive]:
    rows = (
        await session.execute(
            select(SeasonArchive).order_by(desc(SeasonArchive.season_number)).limit(10)
        )
    ).scalars().all()
    return list(rows)


async def archive_current_season(
    session: AsyncSession, admin_tg_id: int, reset_scores: bool = False
) -> dict:
    last_num = (
        await session.execute(
            select(func.coalesce(func.max(SeasonArchive.season_number), 0))
        )
    ).scalar_one()
    season_num = int(last_num) + 1

    tribes = list((await session.execute(select(Tribe))).scalars().all())
    tribes.sort(
        key=lambda t: (
            1 if t.status == TribeStatus.ACTIVE.value else 0,
            t.total_score,
            t.wins,
        ),
        reverse=True,
    )
    top3 = tribes[:3]

    top_players = list(
        (
            await session.execute(
                select(User)
                .options(selectinload(User.tribe))
                .where(User.is_banned.is_(False))
                .order_by(
                    desc(User.personal_attack + User.personal_defense),
                    desc(User.xp),
                )
                .limit(5)
            )
        ).scalars().all()
    )

    medals = ["🥇", "🥈", "🥉"]
    lines = [
        f"🏆 <b>نتایج رسمی فصل {season_num} SALAM WAR</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏰 <b>۳ قبیله برتر فصل:</b>"
    ]
    for idx, t in enumerate(top3):
        badge = f"{medals[idx]}S{season_num}"
        lines.append(
            f"{medals[idx]} <b>{t.name}</b> — ⭐ {t.total_score:,} امتیاز | 🏆 {t.wins} برد"
        )
        await session.execute(
            update(User)
            .where(User.tribe_id == t.id, User.is_banned.is_(False))
            .values(medal_badge=badge)
        )

    if top_players:
        lines.append("\n👑 <b>۵ فرمانده برتر فصل:</b>")
        for idx, u in enumerate(top_players, start=1):
            pwr = u.personal_attack + u.personal_defense
            lines.append(
                f"{idx}. <b>{u.full_name}</b> ({u.tribe.name}) — ⚡{pwr:,} | XP: {u.xp:,}"
            )

    summary_text = "\n".join(lines)
    archive = SeasonArchive(
        season_number=season_num,
        title=f"فصل {season_num} SALAM WAR",
        winner_tribe_id=top3[0].id if top3 else None,
        summary_text=summary_text,
    )
    session.add(archive)

    if reset_scores:
        await session.execute(
            update(Tribe).values(total_score=0, wins=0, losses=0)
        )

    await record_news_event(
        session,
        category="season",
        title=f"پایان فصل {season_num} SALAM WAR",
        body=summary_text,
        published=bool(settings.NEWS_CHANNEL_ID),
    )
    session.add(
        AuditLog(
            actor_tg_id=admin_tg_id,
            action="season_archive",
            details=f"season={season_num} reset_scores={reset_scores}",
        )
    )
    await session.commit()

    return {
        "season_number": season_num,
        "summary_text": summary_text,
        "winner_name": top3[0].name if top3 else "-",
    }