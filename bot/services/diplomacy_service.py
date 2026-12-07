from datetime import timedelta

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.config import settings
from bot.services.economy_service import ensure_utc, get_setting_int, utcnow
from bot.services.media_service import record_news_event
from db.models import (
    RELATION_LABELS,
    Coalition,
    CoalitionMember,
    DiplomacyHistory,
    DiplomacyRelation,
    RelationStatus,
    RelationType,
    Tribe,
    TribeStatus,
    User,
    UserRole,
)


class DiplomacyError(Exception):
    """خطای قابل نمایش در سیستم دیپلماسی و اتحاد."""


async def can_manage_diplomacy(session: AsyncSession, user: User) -> bool:
    """فرمانده قبیله یا ادمین (و اگر قبیله هنوز فرمانده نداشته باشد، اعضای قبیله برای راه‌اندازی)."""
    if user.telegram_id in settings.admin_ids_list:
        return True
    if user.role == UserRole.COMMANDER.value:
        return True

    has_cmd = (
        await session.execute(
            select(func.count(User.id)).where(
                User.tribe_id == user.tribe_id,
                User.role == UserRole.COMMANDER.value,
            )
        )
    ).scalar_one()
    return int(has_cmd) == 0


async def get_allied_tribe_ids(session: AsyncSession, tribe_id: int) -> set[int]:
    """شناسه تمام قبایل متحد (اتحاد دوجانبه فعال + هم‌ائتلاف‌ها)."""
    now = utcnow()
    allies: set[int] = set()

    # ۱. اتحادهای دوجانبه فعال
    rels = (
        await session.execute(
            select(DiplomacyRelation).where(
                DiplomacyRelation.rel_type == RelationType.ALLIANCE.value,
                DiplomacyRelation.status == RelationStatus.ACTIVE.value,
                or_(
                    DiplomacyRelation.tribe_a_id == tribe_id,
                    DiplomacyRelation.tribe_b_id == tribe_id,
                ),
            )
        )
    ).scalars().all()
    for r in rels:
        if r.expires_at and ensure_utc(r.expires_at) <= now:
            continue
        other = r.tribe_b_id if r.tribe_a_id == tribe_id else r.tribe_a_id
        allies.add(other)

    # ۲. اعضای هم‌ائتلاف
    my_coalition_ids = list(
        (
            await session.execute(
                select(CoalitionMember.coalition_id)
                .join(Coalition)
                .where(
                    CoalitionMember.tribe_id == tribe_id,
                    CoalitionMember.status == RelationStatus.ACTIVE.value,
                    Coalition.is_active.is_(True),
                )
            )
        ).scalars().all()
    )
    if my_coalition_ids:
        co_tribes = (
            await session.execute(
                select(CoalitionMember.tribe_id).where(
                    CoalitionMember.coalition_id.in_(my_coalition_ids),
                    CoalitionMember.status == RelationStatus.ACTIVE.value,
                    CoalitionMember.tribe_id != tribe_id,
                )
            )
        ).scalars().all()
        allies.update(int(tid) for tid in co_tribes)

    return allies


async def get_attack_block_reason(
    session: AsyncSession, attacker_tribe_id: int, defender_tribe_id: int
) -> str | None:
    """بررسی اینکه آیا اتحاد، ائتلاف، NAP یا آتش‌بس مانع حمله می‌شود یا خیر."""
    now = utcnow()
    a, b = sorted([attacker_tribe_id, defender_tribe_id])

    rels = (
        await session.execute(
            select(DiplomacyRelation).where(
                DiplomacyRelation.tribe_a_id == a,
                DiplomacyRelation.tribe_b_id == b,
                DiplomacyRelation.status == RelationStatus.ACTIVE.value,
                DiplomacyRelation.rel_type.in_(
                    [
                        RelationType.ALLIANCE.value,
                        RelationType.NAP.value,
                        RelationType.CEASEFIRE.value,
                    ]
                ),
            )
        )
    ).scalars().all()

    for r in rels:
        if r.expires_at and ensure_utc(r.expires_at) <= now:
            r.status = RelationStatus.EXPIRED.value
            continue
        label = RELATION_LABELS.get(r.rel_type, r.rel_type)
        return f"به دلیل وجود «{label}» فعال، حمله به این قبیله مجاز نیست."

    allies = await get_allied_tribe_ids(session, attacker_tribe_id)
    if defender_tribe_id in allies:
        return "این قبیله عضو ائتلاف مشترک شماست و حمله به متحدان مجاز نیست."

    return None


