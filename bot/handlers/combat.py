import asyncio
import html
import math

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.config import settings
from bot.keyboards.combat import (
    get_attack_hub_keyboard,
    get_defense_hub_keyboard,
    get_defense_stacks_keyboard,
    get_group_invite_keyboard,
    get_op_equipment_picker_keyboard,
    get_operation_lobby_keyboard,
    get_operations_list_keyboard,
    get_revival_keyboard,
)
from bot.services.combat_service import (
    CombatError,
    assign_to_defense,
    cancel_operation,
    commit_equipment_to_operation,
    create_operation,
    get_revival_status,
    recall_from_defense,
    release_user_equipment_from_operation,
    resolve_operation,
    sign_tribe_revival,
)
from bot.services.economy_service import ensure_utc, get_setting_float, utcnow
from bot.services.market_service import calc_unit_power
from db.models import (
    EquipmentCatalog,
    EquipmentStatus,
    Operation,
    OperationParticipant,
    OperationStatus,
    OperationType,
    ParticipantStatus,
    SpyReport,
    Territory,
    Tribe,
    TribeStatus,
    User,
    UserEquipment,
)

router = Router(name="combat_router")


def _defense_fog_label(def_power: int) -> str:
    if def_power <= 0:
        return "⚪ بدون پدافند مستقر"
    if def_power < 500:
        return "🟢 ضعیف (کمتر از ۵۰۰)"
    if def_power < 2500:
        return "🟡 متوسط (۵۰۰ تا ۲,۵۰۰)"
    if def_power < 8000:
        return "🟠 مستحکم (۲,۵۰۰ تا ۸,۰۰۰)"
    return "🔴 بسیار سنگین (بیش از ۸,۰۰۰)"


async def _get_active_spy_report(
    session: AsyncSession, attacker_tribe_id: int, target_tribe_id: int
) -> SpyReport | None:
    now = utcnow()
    return (
        await session.execute(
            select(SpyReport)
            .where(
                SpyReport.attacker_tribe_id == attacker_tribe_id,
                SpyReport.target_tribe_id == target_tribe_id,
                SpyReport.expires_at > now,
            )
            .order_by(desc(SpyReport.created_at))
            .limit(1)
        )
    ).scalar_one_or_none()


async def publish_battle_notifications(bot: Bot, result: dict) -> None:
    if result.get("cancelled"):
        return

    report = result["report_text"]
    if settings.NEWS_CHANNEL_ID:
        try:
            await bot.send_message(settings.NEWS_CHANNEL_ID, report)
        except Exception:
            pass

    for tg_id in set(result.get("notify_tg_ids", [])):
        try:
            await bot.send_message(tg_id, report)
            await asyncio.sleep(0.04)
        except Exception:
            pass


# ════════════════════ منوی دفاع قبیله ════════════════════


