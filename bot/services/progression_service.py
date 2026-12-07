import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import (
    EquipmentCatalog,
    EquipmentStatus,
    GameSetting,
    Transaction,
    TxType,
    User,
    UserEquipment,
)


class ProgressionError(Exception):
    """خطای قابل نمایش در سیستم درجه نظامی، استریک و دعوت دوستان."""


# (حداقل XP، آیکون، عنوان درجه، بونوس درصد حمله، بونوس درصد درآمد)
MILITARY_RANKS: list[tuple[int, str, str, int, int]] = [
    (0, "🪖", "سرباز", 0, 0),
    (250, "🔰", "سرجوخه", 2, 2),
    (750, "🎖️", "گروهبان", 4, 4),
    (1800, "⚔️", "ستوان", 6, 6),
    (3800, "⭐", "سروان", 8, 8),
    (7000, "🌟", "سرگرد", 10, 10),
    (12000, "🦅", "سرهنگ", 12, 12),
    (20000, "👑", "ژنرال", 15, 15),
]

# جوایز استریک ۷ روزه: روز -> (سکه، XP، کد تجهیز رایگان یا None)
STREAK_REWARDS: dict[int, tuple[int, int, str | None]] = {
    1: (200, 20, None),
    2: (350, 30, None),
    3: (500, 40, None),
    4: (750, 55, None),
    5: (1000, 75, None),
    6: (1500, 100, None),
    7: (2500, 200, "f_14"),
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


async def _get_setting_int(session: AsyncSession, key: str, default: int) -> int:
    row = await session.get(GameSetting, key)
    if not row:
        return default
    try:
        return int(float(row.value))
    except ValueError:
        return default


def is_battlepass_active(user: User, now: datetime | None = None) -> bool:
    if not user.bp_expires_at:
        return False
    ref = now or _utcnow()
    return _ensure_utc(user.bp_expires_at) > ref


def get_military_rank(xp: int) -> dict:
    current = MILITARY_RANKS[0]
    next_xp: int | None = None
    for idx, item in enumerate(MILITARY_RANKS):
        if xp >= item[0]:
            current = item
            next_xp = (
                MILITARY_RANKS[idx + 1][0]
                if idx + 1 < len(MILITARY_RANKS)
                else None
            )
    return {
        "min_xp": current[0],
        "icon": current[1],
        "title": current[2],
        "attack_bonus_pct": current[3],
        "income_bonus_pct": current[4],
        "next_xp": next_xp,
    }


def get_user_badges_prefix(user: User) -> str:
    parts: list[str] = []
    if user.medal_badge:
        parts.append(user.medal_badge)
    if is_battlepass_active(user):
        parts.append("👑VIP")
    rank = get_military_rank(user.xp)
    parts.append(rank["icon"])
    return " ".join(parts)


async def grant_user_xp(
    session: AsyncSession, user: User, base_xp: int
) -> int:
    if base_xp <= 0:
        return 0
    gained = base_xp
    if is_battlepass_active(user):
        bp_xp_pct = await _get_setting_int(session, "battlepass_xp_bonus_percent", 25)
        gained = int(round(base_xp * (1.0 + bp_xp_pct / 100.0)))
    user.xp = int(user.xp or 0) + gained
    return gained


def get_streak_status(user: User) -> dict:
    now = _utcnow()
    today = now.strftime("%Y-%m-%d")
    yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")

    already_claimed = user.last_streak_date == today
    if already_claimed:
        current = max(1, int(user.streak_days or 1))
        next_day = (current % 7) + 1
    elif user.last_streak_date == yesterday:
        current = int(user.streak_days or 0)
        next_day = (current % 7) + 1
    else:
        current = 0
        next_day = 1

    return {
        "already_claimed": already_claimed,
        "current_streak": current,
        "next_day": next_day,
        "rewards": STREAK_REWARDS,
    }


async def claim_daily_streak(session: AsyncSession, user_id: int) -> dict:
    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise ProgressionError("کاربر یافت نشد.")

    now = _utcnow()
    today = now.strftime("%Y-%m-%d")
    yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")

    if user.last_streak_date == today:
        raise ProgressionError("پاداش حضور متوالی امروز را قبلاً دریافت کرده‌اید! فردا دوباره سر بزنید.")

    if user.last_streak_date == yesterday:
        new_day = (int(user.streak_days or 0) % 7) + 1
    else:
        new_day = 1

    coins, base_xp, equip_code = STREAK_REWARDS[new_day]
    user.streak_days = new_day
    user.last_streak_date = today
    user.salam_coin += coins
    xp_gain = await grant_user_xp(session, user, base_xp)

    equip_name: str | None = None
    if equip_code:
        catalog = (
            await session.execute(
                select(EquipmentCatalog).where(EquipmentCatalog.code == equip_code)
            )
        ).scalar_one_or_none()
        if catalog:
            equip_name = catalog.name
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
                existing.quantity += 1
            else:
                session.add(
                    UserEquipment(
                        user_id=user.id,
                        tribe_id=user.tribe_id,
                        is_shared=False,
                        catalog_id=catalog.id,
                        level=1,
                        quantity=1,
                        status=EquipmentStatus.FREE.value,
                        operation_id=None,
                    )
                )
            await session.flush()
            from bot.services.market_service import recalculate_user_power

            await recalculate_user_power(session, user.id)
        else:
            # اگر تجهیز یافت نشد، معادل سکه اضافه بده
            coins += 2000
            user.salam_coin += 2000

    extra_desc = f" + ۱ عدد {equip_name}" if equip_name else ""
    session.add(
        Transaction(
            idempotency_key=f"streak:{user.id}:{today}",
            user_id=user.id,
            tribe_id=user.tribe_id,
            tx_type=TxType.STREAK_REWARD.value,
            amount=coins,
            fee=0,
            balance_after=user.salam_coin,
            description=f"پاداش حضور متوالی روز {new_day} (+{xp_gain} XP{extra_desc})",
        )
    )
    await session.commit()
    return {
        "day": new_day,
        "coins": coins,
        "xp": xp_gain,
        "equip_name": equip_name,
        "balance": user.salam_coin,
    }


async def apply_referral_bonus(
    session: AsyncSession, new_user: User, inviter_tg_id: int
) -> dict | None:
    """اعمال پاداش دعوت به هر دو بازیکن هنگام ثبت‌نام بازیکن جدید (بدون commit؛ داخل تراکنش ثبت‌نام)."""
    if inviter_tg_id == new_user.telegram_id:
        return None

    inviter = (
        await session.execute(
            select(User)
            .where(User.telegram_id == inviter_tg_id, User.is_banned.is_(False))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not inviter:
        return None

    inviter_reward = await _get_setting_int(session, "referral_reward_inviter", 800)
    invitee_reward = await _get_setting_int(session, "referral_reward_invitee", 500)

    new_user.referred_by_id = inviter.id

    if inviter_reward > 0:
        inviter.salam_coin += inviter_reward
        inviter_xp = await grant_user_xp(session, inviter, 100)
        session.add(
            Transaction(
                idempotency_key=f"ref_inviter:{new_user.id}:{uuid.uuid4().hex[:6]}",
                user_id=inviter.id,
                counterparty_id=new_user.id,
                tribe_id=inviter.tribe_id,
                tx_type=TxType.REFERRAL_REWARD.value,
                amount=inviter_reward,
                fee=0,
                balance_after=inviter.salam_coin,
                description=f"پاداش دعوت از {new_user.full_name} (+{inviter_xp} XP)",
            )
        )

    if invitee_reward > 0:
        new_user.salam_coin += invitee_reward
        invitee_xp = await grant_user_xp(session, new_user, 50)
        session.add(
            Transaction(
                idempotency_key=f"ref_invitee:{new_user.id}:{uuid.uuid4().hex[:6]}",
                user_id=new_user.id,
                counterparty_id=inviter.id,
                tribe_id=new_user.tribe_id,
                tx_type=TxType.REFERRAL_REWARD.value,
                amount=invitee_reward,
                fee=0,
                balance_after=new_user.salam_coin,
                description=f"هدیه ورود با لینک دعوت {inviter.full_name} (+{invitee_xp} XP)",
            )
        )

    return {
        "inviter_tg_id": inviter.telegram_id,
        "inviter_name": inviter.full_name,
        "inviter_reward": inviter_reward,
        "invitee_reward": invitee_reward,
    }


async def get_referral_count(session: AsyncSession, user_id: int) -> int:
    res = (
        await session.execute(
            select(func.count(User.id)).where(User.referred_by_id == user_id)
        )
    ).scalar_one()
    return int(res)