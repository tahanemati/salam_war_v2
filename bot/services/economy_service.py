import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.services.progression_service import (
    get_military_rank,
    grant_user_xp,
    is_battlepass_active,
)
from db.models import (
    BankDeposit,
    GameSetting,
    StakeStatus,
    Territory,
    Transaction,
    Tribe,
    TribeUpgrade,
    TxType,
    User,
    WorkbookPlan,
    WorkbookStake,
    WorldEvent,
)


class EconomyError(Exception):
    """خطای قابل نمایش به کاربر در عملیات اقتصادی."""


_FA_TO_EN = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


async def get_setting_str(session: AsyncSession, key: str, default: str) -> str:
    row = await session.get(GameSetting, key)
    return row.value if row else default


async def get_setting_int(session: AsyncSession, key: str, default: int) -> int:
    val = await get_setting_str(session, key, str(default))
    try:
        return int(float(val))
    except ValueError:
        return default


async def get_setting_float(session: AsyncSession, key: str, default: float) -> float:
    val = await get_setting_str(session, key, str(default))
    try:
        return float(val)
    except ValueError:
        return default


async def get_tribe_territory_bonuses(
    session: AsyncSession, tribe_id: int
) -> dict[str, int]:
    """استخراج مجموع درصد بونوس مناطق تحت کنترل قبیله (درآمد، حمله، دفاع، امتیاز)."""
    labels = (
        await session.execute(
            select(Territory.bonus_label).where(Territory.owner_tribe_id == tribe_id)
        )
    ).scalars().all()
    bonuses = {"income": 0, "attack": 0, "defense": 0, "score": 0}
    for lbl in labels:
        norm = (lbl or "").translate(_FA_TO_EN)
        m = re.search(r"(\d+)", norm)
        if not m:
            continue
        val = int(m.group(1))
        if "درآمد" in norm:
            bonuses["income"] += val
        elif "حمله" in norm:
            bonuses["attack"] += val
        elif "دفاع" in norm:
            bonuses["defense"] += val
        elif "امتیاز" in norm:
            bonuses["score"] += val
    return bonuses


async def get_tribe_tech_bonuses(
    session: AsyncSession, tribe_id: int
) -> dict[str, int]:
    """استخراج مجموع بونوس‌های فناوری قبیله (Tech Tree)."""
    rows = (
        await session.execute(
            select(TribeUpgrade).where(TribeUpgrade.tribe_id == tribe_id)
        )
    ).scalars().all()
    bonuses = {"income": 0, "attack": 0, "defense": 0, "max_hp": 0}
    for r in rows:
        lvl = max(0, int(r.level or 0))
        if r.upgrade_code == "economy":
            bonuses["income"] += lvl * 5
        elif r.upgrade_code == "weapons":
            bonuses["attack"] += lvl * 5
        elif r.upgrade_code == "radar":
            bonuses["defense"] += lvl * 5
        elif r.upgrade_code == "fortress":
            bonuses["max_hp"] += lvl * 200
    return bonuses


async def get_active_hourly_multiplier(
    session: AsyncSession,
) -> tuple[float, str | None]:
    """بررسی وجود رویداد زنده افزایش درآمد ساعتی (مثلاً ساعت طلایی ۲×)."""
    now = utcnow()
    ev = (
        await session.execute(
            select(WorldEvent)
            .where(
                WorldEvent.event_type == "double_hourly",
                WorldEvent.is_active.is_(True),
                WorldEvent.ends_at > now,
            )
            .order_by(desc(WorldEvent.multiplier))
            .limit(1)
        )
    ).scalar_one_or_none()
    if ev and ev.multiplier > 1.0:
        return float(ev.multiplier), ev.title
    return 1.0, None


async def _ensure_idempotent(session: AsyncSession, key: str) -> None:
    exists = await session.execute(
        select(Transaction.id).where(Transaction.idempotency_key == key)
    )
    if exists.scalar_one_or_none() is not None:
        raise EconomyError("این تراکنش قبلاً پردازش شده است.")


