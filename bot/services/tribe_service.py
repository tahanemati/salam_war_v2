import math
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.services.economy_service import (
    ensure_utc,
    get_setting_int,
    new_idempotency_key,
    utcnow,
)
from db.models import (
    EquipmentCatalog,
    EquipmentStatus,
    Transaction,
    Tribe,
    TribeStatus,
    TribeUpgrade,
    TxType,
    User,
    UserEquipment,
    UserRole,
)


class TribeError(Exception):
    """خطای قابل نمایش در مدیریت خزانه، زرادخانه مشترک و فناوری‌های قبیله."""


TRIBE_TECH_CATALOG: dict[str, dict] = {
    "radar": {
        "title": "📡 رادار پیشرفته",
        "desc": "+۵٪ قدرت دفاعی کل قبیله به ازای هر سطح",
        "max_level": 5,
        "base_cost": 5000,
    },
    "weapons": {
        "title": "🎯 مرکز هدایت آتش",
        "desc": "+۵٪ قدرت تهاجمی کل قبیله به ازای هر سطح",
        "max_level": 5,
        "base_cost": 5000,
    },
    "economy": {
        "title": "🏭 اقتصاد جنگی",
        "desc": "+۵٪ درآمد ساعتی و سود روزانه برای تمام اعضا",
        "max_level": 5,
        "base_cost": 6000,
    },
    "fortress": {
        "title": "🧱 مهندسی دژ",
        "desc": "+۲۰۰ سقف HP پایگاه (و +۲۰۰ HP فوری)",
        "max_level": 5,
        "base_cost": 4500,
    },
}


def calc_tech_upgrade_cost(code: str, current_level: int) -> int:
    info = TRIBE_TECH_CATALOG[code]
    return int(info["base_cost"] * (current_level + 1))


