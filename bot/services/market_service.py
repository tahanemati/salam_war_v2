from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.services.economy_service import (
    get_setting_float,
    new_idempotency_key,
)
from db.models import (
    EquipmentCatalog,
    EquipmentStatus,
    Transaction,
    TxType,
    User,
    UserEquipment,
)


class MarketError(Exception):
    """خطای قابل نمایش به کاربر در فروشگاه و انبار تسلیحات."""


def calc_unit_power(base_power: int, level: int, step_percent: float = 20.0) -> int:
    if base_power <= 0:
        return 0
    multiplier = 1.0 + ((level - 1) * step_percent / 100.0)
    return int(round(base_power * multiplier))


def calc_upgrade_cost(
    buy_price: int, current_level: int, cost_multiplier: float = 0.45
) -> int:
    return int(round(buy_price * cost_multiplier * current_level))


def calc_unit_resale(resale_price: int, level: int) -> int:
    # هر سطح ارتقا ۲۵٪ به ارزش فروش مجدد اضافه می‌کند
    return int(round(resale_price * (1.0 + 0.25 * (level - 1))))


async def recalculate_user_power(session: AsyncSession, user_id: int) -> tuple[int, int]:
    step_pct = await get_setting_float(session, "upgrade_power_step_percent", 20.0)

    stacks = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.user_id == user_id,
                UserEquipment.is_shared.is_(False),
                UserEquipment.quantity > 0,
            )
        )
    ).scalars().all()

    total_atk = 0
    total_def = 0
    for st in stacks:
        total_atk += calc_unit_power(st.catalog.base_attack, st.level, step_pct) * st.quantity
        total_def += calc_unit_power(st.catalog.base_defense, st.level, step_pct) * st.quantity

    user = await session.get(User, user_id)
    if user:
        user.personal_attack = total_atk
        user.personal_defense = total_def

    return total_atk, total_def


async def get_catalog_by_category(
    session: AsyncSession, category: str
) -> list[EquipmentCatalog]:
    rows = (
        await session.execute(
            select(EquipmentCatalog)
            .where(
                EquipmentCatalog.category == category,
                EquipmentCatalog.is_active.is_(True),
            )
            .order_by(EquipmentCatalog.tier, EquipmentCatalog.buy_price)
        )
    ).scalars().all()
    return list(rows)


async def get_user_owned_count(
    session: AsyncSession, user_id: int, catalog_id: int
) -> int:
    res = (
        await session.execute(
            select(func.coalesce(func.sum(UserEquipment.quantity), 0)).where(
                UserEquipment.user_id == user_id,
                UserEquipment.is_shared.is_(False),
                UserEquipment.catalog_id == catalog_id,
            )
        )
    ).scalar_one()
    return int(res)


async def buy_equipment(
    session: AsyncSession,
    user_id: int,
    catalog_id: int,
    quantity: int,
) -> dict:
    if quantity < 1 or quantity > 100:
        raise MarketError("تعداد خرید در هر نوبت باید بین ۱ تا ۱۰۰ باشد.")

    catalog = await session.get(EquipmentCatalog, catalog_id)
    if not catalog or not catalog.is_active:
        raise MarketError("این تجهیز در فروشگاه موجود نیست.")

    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise MarketError("کاربر یافت نشد.")

    total_cost = catalog.buy_price * quantity
    if user.salam_coin < total_cost:
        raise MarketError(
            f"موجودی کافی نیست! هزینه {quantity} عدد {catalog.name}: {total_cost:,} SC"
        )

    user.salam_coin -= total_cost

    # ادغام در استک آزاد سطح ۱ در صورت وجود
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
        existing.quantity += quantity
    else:
        session.add(
            UserEquipment(
                user_id=user.id,
                tribe_id=user.tribe_id,
                is_shared=False,
                catalog_id=catalog.id,
                level=1,
                quantity=quantity,
                status=EquipmentStatus.FREE.value,
                operation_id=None,
            )
        )

    session.add(
        Transaction(
            idempotency_key=new_idempotency_key(f"eq_buy:{user.id}:{catalog.id}"),
            user_id=user.id,
            tribe_id=user.tribe_id,
            tx_type=TxType.EQUIP_BUY.value,
            amount=-total_cost,
            fee=0,
            balance_after=user.salam_coin,
            description=f"خرید {quantity} عدد {catalog.name}",
        )
    )

    await session.flush()
    atk, dfn = await recalculate_user_power(session, user.id)
    await session.commit()

    return {
        "name": catalog.name,
        "quantity": quantity,
        "total_cost": total_cost,
        "balance": user.salam_coin,
        "personal_attack": atk,
        "personal_defense": dfn,
    }


async def get_user_inventory(
    session: AsyncSession, user_id: int, page: int = 1, per_page: int = 8
) -> tuple[list[UserEquipment], int]:
    total = (
        await session.execute(
            select(func.count(UserEquipment.id)).where(
                UserEquipment.user_id == user_id,
                UserEquipment.is_shared.is_(False),
                UserEquipment.quantity > 0,
            )
        )
    ).scalar_one()

    rows = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.user_id == user_id,
                UserEquipment.is_shared.is_(False),
                UserEquipment.quantity > 0,
            )
            .order_by(
                UserEquipment.status,
                UserEquipment.catalog_id,
                UserEquipment.level.desc(),
            )
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
    ).scalars().all()

    return list(rows), int(total)