async def get_user_financial_summary(session: AsyncSession, user_id: int) -> dict:
    bank_locked = (
        await session.execute(
            select(func.coalesce(func.sum(BankDeposit.principal), 0)).where(
                BankDeposit.user_id == user_id,
                BankDeposit.status == StakeStatus.ACTIVE.value,
            )
        )
    ).scalar_one()

    wb_locked = (
        await session.execute(
            select(func.coalesce(func.sum(WorkbookStake.principal), 0)).where(
                WorkbookStake.user_id == user_id,
                WorkbookStake.status == StakeStatus.ACTIVE.value,
            )
        )
    ).scalar_one()

    wb_count = (
        await session.execute(
            select(func.count(WorkbookStake.id)).where(
                WorkbookStake.user_id == user_id,
                WorkbookStake.status == StakeStatus.ACTIVE.value,
            )
        )
    ).scalar_one()

    return {
        "bank_locked": int(bank_locked),
        "workbook_locked": int(wb_locked),
        "active_workbooks": int(wb_count),
    }


async def find_user_by_identifier(
    session: AsyncSession, identifier: str
) -> User | None:
    cleaned = identifier.strip()
    if cleaned.startswith("@"):
        cleaned = cleaned[1:]
        stmt = (
            select(User)
            .options(selectinload(User.tribe))
            .where(func.lower(User.username) == cleaned.lower())
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    if cleaned.isdigit():
        stmt = (
            select(User)
            .options(selectinload(User.tribe))
            .where(User.telegram_id == int(cleaned))
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    stmt = (
        select(User)
        .options(selectinload(User.tribe))
        .where(func.lower(User.username) == cleaned.lower())
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def transfer_coins(
    session: AsyncSession,
    sender_user_id: int,
    receiver_user_id: int,
    amount: int,
    idempotency_key: str,
) -> dict:
    if sender_user_id == receiver_user_id:
        raise EconomyError("امکان انتقال سکه به خودتان وجود ندارد.")

    min_amount = await get_setting_int(session, "transfer_min_amount", 50)
    if amount < min_amount:
        raise EconomyError(f"حداقل مبلغ انتقال {min_amount:,} Salam Coin است.")

    fee_percent = await get_setting_float(session, "transfer_fee_percent", 2.0)
    min_hours = await get_setting_int(session, "transfer_min_account_hours", 0)

    await _ensure_idempotent(session, f"{idempotency_key}:out")

    first_id, second_id = sorted([sender_user_id, receiver_user_id])
    rows = (
        await session.execute(
            select(User)
            .where(User.id.in_([first_id, second_id]))
            .order_by(User.id)
            .with_for_update()
        )
    ).scalars().all()

    users_map = {u.id: u for u in rows}
    sender = users_map.get(sender_user_id)
    receiver = users_map.get(receiver_user_id)

    if not sender or not receiver:
        raise EconomyError("کاربر مبدا یا مقصد یافت نشد.")
    if receiver.is_banned:
        raise EconomyError("حساب مقصد مسدود است و امکان انتقال وجود ندارد.")

    if min_hours > 0:
        age = utcnow() - ensure_utc(sender.created_at)
        if age < timedelta(hours=min_hours):
            raise EconomyError(
                f"برای جلوگیری از تقلب، اکانت‌های جدید پس از {min_hours} ساعت مجاز به انتقال سکه هستند."
            )

    fee = max(1, int(amount * fee_percent / 100)) if fee_percent > 0 else 0
    total_deduct = amount + fee

    if sender.salam_coin < total_deduct:
        raise EconomyError(
            f"موجودی کافی نیست. مبلغ کل با کارمزد ({fee:,} SC): {total_deduct:,} SC"
        )

    sender.salam_coin -= total_deduct
    receiver.salam_coin += amount

    session.add(
        Transaction(
            idempotency_key=f"{idempotency_key}:out",
            user_id=sender.id,
            counterparty_id=receiver.id,
            tx_type=TxType.TRANSFER_OUT.value,
            amount=-total_deduct,
            fee=fee,
            balance_after=sender.salam_coin,
            description=f"انتقال به {receiver.full_name} ({receiver.telegram_id})",
        )
    )
    session.add(
        Transaction(
            idempotency_key=f"{idempotency_key}:in",
            user_id=receiver.id,
            counterparty_id=sender.id,
            tx_type=TxType.TRANSFER_IN.value,
            amount=amount,
            fee=0,
            balance_after=receiver.salam_coin,
            description=f"دریافت از {sender.full_name} ({sender.telegram_id})",
        )
    )

    await session.commit()
    return {
        "amount": amount,
        "fee": fee,
        "total_deduct": total_deduct,
        "sender_balance": sender.salam_coin,
        "receiver_tg_id": receiver.telegram_id,
        "receiver_name": receiver.full_name,
    }


async def donate_to_treasury(
    session: AsyncSession,
    user_id: int,
    amount: int,
    idempotency_key: str,
) -> dict:
    if amount < 100:
        raise EconomyError("حداقل مبلغ کمک به خزانه قبیله ۱۰۰ Salam Coin است.")

    await _ensure_idempotent(session, idempotency_key)

    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise EconomyError("کاربر یافت نشد.")

    tribe = (
        await session.execute(
            select(Tribe).where(Tribe.id == user.tribe_id).with_for_update()
        )
    ).scalar_one()

    if user.salam_coin < amount:
        raise EconomyError("موجودی کیف پول شما کافی نیست.")

    score_gain = max(1, amount // 500)
    user.salam_coin -= amount
    tribe.treasury += amount
    tribe.total_score += score_gain
    xp_gain = await grant_user_xp(session, user, min(150, max(5, amount // 200)))

    session.add(
        Transaction(
            idempotency_key=idempotency_key,
            user_id=user.id,
            tribe_id=tribe.id,
            tx_type=TxType.TREASURY_DONATE.value,
            amount=-amount,
            fee=0,
            balance_after=user.salam_coin,
            description=f"واریز به خزانه قبیله {tribe.name} (+{xp_gain} XP)",
        )
    )
    await session.commit()
    return {
        "amount": amount,
        "tribe_name": tribe.name,
        "tribe_treasury": tribe.treasury,
        "score_gain": score_gain,
        "xp_gain": xp_gain,
        "user_balance": user.salam_coin,
    }


async def claim_hourly_income(session: AsyncSession, user_id: int) -> dict:
    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise EconomyError("کاربر یافت نشد.")

    now = utcnow()
    if user.last_hourly_claim_at is not None:
        elapsed = now - ensure_utc(user.last_hourly_claim_at)
        if elapsed < timedelta(hours=1):
            remaining = timedelta(hours=1) - elapsed
            mins = int(remaining.total_seconds() // 60)
            secs = int(remaining.total_seconds() % 60)
            raise EconomyError(
                f"درآمد ساعتی شما هنوز آماده نیست.\n⏳ زمان باقی‌مانده: {mins} دقیقه و {secs} ثانیه"
            )

    base_income = await get_setting_int(session, "hourly_income_base", 150)
    per_1k_wb = await get_setting_int(session, "hourly_income_per_workbook", 50)
    wb_cap = await get_setting_int(session, "hourly_workbook_bonus_cap", 1000)

    # اصلاح بالانس ورژن ۲: محاسبه بونوس ساعتی بر اساس اصل سرمایه قفل‌شده (نه تعداد)
    wb_principal = int(
        (
            await session.execute(
                select(func.coalesce(func.sum(WorkbookStake.principal), 0)).where(
                    WorkbookStake.user_id == user.id,
                    WorkbookStake.status == StakeStatus.ACTIVE.value,
                )
            )
        ).scalar_one()
    )
    wb_bonus = min(wb_cap, (wb_principal // 1000) * per_1k_wb)

    terr_pct = (await get_tribe_territory_bonuses(session, user.tribe_id))["income"]
    tech_pct = (await get_tribe_tech_bonuses(session, user.tribe_id))["income"]
    rank_pct = get_military_rank(user.xp)["income_bonus_pct"]
    bp_pct = (
        await get_setting_int(session, "battlepass_hourly_bonus_percent", 20)
        if is_battlepass_active(user, now)
        else 0
    )

    total_bonus_pct = terr_pct + tech_pct + rank_pct + bp_pct
    subtotal = base_income + wb_bonus
    pct_bonus = int(subtotal * total_bonus_pct / 100)

    event_mult, event_title = await get_active_hourly_multiplier(session)
    total_income = int(round((subtotal + pct_bonus) * event_mult))

    user.salam_coin += total_income
    user.last_hourly_claim_at = now
    xp_gain = await grant_user_xp(session, user, 15)

    parts = [f"پایه {base_income}", f"کتاب‌کار {wb_bonus}"]
    if pct_bonus > 0:
        parts.append(f"بونوس‌ها +{total_bonus_pct}% ({pct_bonus})")
    if event_mult > 1.0:
        parts.append(f"رویداد ×{event_mult:g}")

    session.add(
        Transaction(
            idempotency_key=f"hourly:{user.id}:{int(now.timestamp())}",
            user_id=user.id,
            tx_type=TxType.HOURLY_INCOME.value,
            amount=total_income,
            fee=0,
            balance_after=user.salam_coin,
            description=f"درآمد ساعتی ({' + '.join(parts)})",
        )
    )
    await session.commit()
    return {
        "base": base_income,
        "bonus": wb_bonus,
        "territory_pct": terr_pct,
        "tech_pct": tech_pct,
        "rank_pct": rank_pct,
        "bp_pct": bp_pct,
        "total_bonus_pct": total_bonus_pct,
        "pct_bonus": pct_bonus,
        "event_mult": event_mult,
        "event_title": event_title,
        "xp_gain": xp_gain,
        "total": total_income,
        "balance": user.salam_coin,
    }


async def create_bank_deposit(
    session: AsyncSession,
    user_id: int,
    amount: int,
    lock_days: int,
    idempotency_key: str,
) -> dict:
    rate_key_map = {7: "bank_rate_7d", 14: "bank_rate_14d", 30: "bank_rate_30d"}
    if lock_days not in rate_key_map:
        raise EconomyError("مدت سپرده نامعتبر است.")

    min_dep = await get_setting_int(session, "bank_min_deposit", 500)
    if amount < min_dep:
        raise EconomyError(f"حداقل مبلغ سپرده‌گذاری {min_dep:,} Salam Coin است.")

    await _ensure_idempotent(session, idempotency_key)

    default_rates = {7: 3.0, 14: 4.0, 30: 5.0}
    daily_rate = await get_setting_float(
        session, rate_key_map[lock_days], default_rates[lock_days]
    )

    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise EconomyError("کاربر یافت نشد.")
    if user.salam_coin < amount:
        raise EconomyError("موجودی آزاد شما کافی نیست.")

    now = utcnow()
    matures_at = now + timedelta(days=lock_days)

    user.salam_coin -= amount
    deposit = BankDeposit(
        user_id=user.id,
        principal=amount,
        daily_rate_percent=daily_rate,
        lock_days=lock_days,
        last_payout_at=now,
        matures_at=matures_at,
        status=StakeStatus.ACTIVE.value,
    )
    session.add(deposit)
    session.add(
        Transaction(
            idempotency_key=idempotency_key,
            user_id=user.id,
            tx_type=TxType.BANK_DEPOSIT.value,
            amount=-amount,
            fee=0,
            balance_after=user.salam_coin,
            description=f"سپرده بانکی {lock_days} روزه با سود روزانه {daily_rate}%",
        )
    )
    await session.commit()
    return {
        "deposit_id": deposit.id,
        "principal": amount,
        "lock_days": lock_days,
        "daily_rate": daily_rate,
        "daily_profit": int(amount * daily_rate / 100),
        "balance": user.salam_coin,
    }


async def withdraw_bank_deposit(
    session: AsyncSession, user_id: int, deposit_id: int
) -> dict:
    deposit = (
        await session.execute(
            select(BankDeposit)
            .where(BankDeposit.id == deposit_id, BankDeposit.user_id == user_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not deposit or deposit.status != StakeStatus.ACTIVE.value:
        raise EconomyError("این سپرده فعال نیست یا قبلاً برداشت شده است.")

    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one()

    now = utcnow()
    is_matured = now >= ensure_utc(deposit.matures_at)

    penalty = 0
    if not is_matured:
        penalty_pct = await get_setting_float(session, "bank_early_penalty_percent", 15.0)
        penalty = int(deposit.principal * penalty_pct / 100)
        deposit.status = StakeStatus.CANCELLED.value
    else:
        deposit.status = StakeStatus.COMPLETED.value

    payout = deposit.principal - penalty
    user.salam_coin += payout

    session.add(
        Transaction(
            idempotency_key=f"bank_withdraw:{deposit.id}",
            user_id=user.id,
            tx_type=TxType.BANK_WITHDRAW.value,
            amount=payout,
            fee=penalty,
            balance_after=user.salam_coin,
            description=(
                f"برداشت سررسید سپرده #{deposit.id}"
                if is_matured
                else f"شکستن زودهنگام سپرده #{deposit.id} (جریمه {penalty:,} SC)"
            ),
        )
    )
    await session.commit()
    return {
        "is_matured": is_matured,
        "principal": deposit.principal,
        "penalty": penalty,
        "payout": payout,
        "balance": user.salam_coin,
    }


async def buy_workbook_stake(
    session: AsyncSession,
    user_id: int,
    plan_id: int,
    idempotency_key: str,
) -> dict:
    await _ensure_idempotent(session, idempotency_key)

    plan = await session.get(WorkbookPlan, plan_id)
    if not plan or not plan.is_active:
        raise EconomyError("این کتاب‌کار در حال حاضر موجود نیست.")

    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise EconomyError("کاربر یافت نشد.")

    if user.salam_coin < plan.price:
        raise EconomyError(
            f"موجودی کافی نیست. قیمت {plan.title}: {plan.price:,} Salam Coin"
        )

    tribe = (
        await session.execute(
            select(Tribe).where(Tribe.id == user.tribe_id).with_for_update()
        )
    ).scalar_one()

    now = utcnow()
    matures_at = now + timedelta(days=plan.lock_days)

    user.salam_coin -= plan.price
    terr_score_pct = (await get_tribe_territory_bonuses(session, tribe.id))["score"]
    instant_score = plan.instant_tribe_score + int(
        plan.instant_tribe_score * terr_score_pct / 100
    )
    tribe.total_score += instant_score
    await grant_user_xp(session, user, max(20, plan.price // 150))

    stake = WorkbookStake(
        user_id=user.id,
        tribe_id=tribe.id,
        plan_id=plan.id,
        principal=plan.price,
        daily_profit=plan.daily_profit,
        daily_tribe_score=plan.daily_tribe_score,
        last_payout_at=now,
        matures_at=matures_at,
        status=StakeStatus.ACTIVE.value,
    )
    session.add(stake)
    session.add(
        Transaction(
            idempotency_key=idempotency_key,
            user_id=user.id,
            tribe_id=tribe.id,
            tx_type=TxType.WORKBOOK_BUY.value,
            amount=-plan.price,
            fee=0,
            balance_after=user.salam_coin,
            description=f"خرید و فعال‌سازی {plan.title} (+{instant_score} امتیاز قبیله)",
        )
    )
    await session.commit()
    return {
        "stake_id": stake.id,
        "plan_title": plan.title,
        "price": plan.price,
        "lock_days": plan.lock_days,
        "daily_profit": plan.daily_profit,
        "instant_score": instant_score,
        "daily_score": plan.daily_tribe_score,
        "tribe_name": tribe.name,
        "balance": user.salam_coin,
    }


async def unstake_workbook(
    session: AsyncSession, user_id: int, stake_id: int
) -> dict:
    stake = (
        await session.execute(
            select(WorkbookStake)
            .options(selectinload(WorkbookStake.plan))
            .where(WorkbookStake.id == stake_id, WorkbookStake.user_id == user_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not stake or stake.status != StakeStatus.ACTIVE.value:
        raise EconomyError("این کتاب‌کار فعال نیست یا قبلاً بازخرید شده است.")

    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one()

    now = utcnow()
    is_matured = now >= ensure_utc(stake.matures_at)

    penalty = 0
    if not is_matured:
        penalty_pct = await get_setting_float(
            session, "workbook_early_penalty_percent", 20.0
        )
        penalty = int(stake.principal * penalty_pct / 100)
        stake.status = StakeStatus.CANCELLED.value
    else:
        stake.status = StakeStatus.COMPLETED.value

    payout = stake.principal - penalty
    user.salam_coin += payout

    session.add(
        Transaction(
            idempotency_key=f"wb_unstake:{stake.id}",
            user_id=user.id,
            tribe_id=stake.tribe_id,
            tx_type=TxType.WORKBOOK_UNSTAKE.value,
            amount=payout,
            fee=penalty,
            balance_after=user.salam_coin,
            description=(
                f"بازخرید پایان دوره {stake.plan.title} (#{stake.id})"
                if is_matured
                else f"لغو زودهنگام {stake.plan.title} (#{stake.id} - جریمه {penalty:,} SC)"
            ),
        )
    )
    await session.commit()
    return {
        "plan_title": stake.plan.title,
        "is_matured": is_matured,
        "principal": stake.principal,
        "penalty": penalty,
        "payout": payout,
        "balance": user.salam_coin,
    }


async def get_user_transactions(
    session: AsyncSession, user_id: int, page: int = 1, per_page: int = 8
) -> tuple[list[Transaction], int]:
    total = (
        await session.execute(
            select(func.count(Transaction.id)).where(Transaction.user_id == user_id)
        )
    ).scalar_one()

    rows = (
        await session.execute(
            select(Transaction)
            .where(Transaction.user_id == user_id)
            .order_by(desc(Transaction.created_at), desc(Transaction.id))
            .offset((page - 1) * per_page)
            .limit(per_page)
        )
    ).scalars().all()

    return list(rows), int(total)


async def process_scheduled_payouts(session: AsyncSession) -> dict:
    """توزیع سود روزانه سپرده‌های بانکی و کتاب‌کارها با اعمال بونوس واقعی مناطق و اعلان تلگرام."""
    now = utcnow()
    cutoff = now - timedelta(hours=24)
    bank_paid_count = 0
    wb_paid_count = 0
    notifications: list[tuple[int, str]] = []

    terr_cache: dict[int, dict[str, int]] = {}
    tech_cache: dict[int, dict[str, int]] = {}

    async def _tribe_income_pct(tribe_id: int) -> int:
        if tribe_id not in terr_cache:
            terr_cache[tribe_id] = await get_tribe_territory_bonuses(session, tribe_id)
        if tribe_id not in tech_cache:
            tech_cache[tribe_id] = await get_tribe_tech_bonuses(session, tribe_id)
        return terr_cache[tribe_id]["income"] + tech_cache[tribe_id]["income"]

    async def _tribe_score_pct(tribe_id: int) -> int:
        if tribe_id not in terr_cache:
            terr_cache[tribe_id] = await get_tribe_territory_bonuses(session, tribe_id)
        return terr_cache[tribe_id]["score"]

    # ۱. سود روزانه سپرده‌های بانکی
    due_deposits = (
        await session.execute(
            select(BankDeposit)
            .where(
                BankDeposit.status == StakeStatus.ACTIVE.value,
                BankDeposit.last_payout_at <= cutoff,
            )
            .with_for_update()
        )
    ).scalars().all()

    for dep in due_deposits:
        last_p = ensure_utc(dep.last_payout_at)
        matures = ensure_utc(dep.matures_at)
        effective_now = min(now, matures)
        days_due = int((effective_now - last_p).total_seconds() // 86400)
        if days_due <= 0:
            continue

        user = (
            await session.execute(
                select(User).where(User.id == dep.user_id).with_for_update()
            )
        ).scalar_one_or_none()
        if not user or user.is_banned:
            continue

        base_profit = int(dep.principal * dep.daily_rate_percent / 100) * days_due
        inc_pct = await _tribe_income_pct(user.tribe_id)
        extra = int(base_profit * inc_pct / 100)
        profit = base_profit + extra
        if profit <= 0:
            continue

        user.salam_coin += profit
        dep.total_profit_paid += profit
        dep.last_payout_at = last_p + timedelta(days=days_due)

        extra_txt = f" (+{inc_pct}% بونوس قبیله)" if extra > 0 else ""
        session.add(
            Transaction(
                idempotency_key=f"bank_profit:{dep.id}:{int(dep.last_payout_at.timestamp())}",
                user_id=user.id,
                tx_type=TxType.BANK_PROFIT.value,
                amount=profit,
                fee=0,
                balance_after=user.salam_coin,
                description=f"سود خودکار {days_due} روزه سپرده #{dep.id}{extra_txt}",
            )
        )
        notifications.append(
            (
                user.telegram_id,
                f"💹 <b>سود روزانه سپرده بانکی #{dep.id} واریز شد!</b>\n"
                f"💵 مبلغ واریزی: <b>+{profit:,} SC</b>{extra_txt}\n"
                f"💰 موجودی آزاد جدید: <b>{user.salam_coin:,} SC</b>",
            )
        )
        bank_paid_count += 1

    # ۲. سود روزانه و امتیاز قبیله کتاب‌کارهای سلام
    due_stakes = (
        await session.execute(
            select(WorkbookStake)
            .options(selectinload(WorkbookStake.plan))
            .where(
                WorkbookStake.status == StakeStatus.ACTIVE.value,
                WorkbookStake.last_payout_at <= cutoff,
            )
            .with_for_update()
        )
    ).scalars().all()

    for st in due_stakes:
        last_p = ensure_utc(st.last_payout_at)
        matures = ensure_utc(st.matures_at)
        effective_now = min(now, matures)
        days_due = int((effective_now - last_p).total_seconds() // 86400)
        if days_due <= 0:
            continue

        user = (
            await session.execute(
                select(User).where(User.id == st.user_id).with_for_update()
            )
        ).scalar_one_or_none()
        if not user or user.is_banned:
            continue

        tribe = (
            await session.execute(
                select(Tribe).where(Tribe.id == st.tribe_id).with_for_update()
            )
        ).scalar_one_or_none()

        inc_pct = await _tribe_income_pct(st.tribe_id)
        score_pct = await _tribe_score_pct(st.tribe_id)

        base_profit = st.daily_profit * days_due
        extra = int(base_profit * inc_pct / 100)
        profit = base_profit + extra

        base_score = st.daily_tribe_score * days_due
        score = base_score + int(base_score * score_pct / 100)

        user.salam_coin += profit
        st.total_profit_paid += profit
        st.last_payout_at = last_p + timedelta(days=days_due)

        if tribe:
            tribe.total_score += score

        extra_txt = f" (+{inc_pct}% بونوس قبیله)" if extra > 0 else ""
        session.add(
            Transaction(
                idempotency_key=f"wb_profit:{st.id}:{int(st.last_payout_at.timestamp())}",
                user_id=user.id,
                tribe_id=st.tribe_id,
                tx_type=TxType.WORKBOOK_PROFIT.value,
                amount=profit,
                fee=0,
                balance_after=user.salam_coin,
                description=f"سود {days_due} روزه {st.plan.title}{extra_txt} (+{score} امتیاز قبیله)",
            )
        )
        notifications.append(
            (
                user.telegram_id,
                f"📈 <b>سود روزانه {st.plan.title} واریز شد!</b>\n"
                f"💵 مبلغ واریزی: <b>+{profit:,} SC</b>{extra_txt}\n"
                f"⭐ امتیاز ثبت‌شده برای قبیله: <b>+{score:,}</b>\n"
                f"💰 موجودی آزاد جدید: <b>{user.salam_coin:,} SC</b>",
            )
        )
        wb_paid_count += 1

    if bank_paid_count or wb_paid_count:
        await session.commit()

    return {
        "bank_paid": bank_paid_count,
        "workbook_paid": wb_paid_count,
        "notifications": notifications,
    }


def new_idempotency_key(prefix: str) -> str:
    return f"{prefix}:{uuid.uuid4().hex}"