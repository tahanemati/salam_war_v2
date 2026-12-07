from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.services.economy_service import ensure_utc, utcnow
from db.models import (
    Operation,
    OperationStatus,
    OperationType,
    Tribe,
    TribeStatus,
    UserEquipment,
)


def get_defense_hub_keyboard(is_eliminated: bool = False) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if is_eliminated:
        rows.append(
            [InlineKeyboardButton(text="🔥 احیای قبیله سقوط‌کرده", callback_data="revive:menu")]
        )
    else:
        rows.append(
            [InlineKeyboardButton(text="➕ اعزام تجهیزات به دفاع قبیله", callback_data="def:assign_list")]
        )
        rows.append(
            [InlineKeyboardButton(text="➖ بازگرداندن تجهیزات دفاعی به انبار", callback_data="def:recall_list")]
        )
    rows.append([InlineKeyboardButton(text="🏠 بازگشت به منوی اصلی", callback_data="menu:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_defense_stacks_keyboard(
    stacks: list[UserEquipment], mode: str
) -> InlineKeyboardMarkup:
    """mode = 'assign' یا 'recall'"""
    builder = InlineKeyboardBuilder()
    for st in stacks:
        if mode == "assign":
            builder.button(
                text=f"➕ ۱× {st.catalog.name} (Lv.{st.level}) | کل: {st.quantity}",
                callback_data=f"def:do_assign:{st.id}:one",
            )
            if st.quantity > 1:
                builder.button(
                    text=f"➕ همه ({st.quantity}×)",
                    callback_data=f"def:do_assign:{st.id}:all",
                )
        else:
            builder.button(
                text=f"➖ ۱× {st.catalog.name} (Lv.{st.level}) | مستقر: {st.quantity}",
                callback_data=f"def:do_recall:{st.id}:one",
            )
            if st.quantity > 1:
                builder.button(
                    text=f"➖ همه ({st.quantity}×)",
                    callback_data=f"def:do_recall:{st.id}:all",
                )
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="🔙 بازگشت به سیستم دفاع", callback_data="menu:defense"))
    return builder.as_markup()


def get_attack_hub_keyboard(
    tribes: list[Tribe],
    user_tribe_id: int,
    active_group_count: int = 0,
    my_open_op_id: int | None = None,
    is_eliminated: bool = False,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()

    if is_eliminated:
        builder.row(
            InlineKeyboardButton(text="🔥 احیای قبیله سقوط‌کرده", callback_data="revive:menu")
        )
    else:
        if my_open_op_id is not None:
            builder.row(
                InlineKeyboardButton(
                    text=f"⚡ ادامه عملیات باز من (#{my_open_op_id})",
                    callback_data=f"op:view:{my_open_op_id}",
                )
            )
        builder.row(
            InlineKeyboardButton(
                text=f"👥 حملات گروهی فعال قبیله ({active_group_count})",
                callback_data="op:group_list",
            ),
            InlineKeyboardButton(
                text="📜 گزارش جنگ‌های اخیر",
                callback_data="op:reports",
            ),
        )

        now = utcnow()
        tribe_buttons: list[InlineKeyboardButton] = []
        for t in tribes:
            if t.id == user_tribe_id:
                continue
            if t.status != TribeStatus.ACTIVE.value:
                icon = "💀"
            elif t.shield_until and ensure_utc(t.shield_until) > now:
                icon = "🛡️"
            else:
                icon = "🎯"
            tribe_buttons.append(
                InlineKeyboardButton(
                    text=f"{icon} {t.name}",
                    callback_data=f"atk:target:{t.id}",
                )
            )
        for i in range(0, len(tribe_buttons), 2):
            builder.row(*tribe_buttons[i : i + 2])

    builder.row(InlineKeyboardButton(text="🏠 بازگشت به منوی اصلی", callback_data="menu:main"))
    return builder.as_markup()


def get_target_mode_keyboard(target_tribe_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="⚔️ حمله انفرادی (اجرای مستقیم)",
                    callback_data=f"atk:create:{target_tribe_id}:{OperationType.SOLO.value}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="👥 ایجاد لابی حمله گروهی (دعوت از قبیله)",
                    callback_data=f"atk:create:{target_tribe_id}:{OperationType.GROUP.value}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔙 بازگشت به فهرست اهداف",
                    callback_data="menu:attack",
                )
            ],
        ]
    )


