from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from db.models import (
    RELATION_LABELS,
    CoalitionMember,
    DiplomacyRelation,
    RelationType,
    Tribe,
)


def get_diplomacy_hub_keyboard(
    pending_count: int, is_neutral: bool
) -> InlineKeyboardMarkup:
    neutral_txt = "⚔️ خروج از بی‌طرفی" if is_neutral else "🏳️ اعلام بی‌طرفی"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📨 ارسال پیشنهاد دیپلماتیک",
                    callback_data="dip:send_pick_tribe",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"📥 درخواست‌های در انتظار ({pending_count})",
                    callback_data="dip:pending",
                ),
                InlineKeyboardButton(
                    text="📋 روابط فعال من",
                    callback_data="dip:active",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🌐 ائتلاف‌های چندقبیله‌ای",
                    callback_data="dip:coalitions",
                ),
                InlineKeyboardButton(
                    text=neutral_txt,
                    callback_data="dip:toggle_neutral",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="📜 تاریخچه روابط و خیانت‌ها",
                    callback_data="dip:history",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏠 بازگشت به منوی اصلی",
                    callback_data="menu:main",
                )
            ],
        ]
    )


def get_diplomacy_tribes_keyboard(
    tribes: list[Tribe], my_tribe_id: int, prefix: str = "dip:pick_rel"
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for t in tribes:
        if t.id == my_tribe_id:
            continue
        builder.button(text=f"🏰 {t.name}", callback_data=f"{prefix}:{t.id}")
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="🔙 بازگشت به دیپلماسی", callback_data="menu:diplomacy"))
    return builder.as_markup()


def get_relation_type_keyboard(target_tribe_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🤝 پیشنهاد اتحاد رسمی",
                    callback_data=f"dip:send:{target_tribe_id}:{RelationType.ALLIANCE.value}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🛡️ پیمان عدم تعرض (NAP)",
                    callback_data=f"dip:send:{target_tribe_id}:{RelationType.NAP.value}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏳️ درخواست آتش‌بس موقت",
                    callback_data=f"dip:send:{target_tribe_id}:{RelationType.CEASEFIRE.value}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🕊️ درخواست پیمان صلح",
                    callback_data=f"dip:send:{target_tribe_id}:{RelationType.PEACE.value}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔙 انتخاب قبیله دیگر",
                    callback_data="dip:send_pick_tribe",
                )
            ],
        ]
    )


def get_pending_relations_keyboard(
    rels: list[DiplomacyRelation],
    co_invites: list[CoalitionMember],
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for r in rels:
        lbl = RELATION_LABELS.get(r.rel_type, r.rel_type)
        builder.row(
            InlineKeyboardButton(
                text=f"✅ قبول {lbl} ({r.initiator_tribe.name})",
                callback_data=f"dip:resp:{r.id}:accept",
            ),
            InlineKeyboardButton(
                text="❌ رد",
                callback_data=f"dip:resp:{r.id}:reject",
            ),
        )
    for ci in co_invites:
        builder.row(
            InlineKeyboardButton(
                text=f"✅ عضویت در ائتلاف «{ci.coalition.name}»",
                callback_data=f"dip:co_resp:{ci.id}:accept",
            ),
            InlineKeyboardButton(
                text="❌ رد",
                callback_data=f"dip:co_resp:{ci.id}:reject",
            ),
        )
    builder.row(InlineKeyboardButton(text="🔙 بازگشت به دیپلماسی", callback_data="menu:diplomacy"))
    return builder.as_markup()


def get_active_relations_keyboard(
    rels: list[DiplomacyRelation], my_tribe_id: int
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for r in rels:
        other = r.target_tribe if r.initiator_tribe_id == my_tribe_id else r.initiator_tribe
        lbl = RELATION_LABELS.get(r.rel_type, r.rel_type)
        builder.button(
            text=f"💔 لغو {lbl} با {other.name}",
            callback_data=f"dip:break:{r.id}",
        )
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 بازگشت به دیپلماسی", callback_data="menu:diplomacy"))
    return builder.as_markup()


def get_coalitions_keyboard(
    in_coalition: bool, is_leader: bool
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if not in_coalition:
        rows.append(
            [InlineKeyboardButton(text="➕ تأسیس ائتلاف جدید", callback_data="dip:co_create")]
        )
    else:
        if is_leader:
            rows.append(
                [
                    InlineKeyboardButton(
                        text="📨 دعوت قبیله جدید به ائتلاف",
                        callback_data="dip:co_invite_pick",
                    )
                ]
            )
        rows.append(
            [
                InlineKeyboardButton(
                    text="🚪 خروج / انحلال ائتلاف",
                    callback_data="dip:co_leave",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="🔙 بازگشت به دیپلماسی", callback_data="menu:diplomacy")])
    return InlineKeyboardMarkup(inline_keyboard=rows)