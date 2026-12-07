import html
import json
import math
import random
from datetime import timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.config import settings
from bot.services.diplomacy_service import (
    get_allied_tribe_ids,
    get_attack_block_reason,
)
from bot.services.economy_service import (
    ensure_utc,
    get_setting_float,
    get_setting_int,
    get_tribe_tech_bonuses,
    get_tribe_territory_bonuses,
    new_idempotency_key,
    utcnow,
)
from bot.services.market_service import calc_unit_power, recalculate_user_power
from bot.services.media_service import record_news_event
from bot.services.progression_service import get_military_rank, grant_user_xp
from db.models import (
    EquipmentCategory,
    EquipmentStatus,
    Operation,
    OperationParticipant,
    OperationSnapshot,
    OperationStatus,
    OperationType,
    ParticipantStatus,
    Territory,
    Transaction,
    Tribe,
    TribeRevivalVote,
    TribeStatus,
    TxType,
    User,
    UserEquipment,
    UserRole,
)


class CombatError(Exception):
    """خطای قابل نمایش به کاربر در سیستم جنگ، دفاع و سقوط قبایل."""


async def _merge_or_create_stack(
    session: AsyncSession,
    user_id: int | None,
    tribe_id: int,
    is_shared: bool,
    catalog_id: int,
    level: int,
    quantity: int,
    status: str,
    operation_id: int | None = None,
) -> UserEquipment:
    if quantity <= 0:
        raise CombatError("تعداد تجهیز نامعتبر است.")

    user_cond = (
        UserEquipment.user_id.is_(None)
        if user_id is None
        else UserEquipment.user_id == user_id
    )
    op_cond = (
        UserEquipment.operation_id.is_(None)
        if operation_id is None
        else UserEquipment.operation_id == operation_id
    )
    stmt = (
        select(UserEquipment)
        .where(
            user_cond,
            UserEquipment.tribe_id == tribe_id,
            UserEquipment.is_shared.is_(is_shared),
            UserEquipment.catalog_id == catalog_id,
            UserEquipment.level == level,
            UserEquipment.status == status,
            op_cond,
        )
        .with_for_update()
    )
    existing = (await session.execute(stmt)).scalar_one_or_none()
    if existing:
        existing.quantity += quantity
        return existing

    created = UserEquipment(
        user_id=user_id,
        tribe_id=tribe_id,
        is_shared=is_shared,
        catalog_id=catalog_id,
        level=level,
        quantity=quantity,
        status=status,
        operation_id=operation_id,
    )
    session.add(created)
    await session.flush()
    return created


async def recalculate_tribe_power(session: AsyncSession, tribe_id: int) -> tuple[int, int]:
    """محاسبه قدرت دفاعی مستقر و کل توان تهاجمی قبیله از روی تجهیزات واقعی (شخصی + مشترک)."""
    step_pct = await get_setting_float(session, "upgrade_power_step_percent", 20.0)

    stacks = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.tribe_id == tribe_id,
                UserEquipment.quantity > 0,
            )
        )
    ).scalars().all()

    total_atk = 0
    total_def = 0
    for st in stacks:
        if st.catalog.base_attack > 0:
            total_atk += (
                calc_unit_power(st.catalog.base_attack, st.level, step_pct) * st.quantity
            )
        if st.catalog.base_defense > 0 and (
            st.status == EquipmentStatus.DEFENSE.value
            or (st.is_shared and st.status != EquipmentStatus.IN_ATTACK.value)
        ):
            total_def += (
                calc_unit_power(st.catalog.base_defense, st.level, step_pct) * st.quantity
            )

    tribe = await session.get(Tribe, tribe_id)
    if tribe:
        tribe.attack_power = total_atk
        tribe.defense_power = total_def

    return total_atk, total_def


# ════════════════════ سیستم دفاع قبیله ════════════════════


async def assign_to_defense(
    session: AsyncSession, user_id: int, stack_id: int, assign_all: bool = False
) -> dict:
    user = await session.get(User, user_id)
    if not user:
        raise CombatError("کاربر یافت نشد.")

    tribe = await session.get(Tribe, user.tribe_id)
    if not tribe or tribe.status != TribeStatus.ACTIVE.value:
        raise CombatError("قبیله شما در وضعیت سقوط است؛ ابتدا قبیله را احیا کنید.")

    stack = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.id == stack_id,
                UserEquipment.user_id == user_id,
                UserEquipment.is_shared.is_(False),
                UserEquipment.status == EquipmentStatus.FREE.value,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not stack or stack.quantity < 1:
        raise CombatError("تجهیز آزاد مورد نظر در انبار یافت نشد.")
    if stack.catalog.base_defense <= 0:
        raise CombatError(
            "این تجهیز قابلیت دفاعی ندارد (فقط پدافندها و جنگنده‌ها قابل استقرار در دفاع هستند)."
        )

    qty = stack.quantity if assign_all else 1
    cat_id = stack.catalog_id
    cat_name = stack.catalog.name
    level = stack.level

    stack.quantity -= qty
    if stack.quantity == 0:
        await session.delete(stack)

    await _merge_or_create_stack(
        session=session,
        user_id=user.id,
        tribe_id=user.tribe_id,
        is_shared=False,
        catalog_id=cat_id,
        level=level,
        quantity=qty,
        status=EquipmentStatus.DEFENSE.value,
        operation_id=None,
    )
    await session.flush()
    _, tribe_def = await recalculate_tribe_power(session, user.tribe_id)
    await session.commit()

    return {"name": cat_name, "level": level, "qty": qty, "tribe_defense": tribe_def}