async def _require_tribe_leader(
    session: AsyncSession, user_id: int
) -> tuple[User, Tribe]:
    user = await session.get(User, user_id)
    if not user:
        raise TribeError("کاربر یافت نشد.")
    if user.role not in (UserRole.COMMANDER.value, UserRole.DEPUTY.value):
        raise TribeError("⛔ فقط فرمانده و معاون قبیله مجاز به انجام این عملیات هستند.")

    tribe = (
        await session.execute(
            select(Tribe).where(Tribe.id == user.tribe_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not tribe:
        raise TribeError("قبیله یافت نشد.")
    if tribe.status != TribeStatus.ACTIVE.value:
        raise TribeError("قبیله شما سقوط کرده است؛ ابتدا قبیله را احیا کنید.")
    return user, tribe


async def get_tribe_upgrades_map(
    session: AsyncSession, tribe_id: int
) -> dict[str, int]:
    rows = (
        await session.execute(
            select(TribeUpgrade).where(TribeUpgrade.tribe_id == tribe_id)
        )
    ).scalars().all()
    levels = {code: 0 for code in TRIBE_TECH_CATALOG}
    for r in rows:
        if r.upgrade_code in levels:
            levels[r.upgrade_code] = int(r.level or 0)
    return levels


async def upgrade_tribe_tech(
    session: AsyncSession, user_id: int, upgrade_code: str
) -> dict:
    if upgrade_code not in TRIBE_TECH_CATALOG:
        raise TribeError("فناوری انتخاب‌شده معتبر نیست.")

    user, tribe = await _require_tribe_leader(session, user_id)
    info = TRIBE_TECH_CATALOG[upgrade_code]

    row = (
        await session.execute(
            select(TribeUpgrade)
            .where(
                TribeUpgrade.tribe_id == tribe.id,
                TribeUpgrade.upgrade_code == upgrade_code,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    current_lvl = int(row.level) if row else 0
    if current_lvl >= info["max_level"]:
        raise TribeError(f"فناوری «{info['title']}» به حداکثر سطح رسیده است.")

    cost = calc_tech_upgrade_cost(upgrade_code, current_lvl)
    if tribe.treasury < cost:
        raise TribeError(
            f"موجودی خزانه کافی نیست!\nهزینه ارتقا به سطح {current_lvl + 1}: {cost:,} SC | خزانه: {tribe.treasury:,} SC"
        )

    tribe.treasury -= cost
    new_lvl = current_lvl + 1
    if row:
        row.level = new_lvl
    else:
        session.add(
            TribeUpgrade(
                tribe_id=tribe.id,
                upgrade_code=upgrade_code,
                level=new_lvl,
            )
        )

    if upgrade_code == "fortress":
        tribe.max_hp += 200
        tribe.base_hp = min(tribe.max_hp, tribe.base_hp + 200)

    tribe.total_score += 25 * new_lvl

    session.add(
        Transaction(
            idempotency_key=new_idempotency_key(f"tech:{tribe.id}:{upgrade_code}"),
            user_id=user.id,
            tribe_id=tribe.id,
            tx_type=TxType.TRIBE_UPGRADE.value,
            amount=-cost,
            fee=0,
            balance_after=user.salam_coin,
            description=f"ارتقای فناوری {info['title']} قبیله {tribe.name} به سطح {new_lvl} (از خزانه)",
        )
    )
    await session.commit()
    return {
        "title": info["title"],
        "new_level": new_lvl,
        "cost": cost,
        "treasury": tribe.treasury,
        "max_hp": tribe.max_hp,
    }


async def repair_tribe_base(
    session: AsyncSession, user_id: int, hp_amount: int | None = None
) -> dict:
    user, tribe = await _require_tribe_leader(session, user_id)

    missing_hp = max(0, tribe.max_hp - tribe.base_hp)
    if missing_hp <= 0:
        raise TribeError("پایداری پایگاه قبیله هم‌اکنون ۱۰۰٪ کامل است.")

    cost_per_10 = await get_setting_int(session, "tribe_repair_cost_per_10hp", 50)
    target_hp = missing_hp if hp_amount is None else min(missing_hp, max(10, hp_amount))
    cost = max(1, int(math.ceil(target_hp * cost_per_10 / 10.0)))

    if tribe.treasury < cost:
        if hp_amount is None:
            affordable_hp = int((tribe.treasury * 10) // max(1, cost_per_10))
            if affordable_hp < 10:
                raise TribeError(
                    f"خزانه قبیله برای تعمیر کافی نیست! هزینه هر ۱۰ HP: {cost_per_10:,} SC | خزانه: {tribe.treasury:,} SC"
                )
            target_hp = min(missing_hp, affordable_hp)
            cost = max(1, int(math.ceil(target_hp * cost_per_10 / 10.0)))
        else:
            raise TribeError(
                f"خزانه کافی نیست! هزینه تعمیر +{target_hp:,} HP: {cost:,} SC | خزانه: {tribe.treasury:,} SC"
            )

    tribe.treasury -= cost
    tribe.base_hp = min(tribe.max_hp, tribe.base_hp + target_hp)

    session.add(
        Transaction(
            idempotency_key=new_idempotency_key(f"repair:{tribe.id}"),
            user_id=user.id,
            tribe_id=tribe.id,
            tx_type=TxType.TRIBE_REPAIR.value,
            amount=-cost,
            fee=0,
            balance_after=user.salam_coin,
            description=f"تعمیر +{target_hp:,} HP پایگاه قبیله {tribe.name} از خزانه",
        )
    )
    await session.commit()
    return {
        "repaired_hp": target_hp,
        "cost": cost,
        "base_hp": tribe.base_hp,
        "max_hp": tribe.max_hp,
        "treasury": tribe.treasury,
    }


async def activate_emergency_shield(session: AsyncSession, user_id: int) -> dict:
    user, tribe = await _require_tribe_leader(session, user_id)

    now = utcnow()
    cooldown_h = await get_setting_int(
        session, "tribe_emergency_shield_cooldown_hours", 24
    )
    if tribe.last_emergency_shield_at is not None and cooldown_h > 0:
        ready_at = ensure_utc(tribe.last_emergency_shield_at) + timedelta(
            hours=cooldown_h
        )
        if ready_at > now:
            rem_h = max(1, int(math.ceil((ready_at - now).total_seconds() / 3600)))
            raise TribeError(
                f"سپر اضطراری در کول‌داون است! تا {rem_h} ساعت دیگر امکان فعال‌سازی مجدد نیست."
            )

    cost = await get_setting_int(session, "tribe_emergency_shield_cost", 4000)
    hours = await get_setting_int(session, "tribe_emergency_shield_hours", 2)

    if tribe.treasury < cost:
        raise TribeError(
            f"موجودی خزانه کافی نیست! هزینه سپر اضطراری {hours} ساعته: {cost:,} SC | خزانه: {tribe.treasury:,} SC"
        )

    tribe.treasury -= cost
    base_time = (
        ensure_utc(tribe.shield_until)
        if tribe.shield_until and ensure_utc(tribe.shield_until) > now
        else now
    )
    tribe.shield_until = base_time + timedelta(hours=hours)
    tribe.last_emergency_shield_at = now

    session.add(
        Transaction(
            idempotency_key=new_idempotency_key(f"shield:{tribe.id}"),
            user_id=user.id,
            tribe_id=tribe.id,
            tx_type=TxType.TRIBE_SHIELD.value,
            amount=-cost,
            fee=0,
            balance_after=user.salam_coin,
            description=f"فعال‌سازی سپر اضطراری {hours} ساعته قبیله {tribe.name} از خزانه",
        )
    )
    await session.commit()
    return {
        "hours": hours,
        "cost": cost,
        "treasury": tribe.treasury,
        "shield_until": tribe.shield_until,
    }


async def get_tribe_shared_equipment(
    session: AsyncSession, tribe_id: int
) -> list[UserEquipment]:
    rows = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.tribe_id == tribe_id,
                UserEquipment.is_shared.is_(True),
                UserEquipment.quantity > 0,
            )
            .order_by(UserEquipment.catalog_id)
        )
    ).scalars().all()
    return list(rows)


async def buy_shared_defense_equipment(
    session: AsyncSession, user_id: int, catalog_id: int, quantity: int = 1
) -> dict:
    if quantity < 1 or quantity > 20:
        raise TribeError("تعداد خرید مشترک باید بین ۱ تا ۲۰ باشد.")

    user, tribe = await _require_tribe_leader(session, user_id)

    catalog = await session.get(EquipmentCatalog, catalog_id)
    if not catalog or not catalog.is_active or catalog.base_defense <= 0:
        raise TribeError("فقط تجهیزات دارای قدرت دفاعی قابل خرید برای زرادخانه مشترک هستند.")

    total_cost = catalog.buy_price * quantity
    if tribe.treasury < total_cost:
        raise TribeError(
            f"موجودی خزانه کافی نیست!\nهزینه {quantity}× {catalog.name}: {total_cost:,} SC | خزانه: {tribe.treasury:,} SC"
        )

    tribe.treasury -= total_cost

    existing = (
        await session.execute(
            select(UserEquipment)
            .where(
                UserEquipment.user_id.is_(None),
                UserEquipment.tribe_id == tribe.id,
                UserEquipment.is_shared.is_(True),
                UserEquipment.catalog_id == catalog.id,
                UserEquipment.level == 1,
                UserEquipment.status == EquipmentStatus.DEFENSE.value,
                UserEquipment.operation_id.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if existing:
        existing.quantity += quantity
    else:
        session.add(
            UserEquipment(
                user_id=None,
                tribe_id=tribe.id,
                is_shared=True,
                catalog_id=catalog.id,
                level=1,
                quantity=quantity,
                status=EquipmentStatus.DEFENSE.value,
                operation_id=None,
            )
        )

    session.add(
        Transaction(
            idempotency_key=new_idempotency_key(f"sh_eq:{tribe.id}:{catalog.id}"),
            user_id=user.id,
            tribe_id=tribe.id,
            tx_type=TxType.SHARED_EQUIP_BUY.value,
            amount=-total_cost,
            fee=0,
            balance_after=user.salam_coin,
            description=f"خرید {quantity}× {catalog.name} برای دفاع مشترک {tribe.name} (از خزانه)",
        )
    )
    await session.flush()
    from bot.services.combat_service import recalculate_tribe_power

    _, new_def = await recalculate_tribe_power(session, tribe.id)
    await session.commit()

    return {
        "name": catalog.name,
        "quantity": quantity,
        "cost": total_cost,
        "treasury": tribe.treasury,
        "tribe_defense": new_def,
    }


async def set_tribe_pinned_order(
    session: AsyncSession, user_id: int, order_text: str
) -> str:
    _, tribe = await _require_tribe_leader(session, user_id)
    cleaned = order_text.strip()
    if cleaned in ("0", "-", "حذف", "پاک"):
        tribe.pinned_order = ""
    else:
        if len(cleaned) < 3 or len(cleaned) > 400:
            raise TribeError("متن دستور عملیاتی باید بین ۳ تا ۴۰۰ کاراکتر باشد.")
        tribe.pinned_order = cleaned
    await session.commit()
    return tribe.pinned_order


async def trigger_tribe_emergency_ping(
    session: AsyncSession, user_id: int, message_text: str
) -> dict:
    user, tribe = await _require_tribe_leader(session, user_id)
    cleaned = message_text.strip()
    if len(cleaned) < 5 or len(cleaned) > 500:
        raise TribeError("متن فراخوان باید بین ۵ تا ۵۰۰ کاراکتر باشد.")

    now = utcnow()
    if tribe.last_ping_at is not None:
        ready_at = ensure_utc(tribe.last_ping_at) + timedelta(hours=6)
        if ready_at > now:
            rem_mins = max(1, int((ready_at - now).total_seconds() // 60))
            raise TribeError(
                f"فراخوان اضطراری هر ۶ ساعت یک‌بار مجاز است ({rem_mins} دقیقه باقی‌مانده)."
            )

    tribe.last_ping_at = now
    member_tg_ids = list(
        (
            await session.execute(
                select(User.telegram_id).where(
                    User.tribe_id == tribe.id,
                    User.id != user.id,
                    User.is_banned.is_(False),
                )
            )
        ).scalars().all()
    )
    await session.commit()
    return {
        "tribe_name": tribe.name,
        "sender_name": user.full_name,
        "body": cleaned,
        "member_tg_ids": member_tg_ids,
    }