async def _render_defense_hub(
    callback: CallbackQuery, session: AsyncSession, db_user: User
) -> None:
    tribe = await session.get(Tribe, db_user.tribe_id)
    step_pct = await get_setting_float(session, "upgrade_power_step_percent", 20.0)

    my_def_stacks = (
        await session.execute(
            select(UserEquipment)
            .options(selectinload(UserEquipment.catalog))
            .where(
                UserEquipment.user_id == db_user.id,
                UserEquipment.is_shared.is_(False),
                UserEquipment.status == EquipmentStatus.DEFENSE.value,
                UserEquipment.quantity > 0,
            )
        )
    ).scalars().all()

    my_def_power = sum(
        calc_unit_power(s.catalog.base_defense, s.level, step_pct) * s.quantity
        for s in my_def_stacks
    )
    my_def_units = sum(s.quantity for s in my_def_stacks)

    shared_units = int(
        (
            await session.execute(
                select(func.coalesce(func.sum(UserEquipment.quantity), 0)).where(
                    UserEquipment.tribe_id == tribe.id,
                    UserEquipment.is_shared.is_(True),
                    UserEquipment.quantity > 0,
                )
            )
        ).scalar_one()
    )

    is_elim = tribe.status != TribeStatus.ACTIVE.value
    shield_str = "غیرفعال"
    if tribe.shield_until and ensure_utc(tribe.shield_until) > utcnow():
        mins = max(1, int((ensure_utc(tribe.shield_until) - utcnow()).total_seconds() // 60))
        shield_str = f"🟢 فعال ({mins} دقیقه مانده)"

    text = (
        f"🛡️ <b>سامانه دفاعی قبیله {tribe.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"❤️ پایداری پایگاه: <b>{tribe.base_hp:,} / {tribe.max_hp:,}</b>\n"
        f"🛡️ قدرت دفاعی کل قبیله: <b>{tribe.defense_power:,}</b>\n"
        f"🏛️ تجهیزات دفاع مشترک خزانه: <b>{shared_units:,} واحد</b>\n"
        f"🔰 سپر حفاظتی: <b>{shield_str}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 مشارکت دفاعی فعلی شما: <b>{my_def_power:,}</b> ({my_def_units} واحد مستقر)\n\n"
        f"<i>💡 در دفاع موفق، ۶۰٪ پاداش نقدی + ۴۵ XP بین بازیکنانی که پدافند مستقر کرده‌اند تقسیم می‌شود!</i>"
    )
    try:
        await callback.message.edit_text(
            text, reply_markup=get_defense_hub_keyboard(is_eliminated=is_elim)
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "menu:defense")
async def cb_defense_hub(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return
    await _render_defense_hub(callback, session, db_user)
    await callback.answer()


@router.callback_query(F.data == "def:assign_list")
async def cb_defense_assign_list(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    stacks = list(
        (
            await session.execute(
                select(UserEquipment)
                .join(EquipmentCatalog)
                .options(selectinload(UserEquipment.catalog))
                .where(
                    UserEquipment.user_id == db_user.id,
                    UserEquipment.is_shared.is_(False),
                    UserEquipment.status == EquipmentStatus.FREE.value,
                    UserEquipment.quantity > 0,
                    EquipmentCatalog.base_defense > 0,
                )
                .order_by(EquipmentCatalog.base_defense.desc())
            )
        ).scalars().all()
    )

    if not stacks:
        await callback.answer(
            "شما هیچ پدافند یا جنگنده آزادی در انبار ندارید! از فروشگاه خریداری کنید.",
            show_alert=True,
        )
        return

    text = (
        f"➕ <b>اعزام تجهیزات به دفاع قبیله {db_user.tribe.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"تجهیزات دفاعی مورد نظر را برای استقرار انتخاب کنید:"
    )
    try:
        await callback.message.edit_text(
            text, reply_markup=get_defense_stacks_keyboard(stacks, mode="assign")
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("def:do_assign:"))
async def cb_defense_do_assign(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    parts = callback.data.split(":")
    stack_id = int(parts[2])
    assign_all = parts[3] == "all"

    try:
        res = await assign_to_defense(session, db_user.id, stack_id, assign_all=assign_all)
    except CombatError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await callback.answer(
        f"🛡️ {res['qty']}× {res['name']} در دفاع قبیله مستقر شد! (دفاع کل: {res['tribe_defense']:,})",
        show_alert=True,
    )
    await _render_defense_hub(callback, session, db_user)


@router.callback_query(F.data == "def:recall_list")
async def cb_defense_recall_list(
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
                    UserEquipment.status == EquipmentStatus.DEFENSE.value,
                    UserEquipment.quantity > 0,
                )
            )
        ).scalars().all()
    )

    if not stacks:
        await callback.answer("هیچ تجهیزی از شما در دفاع قبیله مستقر نیست.", show_alert=True)
        return

    text = (
        f"➖ <b>بازگرداندن تجهیزات دفاعی به انبار شخصی</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"تجهیز مورد نظر برای خروج از دفاع را انتخاب کنید:"
    )
    try:
        await callback.message.edit_text(
            text, reply_markup=get_defense_stacks_keyboard(stacks, mode="recall")
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("def:do_recall:"))
async def cb_defense_do_recall(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    parts = callback.data.split(":")
    stack_id = int(parts[2])
    recall_all = parts[3] == "all"

    try:
        res = await recall_from_defense(session, db_user.id, stack_id, recall_all=recall_all)
    except CombatError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await callback.answer(
        f"🔙 {res['qty']}× {res['name']} به انبار بازگردانده شد. (دفاع کل: {res['tribe_defense']:,})",
        show_alert=True,
    )
    await _render_defense_hub(callback, session, db_user)


# ════════════════════ منوی حمله و عملیات‌ها ════════════════════


@router.callback_query(F.data == "menu:attack")
async def cb_attack_hub(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        await callback.answer("ابتدا با /start ثبت‌نام کنید.", show_alert=True)
        return

    tribe = await session.get(Tribe, db_user.tribe_id)
    tribes = list(
        (await session.execute(select(Tribe).order_by(Tribe.id))).scalars().all()
    )

    active_group_count = int(
        (
            await session.execute(
                select(func.count(Operation.id)).where(
                    Operation.attacker_tribe_id == db_user.tribe_id,
                    Operation.op_type == OperationType.GROUP.value,
                    Operation.status == OperationStatus.RECRUITING.value,
                )
            )
        ).scalar_one()
    )

    my_open_op = (
        await session.execute(
            select(Operation.id).where(
                Operation.creator_user_id == db_user.id,
                Operation.status.in_(
                    [OperationStatus.STAGING.value, OperationStatus.RECRUITING.value]
                ),
            )
        )
    ).scalar_one_or_none()

    is_elim = tribe.status != TribeStatus.ACTIVE.value
    text = (
        f"⚔️ <b>مرکز فرماندهی حمله SALAM WAR V2</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏰 قبیله شما: <b>{tribe.name}</b>\n"
        f"⚔️ قدرت حمله شخصی شما: <b>{db_user.personal_attack:,}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🎯 = آماده نبرد | 🛡️ = سپر حفاظتی | 💀 = سقوط‌کرده\n"
        f"<i>🌫️ مه جنگ فعال است: برای دیدن دفاع دقیق و خزانه دشمن از عملیات جاسوسی استفاده کنید.</i>\n\n"
        f"قبیله هدف را برای آغاز عملیات انتخاب کنید:"
    )
    try:
        await callback.message.edit_text(
            text,
            reply_markup=get_attack_hub_keyboard(
                tribes=tribes,
                user_tribe_id=db_user.tribe_id,
                active_group_count=active_group_count,
                my_open_op_id=my_open_op,
                is_eliminated=is_elim,
            ),
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


def _target_v2_keyboard(
    target_tribe_id: int, capturable_terr_count: int
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text="⚔️ حمله انفرادی به پایگاه",
                callback_data=f"atk:create:{target_tribe_id}:{OperationType.SOLO.value}:0",
            )
        ],
        [
            InlineKeyboardButton(
                text="👥 حمله گروهی به پایگاه (دعوت از قبیله)",
                callback_data=f"atk:create:{target_tribe_id}:{OperationType.GROUP.value}:0",
            )
        ],
    ]
    if capturable_terr_count > 0:
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"🚩 حمله برای تصرف قلمرو دشمن ({capturable_terr_count} منطقه)",
                    callback_data=f"atk:pick_terr:{target_tribe_id}",
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text="🕵️ عملیات جاسوسی (کشف دفاع دقیق و خزانه)",
                callback_data=f"v2:spy:{target_tribe_id}",
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text="🔙 بازگشت به فهرست اهداف", callback_data="menu:attack"
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.startswith("atk:target:"))
async def cb_attack_target(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    target_id = int(callback.data.split(":")[2])
    target = await session.get(Tribe, target_id)
    if not target:
        await callback.answer("قبیله هدف یافت نشد.", show_alert=True)
        return

    if target.status != TribeStatus.ACTIVE.value:
        await callback.answer(f"💀 قبیله {target.name} قبلاً سقوط کرده است.", show_alert=True)
        return

    now = utcnow()
    if target.shield_until and ensure_utc(target.shield_until) > now:
        mins = max(1, int((ensure_utc(target.shield_until) - now).total_seconds() // 60))
        await callback.answer(
            f"🛡️ قبیله {target.name} تا {mins} دقیقه دیگر تحت سپر حفاظتی است.",
            show_alert=True,
        )
        return

    members_count = int(
        (
            await session.execute(
                select(func.count(User.id)).where(User.tribe_id == target.id)
            )
        ).scalar_one()
    )
    capturable_terrs = int(
        (
            await session.execute(
                select(func.count(Territory.id)).where(
                    Territory.owner_tribe_id == target.id,
                    Territory.is_capital.is_(False),
                )
            )
        ).scalar_one()
    )

    spy = await _get_active_spy_report(session, db_user.tribe_id, target.id)
    if spy:
        rem_mins = max(1, int((ensure_utc(spy.expires_at) - now).total_seconds() // 60))
        intel_block = (
            f"🕵️ <b>گزارش جاسوسی فعال</b> (اعتبار: {rem_mins} دقیقه):\n"
            f"🛡️ قدرت دفاعی دقیق: <b>{target.defense_power:,}</b>\n"
            f"🏦 خزانه دقیق هدف: <b>{target.treasury:,} SC</b>\n"
        )
    else:
        intel_block = (
            f"🌫️ <b>مه جنگ (اطلاعات تقریبی):</b>\n"
            f"🛡️ برآورد دفاع: <b>{_defense_fog_label(target.defense_power)}</b>\n"
            f"🏦 خزانه هدف: <b>🔒 مخفی (برای کشف، جاسوس بفرستید)</b>\n"
        )

    text = (
        f"🎯 <b>اطلاعات هدف: قبیله {target.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"❤️ پایداری پایگاه: <b>{target.base_hp:,} / {target.max_hp:,}</b>\n"
        f"{intel_block}"
        f"👥 تعداد اعضا: <b>{members_count:,} نفر</b> | 🚩 مناطق قابل تصرف: <b>{capturable_terrs}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"⚔️ قدرت حمله شخصی شما: <b>{db_user.personal_attack:,}</b>\n\n"
        f"نوع عملیات را انتخاب کنید:"
    )
    try:
        await callback.message.edit_text(
            text, reply_markup=_target_v2_keyboard(target.id, capturable_terrs)
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("atk:pick_terr:"))
async def cb_attack_pick_territory(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    target_id = int(callback.data.split(":")[2])
    target = await session.get(Tribe, target_id)
    if not target:
        return

    terrs = list(
        (
            await session.execute(
                select(Territory)
                .where(
                    Territory.owner_tribe_id == target.id,
                    Territory.is_capital.is_(False),
                )
                .order_by(Territory.id)
            )
        ).scalars().all()
    )
    if not terrs:
        await callback.answer("این قبیله هیچ منطقه استراتژیک قابل تصرفی ندارد.", show_alert=True)
        return

    now = utcnow()
    builder = InlineKeyboardBuilder()
    lines = [
        f"🚩 <b>انتخاب قلمرو برای تصرف از {target.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"در صورت پیروزی، مالکیت منطقه (و بونوس آن) به قبیله شما منتقل می‌شود:"
    ]
    for t in terrs:
        if t.protected_until and ensure_utc(t.protected_until) > now:
            rem_h = max(1, int(math.ceil((ensure_utc(t.protected_until) - now).total_seconds() / 3600)))
            lines.append(f"• 🔒 <code>{t.code}</code> <b>{t.name}</b> ({t.bonus_label}) — محافظت: {rem_h}ساعت")
        else:
            lines.append(f"• 🚩 <code>{t.code}</code> <b>{t.name}</b> ({t.bonus_label} | +{t.score_value} امتیاز)")
            builder.button(
                text=f"🚩 حمله به {t.code} ({t.name[:16]})",
                callback_data=f"atk:terr_mode:{t.id}",
            )
    builder.adjust(1)
    builder.row(
        InlineKeyboardButton(text="🔙 بازگشت به هدف", callback_data=f"atk:target:{target.id}")
    )
    await callback.message.edit_text("\n".join(lines), reply_markup=builder.as_markup())
    await callback.answer()


@router.callback_query(F.data.startswith("atk:terr_mode:"))
async def cb_attack_terr_mode(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    terr_id = int(callback.data.split(":")[2])
    terr = (
        await session.execute(
            select(Territory)
            .options(selectinload(Territory.owner_tribe))
            .where(Territory.id == terr_id)
        )
    ).scalar_one_or_none()
    if not terr or not terr.owner_tribe or terr.is_capital:
        await callback.answer("این منطقه قابل حمله نیست.", show_alert=True)
        return
    if terr.owner_tribe_id == db_user.tribe_id:
        await callback.answer("این منطقه متعلق به قبیله خودتان است!", show_alert=True)
        return

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"⚔️ حمله انفرادی به {terr.code}",
                    callback_data=f"atk:create:{terr.owner_tribe_id}:{OperationType.SOLO.value}:{terr.id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"👥 حمله گروهی به {terr.code}",
                    callback_data=f"atk:create:{terr.owner_tribe_id}:{OperationType.GROUP.value}:{terr.id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔙 بازگشت", callback_data=f"atk:pick_terr:{terr.owner_tribe_id}"
                )
            ],
        ]
    )
    await callback.message.edit_text(
        f"🚩 <b>عملیات تصرف منطقه {terr.name} ({terr.code})</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🏰 مالک فعلی: <b>{terr.owner_tribe.name}</b>\n"
        f"✨ مزیت منطقه: <b>{terr.bonus_label}</b> | ⭐ امتیاز: <b>+{terr.score_value}</b>\n\n"
        f"نوع عملیات تصرف را انتخاب کنید:",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data.startswith("atk:create:"))
async def cb_attack_create(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None:
        return

    parts = callback.data.split(":")
    target_id = int(parts[2])
    op_type = parts[3]
    terr_id = int(parts[4]) if len(parts) >= 5 and parts[4].isdigit() and int(parts[4]) > 0 else None

    try:
        op = await create_operation(
            session, db_user.id, target_id, op_type, target_territory_id=terr_id
        )
    except CombatError as err:
        await callback.answer(str(err), show_alert=True)
        return

    if op_type == OperationType.GROUP.value:
        target = await session.get(Tribe, target_id)
        terr_note = ""
        if terr_id:
            t_obj = await session.get(Territory, terr_id)
            if t_obj:
                terr_note = f"\n🚩 مأموریت: <b>تصرف منطقه {t_obj.name} ({t_obj.code})</b>"
        teammates = (
            await session.execute(
                select(User.telegram_id)
                .where(
                    User.tribe_id == db_user.tribe_id,
                    User.id != db_user.id,
                    User.is_banned.is_(False),
                )
                .order_by(desc(User.last_active_at))
                .limit(50)
            )
        ).scalars().all()

        invite_text = (
            f"🚨 <b>دعوت به حمله گروهی #{op.id}!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 فرمانده عملیات: <b>{html.escape(db_user.full_name)}</b>\n"
            f"🎯 هدف: <b>{target.name}</b>{terr_note}\n"
            f"برای مشارکت در عملیات و سهم بردن از غنایم، روی دکمه زیر بزنید:"
        )
        kb = get_group_invite_keyboard(op.id)
        for tg_id in teammates:
            try:
                await bot.send_message(tg_id, invite_text, reply_markup=kb)
            except Exception:
                pass

    await callback.answer("✅ اتاق عملیات ایجاد شد! اکنون تسلیحات خود را اضافه کنید.")
    await _render_operation_view(callback, session, db_user, op.id)


async def _render_operation_view(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User,
    op_id: int,
) -> None:
    op = (
        await session.execute(
            select(Operation)
            .options(
                selectinload(Operation.creator),
                selectinload(Operation.attacker_tribe),
                selectinload(Operation.defender_tribe),
                selectinload(Operation.target_territory),
                selectinload(Operation.participants).selectinload(
                    OperationParticipant.user
                ),
            )
            .where(Operation.id == op_id)
        )
    ).scalar_one_or_none()

    if not op:
        await callback.answer("عملیات یافت نشد.", show_alert=True)
        return

    if op.status == OperationStatus.RESOLVED.value:
        await callback.message.edit_text(
            op.report_text,
            reply_markup=get_operation_lobby_keyboard(op, False, False),
        )
        return

    if op.status == OperationStatus.CANCELLED.value:
        await callback.message.edit_text(
            f"❌ عملیات #{op.id} لغو شده است.",
            reply_markup=get_operation_lobby_keyboard(op, False, False),
        )
        return

    joined = [p for p in op.participants if p.status == ParticipantStatus.JOINED.value]
    my_part = next((p for p in joined if p.user_id == db_user.id), None)

    op_label = "👥 حمله گروهی" if op.op_type == OperationType.GROUP.value else "⚔️ حمله انفرادی"
    terr_line = (
        f"🚩 هدف قلمرو: <b>{op.target_territory.name} ({op.target_territory.code} — {op.target_territory.bonus_label})</b>\n"
        if op.target_territory
        else ""
    )
    timer_line = ""
    if op.launch_at:
        rem = max(0, int((ensure_utc(op.launch_at) - utcnow()).total_seconds() // 60))
        timer_line = f"⏳ اجرای خودکار تا: <b>{rem} دقیقه دیگر</b>\n"

    spy = await _get_active_spy_report(session, op.attacker_tribe_id, op.defender_tribe_id)
    def_display = (
        f"<b>{op.defender_tribe.defense_power:,}</b> (جاسوسی)"
        if spy
        else f"<b>{_defense_fog_label(op.defender_tribe.defense_power)}</b>"
    )

    part_lines = []
    for p in joined:
        uname = html.escape(p.user.full_name) if p.user else str(p.user_id)
        part_lines.append(f"• {uname}: ⚔️ <b>{p.attack_power:,}</b>")

    text = (
        f"{op_label} — <b>عملیات #{op.id}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"🔴 مهاجم: <b>{op.attacker_tribe.name}</b>\n"
        f"🎯 هدف: <b>{op.defender_tribe.name}</b> (دفاع: {def_display} | HP: <b>{op.defender_tribe.base_hp:,}</b>)\n"
        f"{terr_line}"
        f"💥 قدرت جمعی فعلی عملیات: <b>{op.total_attack_power:,}</b>\n"
        f"{timer_line}"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👥 <b>مشارکت‌کنندگان ({len(joined)} نفر):</b>\n"
        + ("\n".join(part_lines) if part_lines else "هنوز نیرویی اضافه نشده است.")
        + "\n\n<i>⚠️ موشک‌ها پس از شلیک مصرف می‌شوند؛ تلفات جنگنده بر اساس نسبت قدرت است.</i>"
    )

    try:
        await callback.message.edit_text(
            text,
            reply_markup=get_operation_lobby_keyboard(
                op=op,
                is_creator=(op.creator_user_id == db_user.id),
                has_joined_power=(my_part is not None and my_part.attack_power > 0),
            ),
        )
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.startswith("op:view:"))
async def cb_op_view(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    op_id = int(callback.data.split(":")[2])
    await _render_operation_view(callback, session, db_user, op_id)
    await callback.answer()


@router.callback_query(F.data.startswith("op:add_list:"))
async def cb_op_add_list(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    op_id = int(callback.data.split(":")[2])
    stacks = list(
        (
            await session.execute(
                select(UserEquipment)
                .join(EquipmentCatalog)
                .options(selectinload(UserEquipment.catalog))
                .where(
                    UserEquipment.user_id == db_user.id,
                    UserEquipment.is_shared.is_(False),
                    UserEquipment.status == EquipmentStatus.FREE.value,
                    UserEquipment.operation_id.is_(None),
                    UserEquipment.quantity > 0,
                    EquipmentCatalog.base_attack > 0,
                )
                .order_by(EquipmentCatalog.base_attack.desc())
            )
        ).scalars().all()
    )

    if not stacks:
        await callback.answer(
            "هیچ موشک یا جنگنده آزادی در انبار ندارید! ابتدا از فروشگاه خریداری کنید.",
            show_alert=True,
        )
        return

    text = (
        f"🚀 <b>تخصیص تسلیحات به عملیات #{op_id}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"موشک‌ها یا جنگنده‌های مورد نظر را انتخاب کنید:"
    )
    try:
        await callback.message.edit_text(
            text, reply_markup=get_op_equipment_picker_keyboard(op_id, stacks)
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data.startswith("op:commit:"))
async def cb_op_commit(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    parts = callback.data.split(":")
    op_id = int(parts[2])
    stack_id = int(parts[3])
    commit_all = parts[4] == "all"

    try:
        res = await commit_equipment_to_operation(
            session, db_user.id, op_id, stack_id, commit_all=commit_all
        )
    except CombatError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await callback.answer(
        f"🚀 {res['qty']}× {res['name']} قفل شد! قدرت کل عملیات: {res['op_attack_power']:,}",
        show_alert=True,
    )
    await _render_operation_view(callback, session, db_user, op_id)


@router.callback_query(F.data.startswith("op:leave:"))
async def cb_op_leave(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    op_id = int(callback.data.split(":")[2])
    try:
        await release_user_equipment_from_operation(
            session, db_user.id, op_id, mark_rejected=False
        )
    except CombatError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await callback.answer("🔙 تجهیزات شما به انبار بازگشت.", show_alert=True)
    await _render_operation_view(callback, session, db_user, op_id)


@router.callback_query(F.data.startswith("op:reject:"))
async def cb_op_reject(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    op_id = int(callback.data.split(":")[2])
    try:
        await release_user_equipment_from_operation(
            session, db_user.id, op_id, mark_rejected=True
        )
    except CombatError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await callback.answer("❌ درخواست مشارکت رد شد.", show_alert=True)
    try:
        await callback.message.edit_text(f"❌ شما درخواست مشارکت در عملیات #{op_id} را رد کردید.")
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.startswith("op:cancel:"))
async def cb_op_cancel(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return
    op_id = int(callback.data.split(":")[2])
    try:
        await cancel_operation(session, db_user.id, op_id)
    except CombatError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await callback.answer("❌ عملیات لغو و تمام تجهیزات آزاد شدند.", show_alert=True)
    await cb_attack_hub(callback, session, db_user)


@router.callback_query(F.data.startswith("op:launch:"))
async def cb_op_launch(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None:
        return
    op_id = int(callback.data.split(":")[2])
    try:
        result = await resolve_operation(session, op_id, requester_user_id=db_user.id)
    except CombatError as err:
        await callback.answer(str(err), show_alert=True)
        return

    await callback.answer("💥 عملیات اجرا شد!", show_alert=False)
    try:
        await callback.message.edit_text(
            result["report_text"],
            reply_markup=get_operations_list_keyboard([], back_cb="menu:attack"),
        )
    except TelegramBadRequest:
        await callback.message.answer(result["report_text"])

    other_ids = [
        uid for uid in result.get("notify_tg_ids", []) if uid != callback.from_user.id
    ]
    result["notify_tg_ids"] = other_ids
    await publish_battle_notifications(bot, result)


@router.callback_query(F.data == "op:group_list")
async def cb_op_group_list(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    ops = list(
        (
            await session.execute(
                select(Operation)
                .options(selectinload(Operation.defender_tribe))
                .where(
                    Operation.attacker_tribe_id == db_user.tribe_id,
                    Operation.op_type == OperationType.GROUP.value,
                    Operation.status == OperationStatus.RECRUITING.value,
                )
                .order_by(desc(Operation.id))
            )
        ).scalars().all()
    )

    if not ops:
        await callback.answer("در حال حاضر هیچ حمله گروهی فعالی در قبیله شما باز نیست.", show_alert=True)
        return

    await callback.message.edit_text(
        f"👥 <b>عملیات‌های گروهی فعال قبیله {db_user.tribe.name}</b>\n"
        f"برای مشاهده، پذیرش یا رد مشارکت روی عملیات کلیک کنید:",
        reply_markup=get_operations_list_keyboard(ops, back_cb="menu:attack"),
    )
    await callback.answer()


@router.callback_query(F.data == "op:reports")
async def cb_op_reports(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    ops = list(
        (
            await session.execute(
                select(Operation)
                .options(
                    selectinload(Operation.attacker_tribe),
                    selectinload(Operation.defender_tribe),
                )
                .where(Operation.status == OperationStatus.RESOLVED.value)
                .order_by(desc(Operation.resolved_at), desc(Operation.id))
                .limit(10)
            )
        ).scalars().all()
    )

    if not ops:
        await callback.answer("هنوز هیچ نبردی در بازی ثبت نشده است.", show_alert=True)
        return

    await callback.message.edit_text(
        "📜 <b>۱۰ نبرد اخیر SALAM WAR</b>\nبرای مشاهده صفحه اختصاصی هر نبرد کلیک کنید:",
        reply_markup=get_operations_list_keyboard(ops, back_cb="menu:attack"),
    )
    await callback.answer()


# ════════════════════ احیای قبیله سقوط‌کرده ════════════════════


@router.callback_query(F.data == "revive:menu")
async def cb_revive_menu(
    callback: CallbackQuery, session: AsyncSession, db_user: User | None
) -> None:
    if db_user is None:
        return

    info = await get_revival_status(session, db_user.tribe_id)
    tribe = info["tribe"]
    if tribe.status != TribeStatus.ELIMINATED.value:
        await callback.answer("قبیله شما فعال است!", show_alert=True)
        return

    time_note = (
        "🟢 دوره انتظار به پایان رسیده و امکان ثبت امضا باز است."
        if info["can_revive_time"]
        else f"⏳ تا شروع بازسازی <b>{info['remaining_hours']} ساعت</b> باقی مانده است."
    )

    text = (
        f"🔥 <b>بازسازی و احیای قبیله {tribe.name}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"قبیله شما در نبرد سقوط کرده است. با مشارکت اعضای قبیله می‌توانید دوباره به میدان برگردید!\n\n"
        f"✍️ امضاهای ثبت‌شده: <b>{info['votes_count']} / {info['min_votes']} نفر</b>\n"
        f"💵 مشارکت هر عضو: <b>{info['cost_per_vote']:,} SC</b>\n"
        f"{time_note}"
    )
    try:
        await callback.message.edit_text(
            text, reply_markup=get_revival_keyboard(can_sign=info["can_revive_time"])
        )
    except TelegramBadRequest:
        pass
    await callback.answer()


@router.callback_query(F.data == "revive:sign")
async def cb_revive_sign(
    callback: CallbackQuery,
    session: AsyncSession,
    db_user: User | None,
    bot: Bot,
) -> None:
    if db_user is None:
        return

    try:
        res = await sign_tribe_revival(session, db_user.id)
    except CombatError as err:
        await callback.answer(str(err), show_alert=True)
        return

    if res["revived"]:
        msg = (
            f"🔥🎉 <b>قبیله {res['tribe_name']} دوباره احیا شد!</b>\n"
            f"پایگاه قبیله با ۵۰٪ پایداری و ۶ ساعت سپر حفاظتی به میدان SALAM WAR بازگشت."
        )
        if settings.NEWS_CHANNEL_ID:
            try:
                await bot.send_message(settings.NEWS_CHANNEL_ID, msg)
            except Exception:
                pass
        await callback.message.edit_text(msg, reply_markup=get_revival_keyboard(False))
        await callback.answer("🔥 قبیله احیا شد!", show_alert=True)
    else:
        await callback.answer(
            f"✅ امضای شما ثبت شد ({res['votes']}/{res['min_votes']})",
            show_alert=True,
        )
        await cb_revive_menu(callback, session, db_user)