async def recall_from_defense(
    session: AsyncSession, user_id: int, stack_id: int, recall_all: bool = False
) -> dict:
    user = await session.get(User, user_id)
    if not user:
        raise CombatError("کاربر یافت نشد.")

    stack = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.id == stack_id,
                UserEquipment.user_id == user_id,
                UserEquipment.is_shared.is_(False),
                UserEquipment.status == EquipmentStatus.DEFENSE.value,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not stack or stack.quantity < 1:
        raise CombatError("تجهیز دفاعی مورد نظر یافت نشد.")

    qty = stack.quantity if recall_all else 1
    cat_id = stack.catalog_id
    cat_name = stack.catalog.name
    level = stack.level

    stack.quantity -= qty
    if stack.quantity == 0:
        await session.delete(stack)

    await _merge_or_create_stack(
        session=session,
        user_id=user.id,
        tribe_id=user.tribe_id,
        is_shared=False,
        catalog_id=cat_id,
        level=level,
        quantity=qty,
        status=EquipmentStatus.FREE.value,
        operation_id=None,
    )
    await session.flush()
    _, tribe_def = await recalculate_tribe_power(session, user.tribe_id)
    await session.commit()

    return {"name": cat_name, "level": level, "qty": qty, "tribe_defense": tribe_def}


# ════════════════════ سیستم ایجاد و مدیریت عملیات حمله ════════════════════


async def _validate_attack_target(
    session: AsyncSession,
    attacker_tribe: Tribe,
    target_tribe: Tribe,
    target_territory: Territory | None = None,
) -> None:
    if attacker_tribe.status != TribeStatus.ACTIVE.value:
        raise CombatError("قبیله شما سقوط کرده است و تا زمان احیا نمی‌تواند عملیات حمله اجرا کند.")
    if attacker_tribe.id == target_tribe.id:
        raise CombatError("امکان حمله به قبیله خودتان وجود ندارد.")
    if target_tribe.status != TribeStatus.ACTIVE.value:
        raise CombatError(f"قبیله {target_tribe.name} قبلاً سقوط کرده است.")

    block_reason = await get_attack_block_reason(session, attacker_tribe.id, target_tribe.id)
    if block_reason:
        raise CombatError(block_reason)

    now = utcnow()
    if target_tribe.shield_until is not None:
        shield_end = ensure_utc(target_tribe.shield_until)
        if shield_end > now:
            rem_mins = max(1, int((shield_end - now).total_seconds() // 60))
            raise CombatError(
                f"قبیله {target_tribe.name} تحت سپر حفاظتی است ({rem_mins} دقیقه باقی‌مانده)."
            )

    if target_territory is not None:
        if target_territory.is_capital:
            raise CombatError("پایتخت قبیله فقط با سقوط کامل پایگاه تصرف می‌شود.")
        if target_territory.owner_tribe_id != target_tribe.id:
            raise CombatError("مالکیت این منطقه تغییر کرده است.")
        if target_territory.protected_until is not None:
            prot_end = ensure_utc(target_territory.protected_until)
            if prot_end > now:
                rem_h = max(1, int(math.ceil((prot_end - now).total_seconds() / 3600)))
                raise CombatError(
                    f"منطقه {target_territory.name} تا {rem_h} ساعت دیگر تحت محافظت است."
                )


async def create_operation(
    session: AsyncSession,
    creator_user_id: int,
    target_tribe_id: int,
    op_type: str,
    target_territory_id: int | None = None,
) -> Operation:
    user = (
        await session.execute(
            select(User).options(selectinload(User.tribe)).where(User.id == creator_user_id)
        )
    ).scalar_one_or_none()
    if not user:
        raise CombatError("کاربر یافت نشد.")

    if op_type == OperationType.GROUP.value and user.role not in (
        UserRole.COMMANDER.value,
        UserRole.DEPUTY.value,
    ):
        raise CombatError(
            "⛔ فقط فرمانده و معاون قبیله مجاز به ایجاد عملیات حمله گروهی هستند!"
        )

    target_tribe = await session.get(Tribe, target_tribe_id)
    if not target_tribe:
        raise CombatError("قبیله هدف یافت نشد.")

    target_terr: Territory | None = None
    if target_territory_id:
        target_terr = await session.get(Territory, target_territory_id)
        if not target_terr:
            raise CombatError("منطقه هدف یافت نشد.")

    await _validate_attack_target(session, user.tribe, target_tribe, target_terr)

    existing_staging = (
        await session.execute(
            select(Operation).where(
                Operation.creator_user_id == user.id,
                Operation.status.in_(
                    [OperationStatus.STAGING.value, OperationStatus.RECRUITING.value]
                ),
            )
        )
    ).scalar_one_or_none()
    if existing_staging:
        raise CombatError(
            f"شما یک عملیات باز (#{existing_staging.id}) دارید. ابتدا آن را اجرا یا لغو کنید."
        )

    now = utcnow()
    if op_type == OperationType.GROUP.value:
        duration_mins = await get_setting_int(session, "group_op_duration_minutes", 30)
        status = OperationStatus.RECRUITING.value
        launch_at = now + timedelta(minutes=duration_mins)
    else:
        status = OperationStatus.STAGING.value
        launch_at = None

    op = Operation(
        op_type=op_type,
        status=status,
        creator_user_id=user.id,
        attacker_tribe_id=user.tribe_id,
        defender_tribe_id=target_tribe.id,
        target_territory_id=target_terr.id if target_terr else None,
        launch_at=launch_at,
    )
    session.add(op)
    if target_terr is not None:
        target_terr.is_contested = True
    await session.flush()

    session.add(
        OperationParticipant(
            operation_id=op.id,
            user_id=user.id,
            tribe_id=user.tribe_id,
            status=ParticipantStatus.JOINED.value,
            attack_power=0,
        )
    )
    await session.commit()
    return op


async def _recompute_operation_power(session: AsyncSession, operation_id: int) -> int:
    step_pct = await get_setting_float(session, "upgrade_power_step_percent", 20.0)

    locked = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.operation_id == operation_id,
                UserEquipment.status == EquipmentStatus.IN_ATTACK.value,
                UserEquipment.quantity > 0,
            )
        )
    ).scalars().all()

    per_user: dict[int, int] = {}
    total_atk = 0
    for st in locked:
        p = calc_unit_power(st.catalog.base_attack, st.level, step_pct) * st.quantity
        total_atk += p
        if st.user_id:
            per_user[st.user_id] = per_user.get(st.user_id, 0) + p

    participants = (
        await session.execute(
            select(OperationParticipant).where(
                OperationParticipant.operation_id == operation_id
            )
        )
    ).scalars().all()

    for part in participants:
        part.attack_power = per_user.get(part.user_id, 0)

    op = await session.get(Operation, operation_id)
    if op:
        op.total_attack_power = total_atk

    return total_atk