async def send_diplomacy_request(
    session: AsyncSession,
    user: User,
    target_tribe_id: int,
    rel_type: str,
) -> dict:
    if not await can_manage_diplomacy(session, user):
        raise DiplomacyError("فقط فرمانده قبیله مجاز به ارسال پیشنهادهای دیپلماتیک است.")

    if user.tribe_id == target_tribe_id:
        raise DiplomacyError("امکان ثبت رابطه دیپلماتیک با قبیله خودتان وجود ندارد.")

    my_tribe = await session.get(Tribe, user.tribe_id)
    target = await session.get(Tribe, target_tribe_id)
    if not my_tribe or not target:
        raise DiplomacyError("قبیله یافت نشد.")
    if my_tribe.status != TribeStatus.ACTIVE.value or target.status != TribeStatus.ACTIVE.value:
        raise DiplomacyError("روابط دیپلماتیک فقط بین قبایل فعال امکان‌پذیر است.")

    now = utcnow()
    if rel_type == RelationType.ALLIANCE.value:
        if my_tribe.alliance_ban_until and ensure_utc(my_tribe.alliance_ban_until) > now:
            hrs = max(
                1, int((ensure_utc(my_tribe.alliance_ban_until) - now).total_seconds() // 3600)
            )
            raise DiplomacyError(
                f"به دلیل سابقه خیانت اخیر، قبیله شما تا {hrs} ساعت دیگر اجازه عقد اتحاد جدید ندارد."
            )

    a, b = sorted([my_tribe.id, target.id])
    existing = (
        await session.execute(
            select(DiplomacyRelation).where(
                DiplomacyRelation.tribe_a_id == a,
                DiplomacyRelation.tribe_b_id == b,
                DiplomacyRelation.rel_type == rel_type,
                DiplomacyRelation.status.in_(
                    [RelationStatus.PENDING.value, RelationStatus.ACTIVE.value]
                ),
            )
        )
    ).scalar_one_or_none()

    if existing:
        if existing.status == RelationStatus.ACTIVE.value:
            raise DiplomacyError("این پیمان هم‌اکنون بین دو قبیله فعال است.")
        raise DiplomacyError("درخواست مشابهی در حال حاضر در انتظار پاسخ است.")

    rel = DiplomacyRelation(
        tribe_a_id=a,
        tribe_b_id=b,
        initiator_tribe_id=my_tribe.id,
        target_tribe_id=target.id,
        rel_type=rel_type,
        status=RelationStatus.PENDING.value,
    )
    session.add(rel)
    await session.commit()

    # یافتن فرمانده (یا اعضای فعال در صورت نبود فرمانده) برای اطلاع‌رسانی
    target_leaders = list(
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
    if not target_leaders:
        target_leaders = list(
            (
                await session.execute(
                    select(User.telegram_id)
                    .where(User.tribe_id == target.id, User.is_banned.is_(False))
                    .order_by(desc(User.last_active_at))
                    .limit(5)
                )
            ).scalars().all()
        )

    return {
        "relation_id": rel.id,
        "rel_type": rel_type,
        "initiator_name": my_tribe.name,
        "target_name": target.name,
        "notify_tg_ids": target_leaders,
    }


async def respond_diplomacy_request(
    session: AsyncSession,
    user: User,
    relation_id: int,
    accept: bool,
) -> dict:
    if not await can_manage_diplomacy(session, user):
        raise DiplomacyError("فقط فرمانده قبیله می‌تواند به درخواست‌های دیپلماتیک پاسخ دهد.")

    rel = (
        await session.execute(
            select(DiplomacyRelation)
            .options(
                selectinload(DiplomacyRelation.initiator_tribe),
                selectinload(DiplomacyRelation.target_tribe),
            )
            .where(DiplomacyRelation.id == relation_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not rel or rel.status != RelationStatus.PENDING.value:
        raise DiplomacyError("این درخواست دیگر معتبر یا در انتظار پاسخ نیست.")

    if rel.target_tribe_id != user.tribe_id:
        raise DiplomacyError("این درخواست خطاب به قبیله شما نیست.")

    now = utcnow()
    label = RELATION_LABELS.get(rel.rel_type, rel.rel_type)
    init_name = rel.initiator_tribe.name
    targ_name = rel.target_tribe.name

    news_text = None
    if accept:
        rel.status = RelationStatus.ACTIVE.value
        if rel.rel_type == RelationType.NAP.value:
            days = await get_setting_int(session, "nap_duration_days", 3)
            rel.expires_at = now + timedelta(days=days)
        elif rel.rel_type == RelationType.CEASEFIRE.value:
            hours = await get_setting_int(session, "ceasefire_duration_hours", 24)
            rel.expires_at = now + timedelta(hours=hours)
        elif rel.rel_type == RelationType.ALLIANCE.value:
            # خروج خودکار از حالت بی‌طرفی در صورت عقد اتحاد
            rel.initiator_tribe.is_neutral = False
            rel.target_tribe.is_neutral = False

        summary = f"{label} میان «{init_name}» و «{targ_name}» به امضا رسید."
        session.add(
            DiplomacyHistory(
                actor_tribe_id=rel.target_tribe_id,
                target_tribe_id=rel.initiator_tribe_id,
                event_type=f"{rel.rel_type}_accepted",
                is_betrayal=False,
                summary=summary,
            )
        )
        news_text = (
            f"🤝 <b>رویداد دیپلماتیک جدید</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"{summary}"
        )
        await record_news_event(
            session,
            category="diplomacy",
            title=f"{label}: {init_name} و {targ_name}",
            body=summary,
            published=bool(settings.NEWS_CHANNEL_ID),
        )
    else:
        rel.status = RelationStatus.REJECTED.value
        summary = f"درخواست {label} از طرف «{init_name}» توسط «{targ_name}» رد شد."
        session.add(
            DiplomacyHistory(
                actor_tribe_id=rel.target_tribe_id,
                target_tribe_id=rel.initiator_tribe_id,
                event_type=f"{rel.rel_type}_rejected",
                is_betrayal=False,
                summary=summary,
            )
        )

    await session.commit()
    return {
        "accepted": accept,
        "summary": summary,
        "news_text": news_text,
    }


async def break_diplomacy_relation(
    session: AsyncSession, user: User, relation_id: int
) -> dict:
    """لغو پیمان فعال؛ شکستن اتحاد یا NAP پیش از موعد به عنوان خیانت ثبت می‌شود."""
    if not await can_manage_diplomacy(session, user):
        raise DiplomacyError("فقط فرمانده قبیله مجاز به لغو پیمان‌هاست.")

    rel = (
        await session.execute(
            select(DiplomacyRelation)
            .options(
                selectinload(DiplomacyRelation.initiator_tribe),
                selectinload(DiplomacyRelation.target_tribe),
            )
            .where(DiplomacyRelation.id == relation_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not rel or rel.status != RelationStatus.ACTIVE.value:
        raise DiplomacyError("پیمان فعال مورد نظر یافت نشد.")

    if user.tribe_id not in (rel.tribe_a_id, rel.tribe_b_id):
        raise DiplomacyError("شما طرف این پیمان نیستید.")

    now = utcnow()
    actor = await session.get(Tribe, user.tribe_id)
    other_id = rel.tribe_b_id if rel.tribe_a_id == user.tribe_id else rel.tribe_a_id
    other = await session.get(Tribe, other_id)

    is_betrayal = False
    if rel.rel_type == RelationType.ALLIANCE.value:
        # شکستن اتحاد همیشه به عنوان خروج یک‌طرفه / خیانت در سابقه ثبت می‌شود
        is_betrayal = True
    elif rel.rel_type == RelationType.NAP.value and rel.expires_at:
        if ensure_utc(rel.expires_at) > now:
            is_betrayal = True

    label = RELATION_LABELS.get(rel.rel_type, rel.rel_type)
    if is_betrayal:
        rel.status = RelationStatus.BETRAYED.value
        ban_hours = await get_setting_int(session, "betrayal_ban_hours", 48)
        actor.betrayal_count += 1
        actor.alliance_ban_until = now + timedelta(hours=ban_hours)
        summary = (
            f"🗡️ خیانت دیپلماتیک! قبیله «{actor.name}» {label} با «{other.name}» را نقض کرد "
            f"(محدودیت اتحاد جدید: {ban_hours} ساعت)."
        )
    else:
        rel.status = RelationStatus.CANCELLED.value
        summary = f"قبیله «{actor.name}» {label} با «{other.name}» را لغو کرد."

    session.add(
        DiplomacyHistory(
            actor_tribe_id=actor.id,
            target_tribe_id=other.id,
            event_type="betrayal" if is_betrayal else "relation_cancelled",
            is_betrayal=is_betrayal,
            summary=summary,
        )
    )
    news_text = (
        f"{'🚨🗡️ <b>شکستن اتحاد و ثبت خیانت!</b>' if is_betrayal else '📢 <b>لغو پیمان دیپلماتیک</b>'}\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"{summary}"
    )
    await record_news_event(
        session,
        category="diplomacy",
        title="خیانت دیپلماتیک" if is_betrayal else "لغو پیمان",
        body=summary,
        published=bool(settings.NEWS_CHANNEL_ID),
    )
    await session.commit()
    return {"is_betrayal": is_betrayal, "summary": summary, "news_text": news_text}


async def toggle_neutrality(session: AsyncSession, user: User) -> dict:
    if not await can_manage_diplomacy(session, user):
        raise DiplomacyError("فقط فرمانده قبیله می‌تواند وضعیت بی‌طرفی را تغییر دهد.")

    tribe = await session.get(Tribe, user.tribe_id)
    tribe.is_neutral = not tribe.is_neutral
    if tribe.is_neutral:
        summary = f"🏳️ قبیله «{tribe.name}» به‌صورت رسمی اعلام بی‌طرفی کرد."
    else:
        summary = f"⚔️ قبیله «{tribe.name}» از وضعیت بی‌طرفی خارج شد."

    session.add(
        DiplomacyHistory(
            actor_tribe_id=tribe.id,
            target_tribe_id=None,
            event_type="neutrality_toggle",
            is_betrayal=False,
            summary=summary,
        )
    )
    await record_news_event(
        session,
        category="diplomacy",
        title=f"موضع رسمی {tribe.name}",
        body=summary,
        published=bool(settings.NEWS_CHANNEL_ID),
    )
    await session.commit()
    return {
        "is_neutral": tribe.is_neutral,
        "summary": summary,
        "news_text": f"🏛️ <b>بیانیه موضع سیاسی</b>\n━━━━━━━━━━━━━━━━━━━━\n{summary}",
    }


# ════════════════════ ائتلاف چندقبیله‌ای (Coalitions) ════════════════════

async def create_coalition(session: AsyncSession, user: User, name: str) -> dict:
    if not await can_manage_diplomacy(session, user):
        raise DiplomacyError("فقط فرمانده قبیله می‌تواند ائتلاف جدید تأسیس کند.")

    cleaned = name.strip()
    if len(cleaned) < 3 or len(cleaned) > 50:
        raise DiplomacyError("نام ائتلاف باید بین ۳ تا ۵۰ کاراکتر باشد.")

    existing_member = (
        await session.execute(
            select(CoalitionMember)
            .join(Coalition)
            .where(
                CoalitionMember.tribe_id == user.tribe_id,
                CoalitionMember.status == RelationStatus.ACTIVE.value,
                Coalition.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if existing_member:
        raise DiplomacyError("قبیله شما هم‌اکنون عضو یک ائتلاف فعال است. ابتدا از آن خارج شوید.")

    dup = (
        await session.execute(select(Coalition).where(Coalition.name == cleaned))
    ).scalar_one_or_none()
    if dup:
        raise DiplomacyError("ائتلافی با این نام قبلاً ثبت شده است.")

    tribe = await session.get(Tribe, user.tribe_id)
    tribe.is_neutral = False

    co = Coalition(name=cleaned, leader_tribe_id=tribe.id, is_active=True)
    session.add(co)
    await session.flush()

    session.add(
        CoalitionMember(
            coalition_id=co.id,
            tribe_id=tribe.id,
            status=RelationStatus.ACTIVE.value,
        )
    )
    summary = f"🌐 ائتلاف چندقبیله‌ای «{cleaned}» به رهبری «{tribe.name}» تشکیل شد."
    session.add(
        DiplomacyHistory(
            actor_tribe_id=tribe.id,
            target_tribe_id=None,
            event_type="coalition_created",
            is_betrayal=False,
            summary=summary,
        )
    )
    await record_news_event(
        session,
        category="diplomacy",
        title=f"تشکیل ائتلاف {cleaned}",
        body=summary,
        published=bool(settings.NEWS_CHANNEL_ID),
    )
    await session.commit()
    return {
        "coalition_id": co.id,
        "name": cleaned,
        "summary": summary,
        "news_text": f"🌐 <b>تشکیل ائتلاف جدید</b>\n━━━━━━━━━━━━━━━━━━━━\n{summary}",
    }


async def invite_to_coalition(
    session: AsyncSession, user: User, target_tribe_id: int
) -> dict:
    if not await can_manage_diplomacy(session, user):
        raise DiplomacyError("فقط فرمانده قبیله رهبر ائتلاف مجاز به ارسال دعوت‌نامه است.")

    co = (
        await session.execute(
            select(Coalition).where(
                Coalition.leader_tribe_id == user.tribe_id,
                Coalition.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if not co:
        raise DiplomacyError("قبیله شما رهبر هیچ ائتلاف فعالی نیست.")

    max_m = await get_setting_int(session, "coalition_max_members", 5)
    active_count = int(
        (
            await session.execute(
                select(func.count(CoalitionMember.id)).where(
                    CoalitionMember.coalition_id == co.id,
                    CoalitionMember.status == RelationStatus.ACTIVE.value,
                )
            )
        ).scalar_one()
    )
    if active_count >= max_m:
        raise DiplomacyError(f"ظرفیت ائتلاف تکمیل شده است (حداکثر {max_m} قبیله).")

    target = await session.get(Tribe, target_tribe_id)
    if not target or target.status != TribeStatus.ACTIVE.value:
        raise DiplomacyError("قبیله هدف فعال نیست.")

    already = (
        await session.execute(
            select(CoalitionMember).where(
                CoalitionMember.coalition_id == co.id,
                CoalitionMember.tribe_id == target.id,
            )
        )
    ).scalar_one_or_none()
    if already:
        if already.status == RelationStatus.ACTIVE.value:
            raise DiplomacyError("این قبیله هم‌اکنون عضو ائتلاف است.")
        already.status = RelationStatus.PENDING.value
    else:
        session.add(
            CoalitionMember(
                coalition_id=co.id,
                tribe_id=target.id,
                status=RelationStatus.PENDING.value,
            )
        )
    await session.commit()
    return {"coalition_name": co.name, "target_name": target.name}


async def respond_coalition_invite(
    session: AsyncSession, user: User, member_row_id: int, accept: bool
) -> dict:
    if not await can_manage_diplomacy(session, user):
        raise DiplomacyError("فقط فرمانده قبیله می‌تواند به دعوت ائتلاف پاسخ دهد.")

    cm = (
        await session.execute(
            select(CoalitionMember)
            .options(selectinload(CoalitionMember.coalition), selectinload(CoalitionMember.tribe))
            .where(CoalitionMember.id == member_row_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if not cm or cm.tribe_id != user.tribe_id or cm.status != RelationStatus.PENDING.value:
        raise DiplomacyError("دعوت‌نامه معتبر نیست.")

    news_text = None
    if accept:
        # بررسی عدم عضویت هم‌زمان در ائتلاف دیگر
        other_active = (
            await session.execute(
                select(CoalitionMember)
                .join(Coalition)
                .where(
                    CoalitionMember.tribe_id == user.tribe_id,
                    CoalitionMember.status == RelationStatus.ACTIVE.value,
                    Coalition.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if other_active:
            raise DiplomacyError("ابتدا از ائتلاف فعلی خود خارج شوید.")

        cm.status = RelationStatus.ACTIVE.value
        cm.tribe.is_neutral = False
        summary = f"🌐 قبیله «{cm.tribe.name}» رسماً به ائتلاف «{cm.coalition.name}» پیوست."
        session.add(
            DiplomacyHistory(
                actor_tribe_id=cm.tribe_id,
                target_tribe_id=cm.coalition.leader_tribe_id,
                event_type="coalition_joined",
                is_betrayal=False,
                summary=summary,
            )
        )
        news_text = f"🌐 <b>گسترش ائتلاف</b>\n━━━━━━━━━━━━━━━━━━━━\n{summary}"
        await record_news_event(
            session,
            category="diplomacy",
            title=f"پیوستن به ائتلاف {cm.coalition.name}",
            body=summary,
            published=bool(settings.NEWS_CHANNEL_ID),
        )
    else:
        await session.delete(cm)
        summary = f"دعوت عضویت در ائتلاف «{cm.coalition.name}» رد شد."

    await session.commit()
    return {"accepted": accept, "summary": summary, "news_text": news_text}


async def leave_coalition(session: AsyncSession, user: User) -> dict:
    if not await can_manage_diplomacy(session, user):
        raise DiplomacyError("فقط فرمانده قبیله می‌تواند از ائتلاف خارج شود.")

    cm = (
        await session.execute(
            select(CoalitionMember)
            .join(Coalition)
            .options(selectinload(CoalitionMember.coalition), selectinload(CoalitionMember.tribe))
            .where(
                CoalitionMember.tribe_id == user.tribe_id,
                CoalitionMember.status == RelationStatus.ACTIVE.value,
                Coalition.is_active.is_(True),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not cm:
        raise DiplomacyError("قبیله شما عضو هیچ ائتلاف فعالی نیست.")

    co = cm.coalition
    tribe = cm.tribe
    if co.leader_tribe_id == tribe.id:
        co.is_active = False
        summary = f"🌐 ائتلاف «{co.name}» توسط رهبر آن («{tribe.name}») منحل شد."
    else:
        await session.delete(cm)
        summary = f"🌐 قبیله «{tribe.name}» از ائتلاف «{co.name}» خارج شد."

    session.add(
        DiplomacyHistory(
            actor_tribe_id=tribe.id,
            target_tribe_id=None,
            event_type="coalition_left",
            is_betrayal=False,
            summary=summary,
        )
    )
    await session.commit()
    return {"summary": summary}