def get_operation_lobby_keyboard(
    op: Operation,
    is_creator: bool,
    has_joined_power: bool,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []

    if op.status in (OperationStatus.STAGING.value, OperationStatus.RECRUITING.value):
        rows.append(
            [
                InlineKeyboardButton(
                    text="🚀 افزودن موشک / جنگنده به عملیات",
                    callback_data=f"op:add_list:{op.id}",
                )
            ]
        )
        if is_creator:
            rows.append(
                [
                    InlineKeyboardButton(
                        text="🔥 شلیک و اجرای نهایی عملیات!",
                        callback_data=f"op:launch:{op.id}",
                    )
                ]
            )
            rows.append(
                [
                    InlineKeyboardButton(
                        text="❌ لغو عملیات و آزادسازی تجهیزات",
                        callback_data=f"op:cancel:{op.id}",
                    )
                ]
            )
        else:
            if has_joined_power:
                rows.append(
                    [
                        InlineKeyboardButton(
                            text="🔙 خروج از عملیات و پس‌گرفتن تجهیزات",
                            callback_data=f"op:leave:{op.id}",
                        )
                    ]
                )
            else:
                rows.append(
                    [
                        InlineKeyboardButton(
                            text="❌ رد درخواست مشارکت",
                            callback_data=f"op:reject:{op.id}",
                        )
                    ]
                )

    rows.append(
        [
            InlineKeyboardButton(text="🔄 بروزرسانی", callback_data=f"op:view:{op.id}"),
            InlineKeyboardButton(text="🔙 منوی حمله", callback_data="menu:attack"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_op_equipment_picker_keyboard(
    op_id: int, stacks: list[UserEquipment]
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for st in stacks:
        builder.button(
            text=f"🚀 ۱× {st.catalog.name} (Lv.{st.level}) | کل: {st.quantity}",
            callback_data=f"op:commit:{op_id}:{st.id}:one",
        )
        if st.quantity > 1:
            builder.button(
                text=f"🚀 همه ({st.quantity}×)",
                callback_data=f"op:commit:{op_id}:{st.id}:all",
            )
    builder.adjust(2)
    builder.row(
        InlineKeyboardButton(
            text="🔙 بازگشت به اتاق عملیات", callback_data=f"op:view:{op_id}"
        )
    )
    return builder.as_markup()


def get_group_invite_keyboard(op_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ پذیرش و تخصیص تسلیحات",
                    callback_data=f"op:add_list:{op_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="👀 مشاهده جزئیات عملیات",
                    callback_data=f"op:view:{op_id}",
                ),
                InlineKeyboardButton(
                    text="❌ رد درخواست",
                    callback_data=f"op:reject:{op_id}",
                ),
            ],
        ]
    )


def get_operations_list_keyboard(
    ops: list[Operation], back_cb: str = "menu:attack"
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for op in ops:
        icon = "👥" if op.op_type == OperationType.GROUP.value else "⚔️"
        builder.button(
            text=f"{icon} عملیات #{op.id} علیه {op.defender_tribe.name} (⚔️ {op.total_attack_power:,})",
            callback_data=f"op:view:{op.id}",
        )
    builder.adjust(1)
    builder.row(InlineKeyboardButton(text="🔙 بازگشت", callback_data=back_cb))
    return builder.as_markup()


def get_revival_keyboard(can_sign: bool) -> InlineKeyboardMarkup:
    rows = []
    if can_sign:
        rows.append(
            [
                InlineKeyboardButton(
                    text="✍️ امضا و مشارکت در احیای قبیله",
                    callback_data="revive:sign",
                )
            ]
        )
    rows.append([InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)