async def commit_equipment_to_operation(
    session: AsyncSession,
    user_id: int,
    operation_id: int,
    stack_id: int,
    commit_all: bool = False,
) -> dict:
    op = (
        await session.execute(
            select(Operation).where(Operation.id == operation_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not op or op.status not in (
        OperationStatus.STAGING.value,
        OperationStatus.RECRUITING.value,
    ):
        raise CombatError("این عملیات دیگر فعال نیست.")

    user = await session.get(User, user_id)
    if not user:
        raise CombatError("کاربر یافت نشد.")

    if op.op_type == OperationType.SOLO.value and op.creator_user_id != user.id:
        raise CombatError("این یک عملیات انفرادی است و فقط ایجادکننده می‌تواند نیرو تخصیص دهد.")

    if op.op_type == OperationType.GROUP.value and user.tribe_id != op.attacker_tribe_id:
        allies = await get_allied_tribe_ids(session, op.attacker_tribe_id)
        if user.tribe_id not in allies:
            raise CombatError(
                "فقط اعضای قبیله مهاجم و قبایل متحد می‌توانند در این عملیات شرکت کنند."
            )

    stack = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.id == stack_id,
                UserEquipment.user_id == user_id,
                UserEquipment.is_shared.is_(False),
                UserEquipment.status == EquipmentStatus.FREE.value,
                UserEquipment.operation_id.is_(None),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not stack or stack.quantity < 1:
        raise CombatError("این تجهیز آزاد در انبار شما موجود نیست.")
    if stack.catalog.base_attack <= 0:
        raise CombatError(
            "این تجهیز قدرت تهاجمی ندارد (فقط موشک‌ها و جنگنده‌ها برای حمله قابل انتخاب هستند)."
        )

    part = (
        await session.execute(
            select(OperationParticipant).where(
                OperationParticipant.operation_id == op.id,
                OperationParticipant.user_id == user.id,
            )
        )
    ).scalar_one_or_none()

    if part:
        part.status = ParticipantStatus.JOINED.value
    else:
        session.add(
            OperationParticipant(
                operation_id=op.id,
                user_id=user.id,
                tribe_id=user.tribe_id,
                status=ParticipantStatus.JOINED.value,
                attack_power=0,
            )
        )

    qty = stack.quantity if commit_all else 1
    cat_id = stack.catalog_id
    cat_name = stack.catalog.name
    level = stack.level

    stack.quantity -= qty
    if stack.quantity == 0:
        await session.delete(stack)

    await _merge_or_create_stack(
        session=session,
        user_id=user.id,
        tribe_id=user.tribe_id,
        is_shared=False,
        catalog_id=cat_id,
        level=level,
        quantity=qty,
        status=EquipmentStatus.IN_ATTACK.value,
        operation_id=op.id,
    )
    await session.flush()
    total_atk = await _recompute_operation_power(session, op.id)
    await session.commit()

    return {
        "name": cat_name,
        "level": level,
        "qty": qty,
        "op_attack_power": total_atk,
    }


async def release_user_equipment_from_operation(
    session: AsyncSession, user_id: int, operation_id: int, mark_rejected: bool = False
) -> None:
    op = (
        await session.execute(
            select(Operation).where(Operation.id == operation_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not op or op.status not in (
        OperationStatus.STAGING.value,
        OperationStatus.RECRUITING.value,
    ):
        raise CombatError("این عملیات قبلاً اجرا یا لغو شده است.")

    locked_stacks = (
        await session.execute(
            select(UserEquipment)
            .where(
                UserEquipment.operation_id == op.id,
                UserEquipment.user_id == user_id,
                UserEquipment.status == EquipmentStatus.IN_ATTACK.value,
            )
            .with_for_update()
        )
    ).scalars().all()

    for st in locked_stacks:
        qty = st.quantity
        cat_id = st.catalog_id
        lvl = st.level
        tribe_id = st.tribe_id
        await session.delete(st)
        await _merge_or_create_stack(
            session=session,
            user_id=user_id,
            tribe_id=tribe_id,
            is_shared=False,
            catalog_id=cat_id,
            level=lvl,
            quantity=qty,
            status=EquipmentStatus.FREE.value,
            operation_id=None,
        )

    part = (
        await session.execute(
            select(OperationParticipant).where(
                OperationParticipant.operation_id == op.id,
                OperationParticipant.user_id == user_id,
            )
        )
    ).scalar_one_or_none()

    if mark_rejected:
        if part:
            part.status = ParticipantStatus.REJECTED.value
            part.attack_power = 0
        else:
            user = await session.get(User, user_id)
            if user:
                session.add(
                    OperationParticipant(
                        operation_id=op.id,
                        user_id=user.id,
                        tribe_id=user.tribe_id,
                        status=ParticipantStatus.REJECTED.value,
                        attack_power=0,
                    )
                )
    elif part and op.creator_user_id != user_id:
        await session.delete(part)

    await session.flush()
    await _recompute_operation_power(session, op.id)
    await session.commit()


async def _clear_territory_contested_if_idle(
    session: AsyncSession, territory_id: int | None, exclude_op_id: int
) -> None:
    if not territory_id:
        return
    other_cnt = int(
        (
            await session.execute(
                select(func.count(Operation.id)).where(
                    Operation.target_territory_id == territory_id,
                    Operation.id != exclude_op_id,
                    Operation.status.in_(
                        [OperationStatus.STAGING.value, OperationStatus.RECRUITING.value]
                    ),
                )
            )
        ).scalar_one()
    )
    if other_cnt == 0:
        terr = await session.get(Territory, territory_id)
        if terr:
            terr.is_contested = False


async def cancel_operation(
    session: AsyncSession, user_id: int, operation_id: int
) -> None:
    op = (
        await session.execute(
            select(Operation).where(Operation.id == operation_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not op or op.status not in (
        OperationStatus.STAGING.value,
        OperationStatus.RECRUITING.value,
    ):
        raise CombatError("این عملیات قابل لغو نیست.")

    if op.creator_user_id != user_id:
        raise CombatError("فقط ایجادکننده عملیات می‌تواند کل عملیات را لغو کند.")

    locked_stacks = (
        await session.execute(
            select(UserEquipment)
            .where(
                UserEquipment.operation_id == op.id,
                UserEquipment.status == EquipmentStatus.IN_ATTACK.value,
            )
            .with_for_update()
        )
    ).scalars().all()

    for st in locked_stacks:
        uid = st.user_id
        tribe_id = st.tribe_id
        is_shared = st.is_shared
        cat_id = st.catalog_id
        lvl = st.level
        qty = st.quantity
        await session.delete(st)
        await _merge_or_create_stack(
            session=session,
            user_id=uid,
            tribe_id=tribe_id,
            is_shared=is_shared,
            catalog_id=cat_id,
            level=lvl,
            quantity=qty,
            status=EquipmentStatus.FREE.value,
            operation_id=None,
        )

    op.status = OperationStatus.CANCELLED.value
    op.resolved_at = utcnow()
    await _clear_territory_contested_if_idle(session, op.target_territory_id, op.id)
    await session.commit()


# ════════════════════ موتور محاسبه هوشمند نبرد، تلفات پویا و تصرف قلمرو ════════════════════


def _calc_losses(quantity: int, rate: float) -> int:
    if quantity <= 0 or rate <= 0:
        return 0
    if rate >= 1.0:
        return quantity
    exact = quantity * rate
    base = int(math.floor(exact))
    frac = exact - base
    if random.random() < frac:
        base += 1
    return min(quantity, base)


def _fighter_loss_rate(atk_eff: float, def_eff: float, attacker_won: bool) -> float:
    """درصد تلفات پویای جنگنده بر اساس نسبت قدرت دفاع حریف به حمله."""
    if def_eff <= 0:
        return 0.0
    ratio = def_eff / max(1.0, atk_eff)
    if attacker_won:
        if ratio < 0.25:
            return 0.0
        return min(0.18, ratio * 0.16)
    return min(0.40, max(0.15, 0.20 + (ratio - 1.0) * 0.15))


def _defense_loss_rate(atk_eff: float, def_eff: float, attacker_won: bool) -> float:
    """درصد تلفات پویای پدافندها و جنگنده‌های مدافع بر اساس شدت حمله."""
    if atk_eff <= 0 or def_eff <= 0:
        return 0.0
    ratio = atk_eff / max(1.0, def_eff)
    if attacker_won:
        return min(0.30, max(0.10, 0.15 + (ratio - 1.0) * 0.08))
    if ratio < 0.25:
        return 0.0
    return min(0.12, ratio * 0.10)


async def resolve_operation(
    session: AsyncSession, operation_id: int, requester_user_id: int | None = None
) -> dict:
    """اجرای اتمی نبرد V2: بونوس قلمرو/فناوری/درجه، تلفات پویا، تصرف قلمرو، تقسیم پاداش دفاع و اعلان به مدافعان."""
    op = (
        await session.execute(
            select(Operation)
            .options(
                selectinload(Operation.participants).selectinload(OperationParticipant.user),
                selectinload(Operation.target_territory),
            )
            .where(Operation.id == operation_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not op or op.status not in (
        OperationStatus.STAGING.value,
        OperationStatus.RECRUITING.value,
    ):
        raise CombatError("این عملیات قبلاً اجرا یا لغو شده است.")

    if requester_user_id is not None and op.creator_user_id != requester_user_id:
        raise CombatError("فقط فرمانده عملیات (ایجادکننده) می‌تواند زمان اجرای دستی را بزند.")

    t_ids = sorted([op.attacker_tribe_id, op.defender_tribe_id])
    tribes_rows = (
        await session.execute(
            select(Tribe).where(Tribe.id.in_(t_ids)).order_by(Tribe.id).with_for_update()
        )
    ).scalars().all()
    tribes_map = {t.id: t for t in tribes_rows}
    attacker_tribe = tribes_map[op.attacker_tribe_id]
    defender_tribe = tribes_map[op.defender_tribe_id]

    target_terr: Territory | None = None
    if op.target_territory_id:
        target_terr = (
            await session.execute(
                select(Territory)
                .where(Territory.id == op.target_territory_id)
                .with_for_update()
            )
        ).scalar_one_or_none()

    try:
        await _validate_attack_target(session, attacker_tribe, defender_tribe, target_terr)
    except CombatError:
        if requester_user_id is None:
            await cancel_operation(session, op.creator_user_id, op.id)
            return {"cancelled": True, "operation_id": op.id}
        raise

    total_atk = await _recompute_operation_power(session, op.id)
    if total_atk <= 0:
        if requester_user_id is None:
            await cancel_operation(session, op.creator_user_id, op.id)
            return {"cancelled": True, "operation_id": op.id}
        raise CombatError("هنوز هیچ موشک یا جنگنده‌ای به این عملیات تخصیص داده نشده است!")

    _, total_def = await recalculate_tribe_power(session, defender_tribe.id)

    snapshot_data = {
        "attacker_tribe": {
            "id": attacker_tribe.id,
            "treasury": attacker_tribe.treasury,
            "base_hp": attacker_tribe.base_hp,
            "wins": attacker_tribe.wins,
            "losses": attacker_tribe.losses,
            "total_score": attacker_tribe.total_score,
            "status": attacker_tribe.status,
        },
        "defender_tribe": {
            "id": defender_tribe.id,
            "treasury": defender_tribe.treasury,
            "base_hp": defender_tribe.base_hp,
            "wins": defender_tribe.wins,
            "losses": defender_tribe.losses,
            "total_score": defender_tribe.total_score,
            "status": defender_tribe.status,
        },
    }
    session.add(
        OperationSnapshot(
            operation_id=op.id,
            payload_json=json.dumps(snapshot_data, ensure_ascii=False),
        )
    )

    active_participants = [
        p
        for p in op.participants
        if p.status == ParticipantStatus.JOINED.value and p.attack_power > 0
    ]
    sum_part_power = sum(p.attack_power for p in active_participants) or 1

    # بونوس‌های واقعی حمله و دفاع (مناطق + فناوری قبیله + میانگین وزنی درجه نظامی مهاجمان)
    atk_terr_b = await get_tribe_territory_bonuses(session, attacker_tribe.id)
    atk_tech_b = await get_tribe_tech_bonuses(session, attacker_tribe.id)
    def_terr_b = await get_tribe_territory_bonuses(session, defender_tribe.id)
    def_tech_b = await get_tribe_tech_bonuses(session, defender_tribe.id)

    weighted_rank_atk = sum(
        (get_military_rank(p.user.xp)["attack_bonus_pct"] if p.user else 0)
        * (p.attack_power / sum_part_power)
        for p in active_participants
    )
    atk_bonus_pct = atk_terr_b["attack"] + atk_tech_b["attack"] + weighted_rank_atk
    def_bonus_pct = def_terr_b["defense"] + def_tech_b["defense"]

    atk_roll = random.uniform(0.92, 1.08)
    def_roll = random.uniform(0.92, 1.08)
    atk_eff = total_atk * (1.0 + atk_bonus_pct / 100.0) * atk_roll
    def_eff = total_def * (1.0 + def_bonus_pct / 100.0) * def_roll

    attacker_won = atk_eff > def_eff
    now = utcnow()
    is_territory_battle = target_terr is not None

    if attacker_won and not is_territory_battle:
        net_power = atk_eff - def_eff
        hp_damage = int(min(defender_tribe.base_hp, max(15, round(net_power))))
        defender_tribe.base_hp = max(0, defender_tribe.base_hp - hp_damage)
    else:
        hp_damage = 0

    # تلفات تجهیزات مهاجم (موشک ۱۰۰٪ مصرف، جنگنده با نرخ پویا)
    atk_stacks = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.operation_id == op.id,
                UserEquipment.status == EquipmentStatus.IN_ATTACK.value,
            )
            .with_for_update()
        )
    ).scalars().all()

    affected_user_ids: set[int] = set()
    atk_lost_units = 0
    f_rate = _fighter_loss_rate(atk_eff, def_eff, attacker_won)

    for st in atk_stacks:
        if st.user_id:
            affected_user_ids.add(st.user_id)
        if st.catalog.category == EquipmentCategory.MISSILE.value:
            loss_rate = 1.0
        else:
            loss_rate = f_rate

        lost = _calc_losses(st.quantity, loss_rate)
        survivors = st.quantity - lost
        atk_lost_units += lost

        uid, tid, is_sh, cid, lvl = (
            st.user_id,
            st.tribe_id,
            st.is_shared,
            st.catalog_id,
            st.level,
        )
        await session.delete(st)
        if survivors > 0:
            await _merge_or_create_stack(
                session=session,
                user_id=uid,
                tribe_id=tid,
                is_shared=is_sh,
                catalog_id=cid,
                level=lvl,
                quantity=survivors,
                status=EquipmentStatus.FREE.value,
                operation_id=None,
            )

    # تلفات تجهیزات مدافع (شخصی + مشترک) + محاسبه سهم قدرت هر مدافع برای تقسیم پاداش دفاع
    step_pct = await get_setting_float(session, "upgrade_power_step_percent", 20.0)
    def_stacks = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.tribe_id == defender_tribe.id,
                UserEquipment.status == EquipmentStatus.DEFENSE.value,
                UserEquipment.quantity > 0,
            )
            .with_for_update()
        )
    ).scalars().all()

    defender_power_by_user: dict[int, int] = {}
    def_lost_units = 0
    d_rate = _defense_loss_rate(atk_eff, def_eff, attacker_won)

    for st in def_stacks:
        if st.user_id and not st.is_shared and st.catalog.base_defense > 0:
            p_def = calc_unit_power(st.catalog.base_defense, st.level, step_pct) * st.quantity
            defender_power_by_user[st.user_id] = (
                defender_power_by_user.get(st.user_id, 0) + p_def
            )
        lost = _calc_losses(st.quantity, d_rate)
        if lost > 0:
            def_lost_units += lost
            if st.user_id:
                affected_user_ids.add(st.user_id)
            st.quantity -= lost
            if st.quantity <= 0:
                await session.delete(st)

    caused_elimination = False
    captured_single_territory = False
    total_loot = 0
    treasury_captured = 0
    shared_eq_captured = 0
    territories_captured = 0
    defender_rewards_summary: list[str] = []

    if attacker_won:
        attacker_tribe.wins += 1
        defender_tribe.losses += 1
        op.winner_tribe_id = attacker_tribe.id

        if is_territory_battle and target_terr is not None:
            captured_single_territory = True
            protect_h = await get_setting_int(
                session, "territory_capture_protect_hours", 24
            )
            target_terr.owner_tribe_id = attacker_tribe.id
            target_terr.is_contested = False
            target_terr.protected_until = now + timedelta(hours=protect_h)
            territories_captured = 1

            treasury_captured = int(defender_tribe.treasury * 0.05)
            defender_tribe.treasury -= treasury_captured
            war_bonus = 400
            distributable = treasury_captured + war_bonus
            total_loot = distributable
            attacker_tribe.total_score += target_terr.score_value + 30
        elif defender_tribe.base_hp <= 0:
            caused_elimination = True
            defender_tribe.status = TribeStatus.ELIMINATED.value
            defender_tribe.eliminated_at = now
            defender_tribe.conquered_by_tribe_id = attacker_tribe.id
            defender_tribe.shield_until = None

            treasury_captured = defender_tribe.treasury
            defender_tribe.treasury = 0

            shared_rows = (
                await session.execute(
                    select(UserEquipment)
                    .where(
                        UserEquipment.tribe_id == defender_tribe.id,
                        UserEquipment.is_shared.is_(True),
                        UserEquipment.quantity > 0,
                    )
                    .with_for_update()
                )
            ).scalars().all()
            for sh in shared_rows:
                shared_eq_captured += sh.quantity
                sh.tribe_id = attacker_tribe.id

            terr_result = await session.execute(
                update(Territory)
                .where(Territory.owner_tribe_id == defender_tribe.id)
                .values(owner_tribe_id=attacker_tribe.id, is_contested=False)
            )
            territories_captured = int(terr_result.rowcount or 0)

            await session.execute(
                delete(TribeRevivalVote).where(
                    TribeRevivalVote.tribe_id == defender_tribe.id
                )
            )

            share_pct = await get_setting_float(
                session, "elimination_treasury_share_percent", 30.0
            )
            to_winner_treasury = int(treasury_captured * share_pct / 100.0)
            attacker_tribe.treasury += to_winner_treasury

            war_bonus = 1500 + hp_damage * 3
            distributable = (treasury_captured - to_winner_treasury) + war_bonus
            total_loot = treasury_captured + war_bonus
            attacker_tribe.total_score += 300
        else:
            loot_pct = await get_setting_float(session, "normal_loot_percent", 15.0)
            treasury_captured = int(defender_tribe.treasury * loot_pct / 100.0)
            defender_tribe.treasury -= treasury_captured

            war_bonus = 250 + hp_damage * 2
            distributable = treasury_captured + war_bonus
            total_loot = distributable
            attacker_tribe.total_score += 60

            shield_mins = await get_setting_int(session, "post_defeat_shield_minutes", 60)
            defender_tribe.shield_until = now + timedelta(minutes=shield_mins)

        part_user_ids = sorted({p.user_id for p in active_participants})
        locked_users = {
            u.id: u
            for u in (
                await session.execute(
                    select(User)
                    .where(User.id.in_(part_user_ids))
                    .order_by(User.id)
                    .with_for_update()
                )
            ).scalars().all()
        }

        win_xp = 120 if caused_elimination else (80 if captured_single_territory else 55)
        for p in active_participants:
            share = int(round(distributable * (p.attack_power / sum_part_power)))
            u = locked_users.get(p.user_id)
            if not u:
                continue
            u.operations_count += 1
            u.wins += 1
            await grant_user_xp(session, u, win_xp)
            p.loot_earned = share
            if share > 0:
                u.salam_coin += share
                session.add(
                    Transaction(
                        idempotency_key=f"war_loot:{op.id}:{u.id}",
                        user_id=u.id,
                        tribe_id=u.tribe_id,
                        tx_type=TxType.WAR_LOOT.value,
                        amount=share,
                        fee=0,
                        balance_after=u.salam_coin,
                        description=f"غنیمت عملیات #{op.id} علیه {defender_tribe.name}",
                    )
                )

        # مدافعان شخصی در شکست هم اندکی XP تجربه دفاع می‌گیرند
        if defender_power_by_user:
            def_users = (
                await session.execute(
                    select(User)
                    .where(User.id.in_(sorted(defender_power_by_user.keys())))
                    .order_by(User.id)
                    .with_for_update()
                )
            ).scalars().all()
            for du in def_users:
                await grant_user_xp(session, du, 15)
    else:
        defender_tribe.wins += 1
        attacker_tribe.losses += 1
        op.winner_tribe_id = defender_tribe.id

        if target_terr is not None:
            await _clear_territory_contested_if_idle(session, target_terr.id, op.id)

        defense_reward = min(4000, max(250, int(total_atk * 0.25)))
        defender_tribe.total_score += 45
        total_loot = defense_reward

        # تقسیم عادلانه پاداش دفاع: ۴۰٪ خزانه قبیله + ۶۰٪ بین مدافعانی که پدافند گذاشتند
        if defender_power_by_user:
            to_treasury = int(defense_reward * 0.40)
            to_players = defense_reward - to_treasury
            defender_tribe.treasury += to_treasury
            total_personal_def = sum(defender_power_by_user.values()) or 1

            def_users = (
                await session.execute(
                    select(User)
                    .where(User.id.in_(sorted(defender_power_by_user.keys())))
                    .order_by(User.id)
                    .with_for_update()
                )
            ).scalars().all()
            for du in def_users:
                share = int(
                    round(to_players * (defender_power_by_user[du.id] / total_personal_def))
                )
                await grant_user_xp(session, du, 45)
                if share > 0:
                    du.salam_coin += share
                    session.add(
                        Transaction(
                            idempotency_key=f"def_reward:{op.id}:{du.id}",
                            user_id=du.id,
                            tribe_id=du.tribe_id,
                            tx_type=TxType.WAR_DEFENSE_REWARD.value,
                            amount=share,
                            fee=0,
                            balance_after=du.salam_coin,
                            description=f"سهم پاداش دفاع موفق #{op.id} مقابل {attacker_tribe.name}",
                        )
                    )
                    defender_rewards_summary.append(
                        f"   • {html.escape(du.full_name)}: +{share:,} SC"
                    )
        else:
            defender_tribe.treasury += defense_reward

        part_user_ids = sorted({p.user_id for p in active_participants})
        if part_user_ids:
            locked_users = (
                await session.execute(
                    select(User)
                    .where(User.id.in_(part_user_ids))
                    .order_by(User.id)
                    .with_for_update()
                )
            ).scalars().all()
            for u in locked_users:
                u.operations_count += 1
                u.losses += 1
                await grant_user_xp(session, u, 15)

    op_label = "حمله گروهی" if op.op_type == OperationType.GROUP.value else "حمله انفرادی"
    if is_territory_battle and target_terr is not None:
        op_label += f" | تصرف {target_terr.code}"

    participants_lines = []
    for p in active_participants:
        uname = html.escape(p.user.full_name) if p.user else str(p.user_id)
        loot_str = f" | غنیمت: +{p.loot_earned:,} SC" if p.loot_earned > 0 else ""
        participants_lines.append(
            f"   • {uname} — ⚔️ {p.attack_power:,}{loot_str}"
        )

    if caused_elimination:
        outcome_header = (
            f"💥🚨 <b>سقوط کامل قبیله {defender_tribe.name}!</b>\n"
            f"قبیله <b>{attacker_tribe.name}</b> پایگاه دشمن را فتح کرد!"
        )
    elif captured_single_territory and target_terr is not None:
        outcome_header = (
            f"🚩 <b>فتح قلمرو استراتژیک {target_terr.name} ({target_terr.code})!</b>\n"
            f"قبیله <b>{attacker_tribe.name}</b> این منطقه ({target_terr.bonus_label}) را از {defender_tribe.name} گرفت!"
        )
    elif attacker_won:
        outcome_header = f"🏆 <b>پیروزی مهاجم ({attacker_tribe.name})!</b>"
    else:
        outcome_header = f"🛡️ <b>دفاع موفق ({defender_tribe.name})!</b> حمله دشمن دفع شد."

    atk_b_str = f" (+{atk_bonus_pct:.0f}% بونوس)" if atk_bonus_pct > 0 else ""
    def_b_str = f" (+{def_bonus_pct:.0f}% بونوس)" if def_bonus_pct > 0 else ""

    report_text = (
        f"⚔️ <b>گزارش رسمی نبرد #{op.id}</b> ({op_label})\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{outcome_header}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔴 مهاجم: <b>{attacker_tribe.name}</b> (قدرت: <b>{total_atk:,}</b>{atk_b_str})\n"
        f"🔵 مدافع: <b>{defender_tribe.name}</b> (دفاع: <b>{total_def:,}</b>{def_b_str})\n"
    )
    if not is_territory_battle:
        report_text += (
            f"💥 خسارت به پایداری پایگاه: <b>-{hp_damage:,} HP</b> "
            f"(مانده: <b>{defender_tribe.base_hp:,}/{defender_tribe.max_hp:,}</b>)\n"
        )
    report_text += (
        f"💰 غنیمت / پاداش نبرد: <b>{total_loot:,} SC</b>\n"
        f"📉 تلفات تجهیزات: مهاجم <b>{atk_lost_units}</b> واحد | مدافع <b>{def_lost_units}</b> واحد\n"
    )
    if caused_elimination:
        report_text += (
            f"🏴 خزانه مصادره‌شده: <b>{treasury_captured:,} SC</b> | "
            f"تجهیزات مشترک: <b>{shared_eq_captured}</b> | "
            f"قلمروهای فتح‌شده: <b>{territories_captured}</b>\n"
        )
    if participants_lines:
        report_text += "━━━━━━━━━━━━━━━━━━━━\n👥 <b>مشارکت‌کنندگان حمله:</b>\n" + "\n".join(
            participants_lines
        )
    if defender_rewards_summary:
        report_text += (
            "\n━━━━━━━━━━━━━━━━━━━━\n🛡️ <b>پاداش مدافعان قبیله:</b>\n"
            + "\n".join(defender_rewards_summary[:8])
        )

    op.status = OperationStatus.RESOLVED.value
    op.total_attack_power = total_atk
    op.total_defense_power = total_def
    op.hp_damage = hp_damage
    op.loot_amount = total_loot
    op.caused_elimination = caused_elimination
    op.report_text = report_text
    op.resolved_at = now

    await session.flush()

    for uid in affected_user_ids:
        await recalculate_user_power(session, uid)
    await recalculate_tribe_power(session, attacker_tribe.id)
    await recalculate_tribe_power(session, defender_tribe.id)

    if caused_elimination:
        news_title = f"💥 سقوط {defender_tribe.name} توسط {attacker_tribe.name}"
    elif captured_single_territory and target_terr is not None:
        news_title = f"🚩 تصرف {target_terr.name} توسط {attacker_tribe.name}"
    else:
        news_title = f"⚔️ نبرد #{op.id}: {attacker_tribe.name} vs {defender_tribe.name}"

    await record_news_event(
        session=session,
        category="war",
        title=news_title,
        body=outcome_header,
        published=bool(settings.NEWS_CHANNEL_ID),
    )

    # جمع‌آوری تلگرام‌آیدی تمام کسانی که باید گزارش نبرد بگیرند (مهاجمان + فرمانده/معاون مدافع + مدافعان فعال)
    notify_ids: set[int] = {
        p.user.telegram_id for p in active_participants if p.user is not None
    }
    def_leaders = (
        await session.execute(
            select(User.telegram_id).where(
                User.tribe_id == defender_tribe.id,
                User.role.in_([UserRole.COMMANDER.value, UserRole.DEPUTY.value]),
                User.is_banned.is_(False),
            )
        )
    ).scalars().all()
    notify_ids.update(int(x) for x in def_leaders)

    if defender_power_by_user:
        def_part_tgs = (
            await session.execute(
                select(User.telegram_id).where(
                    User.id.in_(list(defender_power_by_user.keys())),
                    User.is_banned.is_(False),
                )
            )
        ).scalars().all()
        notify_ids.update(int(x) for x in def_part_tgs)

    await session.commit()

    return {
        "cancelled": False,
        "operation_id": op.id,
        "attacker_won": attacker_won,
        "caused_elimination": caused_elimination,
        "report_text": report_text,
        "notify_tg_ids": list(notify_ids),
    }


async def process_due_group_operations(session: AsyncSession) -> list[dict]:
    """اجرای خودکار لابی‌های حمله گروهی که زمانشان به پایان رسیده است."""
    now = utcnow()
    due_ids = list(
        (
            await session.execute(
                select(Operation.id).where(
                    Operation.status == OperationStatus.RECRUITING.value,
                    Operation.launch_at <= now,
                )
            )
        ).scalars().all()
    )

    results = []
    for op_id in due_ids:
        try:
            res = await resolve_operation(session, op_id, requester_user_id=None)
            results.append(res)
        except Exception:
            await session.rollback()
    return results


# ════════════════════ مکانیزم بازگشت قبیله سقوط‌کرده (Revival) ════════════════════


async def get_revival_status(session: AsyncSession, tribe_id: int) -> dict:
    tribe = await session.get(Tribe, tribe_id)
    if not tribe:
        raise CombatError("قبیله یافت نشد.")

    cooldown_hours = await get_setting_int(session, "revival_cooldown_hours", 24)
    min_votes = await get_setting_int(session, "revival_min_votes", 5)
    cost_per_vote = await get_setting_int(session, "revival_cost_per_vote", 1000)

    votes_count = int(
        (
            await session.execute(
                select(func.count(TribeRevivalVote.id)).where(
                    TribeRevivalVote.tribe_id == tribe.id
                )
            )
        ).scalar_one()
    )

    can_revive_time = True
    remaining_hours = 0
    if tribe.eliminated_at is not None and cooldown_hours > 0:
        ready_at = ensure_utc(tribe.eliminated_at) + timedelta(hours=cooldown_hours)
        now = utcnow()
        if ready_at > now:
            can_revive_time = False
            remaining_hours = math.ceil((ready_at - now).total_seconds() / 3600)

    return {
        "tribe": tribe,
        "votes_count": votes_count,
        "min_votes": min_votes,
        "cost_per_vote": cost_per_vote,
        "can_revive_time": can_revive_time,
        "remaining_hours": remaining_hours,
    }


async def sign_tribe_revival(session: AsyncSession, user_id: int) -> dict:
    user = (
        await session.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise CombatError("کاربر یافت نشد.")

    tribe = (
        await session.execute(
            select(Tribe).where(Tribe.id == user.tribe_id).with_for_update()
        )
    ).scalar_one()

    if tribe.status != TribeStatus.ELIMINATED.value:
        raise CombatError("قبیله شما فعال است و نیازی به احیا ندارد.")

    info = await get_revival_status(session, tribe.id)
    if not info["can_revive_time"]:
        raise CombatError(
            f"دوره انتظار بازسازی هنوز تمام نشده است ({info['remaining_hours']} ساعت باقی‌مانده)."
        )

    existing_vote = (
        await session.execute(
            select(TribeRevivalVote).where(
                TribeRevivalVote.tribe_id == tribe.id,
                TribeRevivalVote.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if existing_vote:
        raise CombatError("شما قبلاً امضای خود را برای احیای قبیله ثبت کرده‌اید.")

    cost = info["cost_per_vote"]
    if user.salam_coin < cost:
        raise CombatError(f"موجودی کافی نیست! مشارکت هر عضو برای احیا: {cost:,} SC")

    user.salam_coin -= cost
    session.add(
        TribeRevivalVote(
            tribe_id=tribe.id,
            user_id=user.id,
            contributed_coins=cost,
        )
    )
    session.add(
        Transaction(
            idempotency_key=new_idempotency_key(f"revive:{tribe.id}:{user.id}"),
            user_id=user.id,
            tribe_id=tribe.id,
            tx_type=TxType.TRIBE_REVIVAL.value,
            amount=-cost,
            fee=0,
            balance_after=user.salam_coin,
            description=f"مشارکت در بازسازی و احیای قبیله {tribe.name}",
        )
    )

    new_votes = info["votes_count"] + 1
    revived = False
    if new_votes >= info["min_votes"]:
        tribe.status = TribeStatus.ACTIVE.value
        tribe.base_hp = tribe.max_hp // 2
        tribe.eliminated_at = None
        tribe.conquered_by_tribe_id = None
        tribe.shield_until = utcnow() + timedelta(hours=6)

        await session.execute(
            update(Territory)
            .where(Territory.home_tribe_id == tribe.id)
            .values(owner_tribe_id=tribe.id, is_contested=False)
        )
        await session.execute(
            delete(TribeRevivalVote).where(TribeRevivalVote.tribe_id == tribe.id)
        )
        revived = True

    await session.commit()
    return {
        "tribe_name": tribe.name,
        "votes": new_votes,
        "min_votes": info["min_votes"],
        "cost": cost,
        "revived": revived,
        "balance": user.salam_coin,
    }