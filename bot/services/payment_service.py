from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.services.battlepass_service import activate_battlepass_for_user
from bot.services.economy_service import get_setting_str, utcnow
from bot.services.progression_service import is_battlepass_active
from db.models import (
    AuditLog,
    CoinOrder,
    CoinPackage,
    OrderStatus,
    Transaction,
    TxType,
    User,
)


class PaymentError(Exception):
    """خطای قابل نمایش در فرآیند خرید سکه و بتل‌پس کارت به کارت."""


async def get_payment_card_info(session: AsyncSession) -> dict:
    return {
        "card_number": await get_setting_str(
            session, "payment_card_number", "تنظیم نشده"
        ),
        "card_owner": await get_setting_str(
            session, "payment_card_owner", "تنظیم نشده"
        ),
        "card_bank": await get_setting_str(session, "payment_card_bank", "-"),
    }


async def get_active_packages(session: AsyncSession) -> list[CoinPackage]:
    rows = (
        await session.execute(
            select(CoinPackage)
            .where(CoinPackage.is_active.is_(True))
            .order_by(CoinPackage.item_type.desc(), CoinPackage.price_toman)
        )
    ).scalars().all()
    return list(rows)


async def create_coin_order(
    session: AsyncSession,
    user_id: int,
    package_id: int,
    receipt_file_id: str,
    user_note: str = "",
) -> CoinOrder:
    pending_count = int(
        (
            await session.execute(
                select(func.count(CoinOrder.id)).where(
                    CoinOrder.user_id == user_id,
                    CoinOrder.status == OrderStatus.PENDING.value,
                )
            )
        ).scalar_one()
    )
    if pending_count >= 2:
        raise PaymentError(
            "شما ۲ رسید در انتظار بررسی دارید. لطفاً تا بررسی مدیریت صبر کنید."
        )

    pkg = await session.get(CoinPackage, package_id)
    if not pkg or not pkg.is_active:
        raise PaymentError("این بسته در حال حاضر فعال نیست.")

    user = await session.get(User, user_id)
    if pkg.item_type == "battlepass" and user and is_battlepass_active(user):
        raise PaymentError(
            "بتل‌پس شما هم‌اکنون فعال است! پس از اتمام دوره می‌توانید دوباره خریداری کنید."
        )

    order = CoinOrder(
        user_id=user_id,
        package_id=pkg.id,
        coins_amount=pkg.coins_amount,
        price_toman=pkg.price_toman,
        item_type=pkg.item_type,
        receipt_file_id=receipt_file_id,
        user_note=(user_note or "").strip()[:300],
        status=OrderStatus.PENDING.value,
    )
    session.add(order)
    await session.commit()

    loaded = (
        await session.execute(
            select(CoinOrder)
            .options(
                selectinload(CoinOrder.user).selectinload(User.tribe),
                selectinload(CoinOrder.package),
            )
            .where(CoinOrder.id == order.id)
        )
    ).scalar_one()
    return loaded


async def approve_coin_order(
    session: AsyncSession, order_id: int, admin_tg_id: int
) -> dict:
    order = (
        await session.execute(
            select(CoinOrder)
            .options(selectinload(CoinOrder.package))
            .where(CoinOrder.id == order_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not order:
        raise PaymentError("سفارش یافت نشد.")
    if order.status != OrderStatus.PENDING.value:
        raise PaymentError(
            f"این سفارش قبلاً توسط ادمین {order.reviewed_by_tg_id} تعیین تکلیف شده است."
        )

    user = (
        await session.execute(
            select(User).where(User.id == order.user_id).with_for_update()
        )
    ).scalar_one()

    order.status = OrderStatus.APPROVED.value
    order.reviewed_by_tg_id = admin_tg_id
    order.reviewed_at = utcnow()

    bp_info = None
    if order.item_type == "battlepass":
        bp_info = await activate_battlepass_for_user(session, user)
        if order.coins_amount > 0:
            user.salam_coin += order.coins_amount

        session.add(
            Transaction(
                idempotency_key=f"c2c_order:{order.id}",
                user_id=user.id,
                tribe_id=user.tribe_id,
                tx_type=TxType.BATTLEPASS_BUY.value,
                amount=order.coins_amount,
                fee=0,
                balance_after=user.salam_coin,
                description=(
                    f"فعال‌سازی {order.package.title} "
                    f"(سفارش #{order.id} — {order.price_toman:,} تومان)"
                ),
            )
        )
        session.add(
            AuditLog(
                actor_tg_id=admin_tg_id,
                action="c2c_approve_bp",
                details=f"order={order.id} user={user.id} days={bp_info['duration_days']} toman={order.price_toman}",
            )
        )
    else:
        user.salam_coin += order.coins_amount
        session.add(
            Transaction(
                idempotency_key=f"c2c_order:{order.id}",
                user_id=user.id,
                tribe_id=user.tribe_id,
                tx_type=TxType.COIN_PURCHASE.value,
                amount=order.coins_amount,
                fee=0,
                balance_after=user.salam_coin,
                description=(
                    f"خرید {order.package.title} "
                    f"(سفارش #{order.id} — {order.price_toman:,} تومان)"
                ),
            )
        )
        session.add(
            AuditLog(
                actor_tg_id=admin_tg_id,
                action="c2c_approve",
                details=f"order={order.id} user={user.id} coins={order.coins_amount} toman={order.price_toman}",
            )
        )

    await session.commit()

    return {
        "order_id": order.id,
        "item_type": order.item_type,
        "user_tg_id": user.telegram_id,
        "user_name": user.full_name,
        "coins": order.coins_amount,
        "price_toman": order.price_toman,
        "new_balance": user.salam_coin,
        "bp_duration_days": bp_info["duration_days"] if bp_info else 0,
    }


async def reject_coin_order(
    session: AsyncSession, order_id: int, admin_tg_id: int
) -> dict:
    order = (
        await session.execute(
            select(CoinOrder)
            .options(selectinload(CoinOrder.user))
            .where(CoinOrder.id == order_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not order:
        raise PaymentError("سفارش یافت نشد.")
    if order.status != OrderStatus.PENDING.value:
        raise PaymentError(
            f"این سفارش قبلاً توسط ادمین {order.reviewed_by_tg_id} بررسی شده است."
        )

    order.status = OrderStatus.REJECTED.value
    order.reviewed_by_tg_id = admin_tg_id
    order.reviewed_at = utcnow()

    session.add(
        AuditLog(
            actor_tg_id=admin_tg_id,
            action="c2c_reject",
            details=f"order={order.id} user={order.user_id}",
        )
    )
    await session.commit()

    return {
        "order_id": order.id,
        "user_tg_id": order.user.telegram_id,
        "user_name": order.user.full_name,
        "price_toman": order.price_toman,
    }


async def list_pending_orders(
    session: AsyncSession, limit: int = 15
) -> list[CoinOrder]:
    rows = (
        await session.execute(
            select(CoinOrder)
            .options(
                selectinload(CoinOrder.user).selectinload(User.tribe),
                selectinload(CoinOrder.package),
            )
            .where(CoinOrder.status == OrderStatus.PENDING.value)
            .order_by(desc(CoinOrder.created_at))
            .limit(limit)
        )
    ).scalars().all()
    return list(rows)