async def upgrade_equipment_unit(
    session: AsyncSession, user_id: int, stack_id: int
) -> dict:
    stack = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.id == stack_id,
                UserEquipment.user_id == user_id,
                UserEquipment.is_shared.is_(False),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not stack or stack.quantity < 1:
        raise MarketError("این تجهیز در انبار شما یافت نشد.")
    if stack.status != EquipmentStatus.FREE.value:
        raise MarketError(
            "فقط تجهیزات «آزاد در انبار» قابل ارتقا هستند. ابتدا از دفاع یا عملیات آزاد کنید."
        )
    if stack.level >= stack.catalog.max_level:
        raise MarketError("این تجهیز به حداکثر سطح ارتقا رسیده است.")

    cost_mult = await get_setting_float(session, "upgrade_cost_multiplier", 0.45)
    step_pct = await get_setting_float(session, "upgrade_power_step_percent", 20.0)
    cost = calc_upgrade_cost(stack.catalog.buy_price, stack.level, cost_mult)

    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one()

    if user.salam_coin < cost:
        raise MarketError(f"موجودی کافی نیست! هزینه ارتقا به سطح {stack.level + 1}: {cost:,} SC")

    new_level = stack.level + 1
    catalog = stack.catalog
    user.salam_coin -= cost

    # کسر ۱ واحد از استک فعلی
    stack.quantity -= 1
    if stack.quantity == 0:
        await session.delete(stack)

    # اضافه کردن ۱ واحد به استک سطح جدید
    target_stack = (
        await session.execute(
            select(UserEquipment)
            .where(
                UserEquipment.user_id == user.id,
                UserEquipment.is_shared.is_(False),
                UserEquipment.catalog_id == catalog.id,
                UserEquipment.level == new_level,
                UserEquipment.status == EquipmentStatus.FREE.value,
                UserEquipment.operation_id.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if target_stack:
        target_stack.quantity += 1
        result_stack_id = target_stack.id
    else:
        created = UserEquipment(
            user_id=user.id,
            tribe_id=user.tribe_id,
            is_shared=False,
            catalog_id=catalog.id,
            level=new_level,
            quantity=1,
            status=EquipmentStatus.FREE.value,
            operation_id=None,
        )
        session.add(created)
        await session.flush()
        result_stack_id = created.id

    session.add(
        Transaction(
            idempotency_key=new_idempotency_key(f"eq_upg:{user.id}:{catalog.id}"),
            user_id=user.id,
            tribe_id=user.tribe_id,
            tx_type=TxType.EQUIP_UPGRADE.value,
            amount=-cost,
            fee=0,
            balance_after=user.salam_coin,
            description=f"ارتقای ۱ عدد {catalog.name} به سطح {new_level}",
        )
    )

    await session.flush()
    atk, dfn = await recalculate_user_power(session, user.id)
    await session.commit()

    return {
        "name": catalog.name,
        "new_level": new_level,
        "cost": cost,
        "new_unit_attack": calc_unit_power(catalog.base_attack, new_level, step_pct),
        "new_unit_defense": calc_unit_power(catalog.base_defense, new_level, step_pct),
        "balance": user.salam_coin,
        "personal_attack": atk,
        "personal_defense": dfn,
        "target_stack_id": result_stack_id,
    }


async def sell_equipment(
    session: AsyncSession,
    user_id: int,
    stack_id: int,
    sell_all: bool = False,
) -> dict:
    stack = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.id == stack_id,
                UserEquipment.user_id == user_id,
                UserEquipment.is_shared.is_(False),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not stack or stack.quantity < 1:
        raise MarketError("این تجهیز در انبار شما یافت نشد.")
    if stack.status != EquipmentStatus.FREE.value:
        raise MarketError(
            "فقط تجهیزات «آزاد در انبار» قابل فروش هستند. تجهیزات مستقر در دفاع یا عملیات قفل شده‌اند."
        )

    qty_to_sell = stack.quantity if sell_all else 1
    unit_resale = calc_unit_resale(stack.catalog.resale_price, stack.level)
    total_payout = unit_resale * qty_to_sell

    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one()

    catalog_name = stack.catalog.name
    level = stack.level

    user.salam_coin += total_payout
    stack.quantity -= qty_to_sell
    remaining = stack.quantity
    if remaining == 0:
        await session.delete(stack)

    session.add(
        Transaction(
            idempotency_key=new_idempotency_key(f"eq_sell:{user.id}:{stack_id}"),
            user_id=user.id,
            tribe_id=user.tribe_id,
            tx_type=TxType.EQUIP_SELL.value,
            amount=total_payout,
            fee=0,
            balance_after=user.salam_coin,
            description=f"فروش {qty_to_sell} عدد {catalog_name} (سطح {level})",
        )
    )

    await session.flush()
    atk, dfn = await recalculate_user_power(session, user.id)
    await session.commit()

    return {
        "name": catalog_name,
        "level": level,
        "sold_qty": qty_to_sell,
        "remaining": remaining,
        "payout": total_payout,
        "balance": user.salam_coin,
        "personal_attack": atk,
        "personal_defense": dfn,
    }