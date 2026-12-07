import uuid
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.services.economy_service import (
    ensure_utc,
    get_setting_int,
    utcnow,
)
from bot.services.market_service import recalculate_user_power
from bot.services.progression_service import grant_user_xp, is_battlepass_active
from db.models import (
    BattlePassClaim,
    CoinPackage,
    EquipmentCatalog,
    EquipmentStatus,
    Transaction,
    Tribe,
    TxType,
    User,
    UserEquipment,
)


class BattlePassError(Exception):
    """خطای قابل نمایش در سیستم بتل‌پس ۳۰ روزه."""


# جوایز ۳۰ روزه مسیر طلایی (VIP)
# کلید: شماره روز (1 تا 30)
PREMIUM_REWARDS: dict[int, dict] = {
    1: {"coins": 600, "xp": 50, "tribe_score": 5, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    2: {"coins": 650, "xp": 50, "tribe_score": 5, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    3: {"coins": 700, "xp": 60, "tribe_score": 8, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    4: {"coins": 750, "xp": 60, "tribe_score": 8, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    5: {"coins": 1000, "xp": 100, "tribe_score": 15, "equip_code": "shahab_3", "equip_qty": 1, "equip_title": "🚀 موشک شهاب ۳"},
    6: {"coins": 800, "xp": 65, "tribe_score": 8, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    7: {"coins": 850, "xp": 70, "tribe_score": 10, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    8: {"coins": 900, "xp": 75, "tribe_score": 10, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    9: {"coins": 950, "xp": 80, "tribe_score": 10, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    10: {"coins": 1400, "xp": 130, "tribe_score": 20, "equip_code": "patriot", "equip_qty": 1, "equip_title": "🛡️ پدافند پاتریوت"},
    11: {"coins": 1000, "xp": 85, "tribe_score": 12, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    12: {"coins": 1050, "xp": 90, "tribe_score": 12, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    13: {"coins": 1100, "xp": 95, "tribe_score": 12, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    14: {"coins": 1200, "xp": 100, "tribe_score": 15, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    15: {"coins": 1800, "xp": 160, "tribe_score": 25, "equip_code": "f_16", "equip_qty": 1, "equip_title": "✈️ جنگنده F-16"},
    16: {"coins": 1250, "xp": 105, "tribe_score": 15, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    17: {"coins": 1300, "xp": 110, "tribe_score": 15, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    18: {"coins": 1350, "xp": 115, "tribe_score": 15, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    19: {"coins": 1450, "xp": 120, "tribe_score": 18, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    20: {"coins": 2200, "xp": 200, "tribe_score": 30, "equip_code": "s_300", "equip_qty": 1, "equip_title": "🛡️ پدافند S-300"},
    21: {"coins": 1500, "xp": 125, "tribe_score": 18, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    22: {"coins": 1600, "xp": 130, "tribe_score": 18, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    23: {"coins": 1700, "xp": 140, "tribe_score": 20, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    24: {"coins": 1800, "xp": 150, "tribe_score": 20, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    25: {"coins": 2800, "xp": 250, "tribe_score": 35, "equip_code": "tomahawk", "equip_qty": 1, "equip_title": "🚀 موشک تاماهاک"},
    26: {"coins": 2000, "xp": 160, "tribe_score": 22, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    27: {"coins": 2200, "xp": 170, "tribe_score": 22, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    28: {"coins": 2400, "xp": 180, "tribe_score": 25, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    29: {"coins": 2600, "xp": 200, "tribe_score": 25, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    30: {"coins": 5000, "xp": 500, "tribe_score": 50, "equip_code": "f_35", "equip_qty": 1, "equip_title": "✈️ جنگنده پیشرفته F-35"},
}

# مسیر رایگان ماهانه برای همه بازیکنان (روی روزهای مضرب ۵ هر ماه)
FREE_REWARDS: dict[int, dict] = {
    5: {"coins": 300, "xp": 30, "tribe_score": 3, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    10: {"coins": 450, "xp": 45, "tribe_score": 5, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    15: {"coins": 600, "xp": 60, "tribe_score": 6, "equip_code": "shahab_1", "equip_qty": 1, "equip_title": "🚀 موشک شهاب ۱"},
    20: {"coins": 750, "xp": 75, "tribe_score": 8, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    25: {"coins": 900, "xp": 90, "tribe_score": 10, "equip_code": None, "equip_qty": 0, "equip_title": ""},
    30: {"coins": 1500, "xp": 150, "tribe_score": 15, "equip_code": "aa_gun", "equip_qty": 1, "equip_title": "🛡️ ضدهوایی"},
}


def get_free_cycle_and_day(now: datetime | None = None) -> tuple[str, int]:
    ref = now or utcnow()
    cycle_id = f"free_{ref.strftime('%Y_%m')}"
    unlocked_day = min(30, ref.day)
    return cycle_id, unlocked_day


def format_reward_summary(reward: dict) -> str:
    parts = [f"{reward['coins']:,} SC", f"+{reward['xp']} XP"]
    if reward.get("tribe_score", 0) > 0:
        parts.append(f"⭐+{reward['tribe_score']}")
    if reward.get("equip_title"):
        parts.append(f"<b>{reward['equip_title']}</b>")
    return " | ".join(parts)


async def get_battlepass_card_package(session: AsyncSession) -> CoinPackage | None:
    return (
        await session.execute(
            select(CoinPackage)
            .where(
                CoinPackage.item_type == "battlepass",
                CoinPackage.is_active.is_(True),
            )
            .order_by(CoinPackage.id)
            .limit(1)
        )
    ).scalar_one_or_none()


async def activate_battlepass_for_user(
    session: AsyncSession,
    user: User,
    duration_days: int | None = None,
) -> dict:
    """فعال‌سازی بتل‌پس ۳۰ روزه روی رکورد قفل‌شده کاربر (بدون commit؛ caller باید commit کند)."""
    now = utcnow()
    days = duration_days or await get_setting_int(
        session, "battlepass_duration_days", 30
    )

    if is_battlepass_active(user, now) and user.bp_expires_at is not None:
        base_end = ensure_utc(user.bp_expires_at)
        user.bp_expires_at = base_end + timedelta(days=days)
        if not user.bp_started_at:
            user.bp_started_at = now
        if not user.bp_cycle_id:
            user.bp_cycle_id = f"bp_{uuid.uuid4().hex[:12]}"
    else:
        user.bp_started_at = now
        user.bp_expires_at = now + timedelta(days=days)
        user.bp_cycle_id = f"bp_{uuid.uuid4().hex[:12]}"

    return {
        "duration_days": days,
        "started_at": user.bp_started_at,
        "expires_at": user.bp_expires_at,
        "cycle_id": user.bp_cycle_id,
    }


async def get_user_bp_status(session: AsyncSession, user: User) -> dict:
    now = utcnow()
    active = is_battlepass_active(user, now)

    free_cycle_id, free_unlocked_day = get_free_cycle_and_day(now)
    free_claimed = set(
        (
            await session.execute(
                select(BattlePassClaim.day_number).where(
                    BattlePassClaim.user_id == user.id,
                    BattlePassClaim.cycle_id == free_cycle_id,
                    BattlePassClaim.track == "free",
                )
            )
        ).scalars().all()
    )
    free_claimable = sorted(
        d
        for d in FREE_REWARDS
        if d <= free_unlocked_day and d not in free_claimed
    )

    premium_unlocked_day = 0
    remaining_days = 0
    premium_claimed: set[int] = set()
    premium_claimable: list[int] = []

    if active and user.bp_started_at and user.bp_expires_at:
        started = ensure_utc(user.bp_started_at)
        expires = ensure_utc(user.bp_expires_at)
        elapsed_days = max(0, int((now - started).total_seconds() // 86400))
        premium_unlocked_day = min(30, elapsed_days + 1)
        remaining_days = max(1, int((expires - now).total_seconds() // 86400) + 1)

        if user.bp_cycle_id:
            premium_claimed = set(
                (
                    await session.execute(
                        select(BattlePassClaim.day_number).where(
                            BattlePassClaim.user_id == user.id,
                            BattlePassClaim.cycle_id == user.bp_cycle_id,
                            BattlePassClaim.track == "premium",
                        )
                    )
                ).scalars().all()
            )
        premium_claimable = [
            d
            for d in range(1, premium_unlocked_day + 1)
            if d not in premium_claimed
        ]

    coin_price = await get_setting_int(session, "battlepass_coin_price", 25000)
    hourly_pct = await get_setting_int(
        session, "battlepass_hourly_bonus_percent", 20
    )
    xp_pct = await get_setting_int(session, "battlepass_xp_bonus_percent", 25)
    card_pkg = await get_battlepass_card_package(session)

    return {
        "active": active,
        "remaining_days": remaining_days,
        "expires_at": user.bp_expires_at,
        "premium_unlocked_day": premium_unlocked_day,
        "premium_claimed": premium_claimed,
        "premium_claimable": premium_claimable,
        "free_cycle_id": free_cycle_id,
        "free_unlocked_day": free_unlocked_day,
        "free_claimed": free_claimed,
        "free_claimable": free_claimable,
        "total_claimable": len(premium_claimable) + len(free_claimable),
        "coin_price": coin_price,
        "hourly_pct": hourly_pct,
        "xp_pct": xp_pct,
        "card_pkg": card_pkg,
    }


async def buy_battlepass_with_coins(session: AsyncSession, user_id: int) -> dict:
    coin_price = await get_setting_int(session, "battlepass_coin_price", 25000)
    if coin_price <= 0:
        raise BattlePassError(
            "خرید بتل‌پس با سکه توسط مدیریت غیرفعال شده است. از گزینه خرید کارت‌به‌کارت استفاده کنید."
        )

    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise BattlePassError("کاربر یافت نشد.")

    now = utcnow()
    if is_battlepass_active(user, now):
        rem = max(
            1,
            int((ensure_utc(user.bp_expires_at) - now).total_seconds() // 86400) + 1,
        )
        raise BattlePassError(
            f"بتل‌پس شما هم‌اکنون فعال است ({rem} روز باقی‌مانده). پس از اتمام دوره می‌توانید دوباره خریداری کنید."
        )

    if user.salam_coin < coin_price:
        raise BattlePassError(
            f"موجودی آزاد شما کافی نیست!\nقیمت بتل‌پس ۳۰ روزه: {coin_price:,} SC | موجودی شما: {user.salam_coin:,} SC"
        )

    user.salam_coin -= coin_price
    bp_info = await activate_battlepass_for_user(session, user)

    session.add(
        Transaction(
            idempotency_key=f"bp_buy_coin:{user.id}:{bp_info['cycle_id']}",
            user_id=user.id,
            tribe_id=user.tribe_id,
            tx_type=TxType.BATTLEPASS_BUY.value,
            amount=-coin_price,
            fee=0,
            balance_after=user.salam_coin,
            description=f"خرید بتل‌پس طلایی {bp_info['duration_days']} روزه با سکه",
        )
    )
    await session.commit()
    return {
        "price": coin_price,
        "duration_days": bp_info["duration_days"],
        "expires_at": bp_info["expires_at"],
        "balance": user.salam_coin,
    }


async def _grant_single_bp_reward(
    session: AsyncSession,
    user: User,
    tribe: Tribe | None,
    cycle_id: str,
    day_number: int,
    track: str,
    reward: dict,
) -> dict:
    coins = int(reward.get("coins", 0))
    base_xp = int(reward.get("xp", 0))
    tribe_score = int(reward.get("tribe_score", 0))
    equip_code = reward.get("equip_code")
    equip_qty = int(reward.get("equip_qty", 0))

    user.salam_coin += coins
    xp_gain = await grant_user_xp(session, user, base_xp)
    if tribe and tribe_score > 0:
        tribe.total_score += tribe_score

    granted_equip_name: str | None = None
    if equip_code and equip_qty > 0:
        catalog = (
            await session.execute(
                select(EquipmentCatalog).where(EquipmentCatalog.code == equip_code)
            )
        ).scalar_one_or_none()
        if catalog:
            granted_equip_name = catalog.name
            existing = (
                await session.execute(
                    select(UserEquipment)
                    .where(
                        UserEquipment.user_id == user.id,
                        UserEquipment.is_shared.is_(False),
                        UserEquipment.catalog_id == catalog.id,
                        UserEquipment.level == 1,
                        UserEquipment.status == EquipmentStatus.FREE.value,
                        UserEquipment.operation_id.is_(None),
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if existing:
                existing.quantity += equip_qty
            else:
                session.add(
                    UserEquipment(
                        user_id=user.id,
                        tribe_id=user.tribe_id,
                        is_shared=False,
                        catalog_id=catalog.id,
                        level=1,
                        quantity=equip_qty,
                        status=EquipmentStatus.FREE.value,
                        operation_id=None,
                    )
                )

    session.add(
        BattlePassClaim(
            user_id=user.id,
            cycle_id=cycle_id,
            day_number=day_number,
            track=track,
        )
    )
    track_fa = "طلایی VIP" if track == "premium" else "رایگان"
    eq_desc = f" + {equip_qty}× {granted_equip_name}" if granted_equip_name else ""
    session.add(
        Transaction(
            idempotency_key=f"bp_reward:{user.id}:{cycle_id}:{track}:{day_number}",
            user_id=user.id,
            tribe_id=user.tribe_id,
            tx_type=TxType.BATTLEPASS_REWARD.value,
            amount=coins,
            fee=0,
            balance_after=user.salam_coin,
            description=f"جایزه روز {day_number} بتل‌پس ({track_fa}) (+{xp_gain} XP{eq_desc})",
        )
    )
    return {
        "coins": coins,
        "xp": xp_gain,
        "tribe_score": tribe_score,
        "equip_name": granted_equip_name,
        "equip_qty": equip_qty if granted_equip_name else 0,
    }


async def claim_battlepass_day(
    session: AsyncSession, user_id: int, day_number: int, track: str
) -> dict:
    if track not in ("free", "premium"):
        raise BattlePassError("مسیر جایزه نامعتبر است.")

    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise BattlePassError("کاربر یافت نشد.")

    now = utcnow()
    if track == "premium":
        if not is_battlepass_active(user, now) or not user.bp_started_at or not user.bp_cycle_id:
            raise BattlePassError("برای دریافت جوایز مسیر طلایی، ابتدا بتل‌پس ۳۰ روزه را فعال کنید.")
        reward = PREMIUM_REWARDS.get(day_number)
        if not reward:
            raise BattlePassError("شماره روز نامعتبر است.")
        elapsed_days = max(
            0, int((now - ensure_utc(user.bp_started_at)).total_seconds() // 86400)
        )
        unlocked_day = min(30, elapsed_days + 1)
        if day_number > unlocked_day:
            raise BattlePassError(
                f"جایزه روز {day_number} هنوز باز نشده است! (روز فعلی شما: {unlocked_day}/30)"
            )
        cycle_id = user.bp_cycle_id
    else:
        reward = FREE_REWARDS.get(day_number)
        if not reward:
            raise BattlePassError("برای این روز جایزه رایگان تعریف نشده است.")
        cycle_id, unlocked_day = get_free_cycle_and_day(now)
        if day_number > unlocked_day:
            raise BattlePassError(
                f"این جایزه رایگان در روز {day_number} ماه باز می‌شود."
            )

    already = (
        await session.execute(
            select(BattlePassClaim.id).where(
                BattlePassClaim.user_id == user.id,
                BattlePassClaim.cycle_id == cycle_id,
                BattlePassClaim.day_number == day_number,
                BattlePassClaim.track == track,
            )
        )
    ).scalar_one_or_none()
    if already is not None:
        raise BattlePassError("این جایزه قبلاً دریافت شده است!")

    tribe = (
        await session.execute(
            select(Tribe).where(Tribe.id == user.tribe_id).with_for_update()
        )
    ).scalar_one_or_none()

    res = await _grant_single_bp_reward(
        session, user, tribe, cycle_id, day_number, track, reward
    )
    await session.flush()
    if res["equip_name"]:
        await recalculate_user_power(session, user.id)
    await session.commit()

    res["day"] = day_number
    res["track"] = track
    res["balance"] = user.salam_coin
    return res


async def claim_all_available_rewards(session: AsyncSession, user_id: int) -> dict:
    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise BattlePassError("کاربر یافت نشد.")

    status = await get_user_bp_status(session, user)
    if status["total_claimable"] == 0:
        raise BattlePassError("در حال حاضر هیچ جایزه جدیدی آماده دریافت نیست.")

    tribe = (
        await session.execute(
            select(Tribe).where(Tribe.id == user.tribe_id).with_for_update()
        )
    ).scalar_one_or_none()

    total_coins = 0
    total_xp = 0
    total_score = 0
    equips: list[str] = []
    claimed_count = 0

    for d in status["free_claimable"]:
        r = await _grant_single_bp_reward(
            session,
            user,
            tribe,
            status["free_cycle_id"],
            d,
            "free",
            FREE_REWARDS[d],
        )
        total_coins += r["coins"]
        total_xp += r["xp"]
        total_score += r["tribe_score"]
        if r["equip_name"]:
            equips.append(f"{r['equip_qty']}× {r['equip_name']}")
        claimed_count += 1

    if status["active"] and user.bp_cycle_id:
        for d in status["premium_claimable"]:
            r = await _grant_single_bp_reward(
                session,
                user,
                tribe,
                user.bp_cycle_id,
                d,
                "premium",
                PREMIUM_REWARDS[d],
            )
            total_coins += r["coins"]
            total_xp += r["xp"]
            total_score += r["tribe_score"]
            if r["equip_name"]:
                equips.append(f"{r['equip_qty']}× {r['equip_name']}")
            claimed_count += 1

    await session.flush()
    if equips:
        await recalculate_user_power(session, user.id)
    await session.commit()

    return {
        "claimed_count": claimed_count,
        "coins": total_coins,
        "xp": total_xp,
        "tribe_score": total_score,
        "equips": equips,
        "balance": user.salam_coin,
    }