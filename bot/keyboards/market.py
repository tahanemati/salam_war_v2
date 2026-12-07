from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from db.models import (
    EquipmentCatalog,
    EquipmentCategory,
    EquipmentStatus,
    UserEquipment,
)


def get_market_hub_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🚀 موشک‌ها (تهاجمی)",
                    callback_data=f"mkt:cat:{EquipmentCategory.MISSILE.value}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="✈️ جنگنده‌ها (چندمنظوره)",
                    callback_data=f"mkt:cat:{EquipmentCategory.FIGHTER.value}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🛡️ پدافندها (دفاعی)",
                    callback_data=f"mkt:cat:{EquipmentCategory.DEFENSE.value}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🎒 انبار تسلیحات من (ارتقا و فروش)",
                    callback_data="inv:list:1",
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


def get_category_items_keyboard(items: list[EquipmentCatalog]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for item in items:
        builder.button(
            text=f"🔹 {item.name} | {item.buy_price:,} SC",
            callback_data=f"mkt:item:{item.id}",
        )
    builder.adjust(2)
    builder.row(
        InlineKeyboardButton(text="🎒 انبار من", callback_data="inv:list:1"),
        InlineKeyboardButton(text="🔙 دسته‌بندی‌ها", callback_data="menu:market"),
    )
    return builder.as_markup()


def get_item_buy_keyboard(item: EquipmentCatalog) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🛒 خرید ۱ عدد", callback_data=f"mkt:buy:{item.id}:1"
                ),
                InlineKeyboardButton(
                    text="🛒 خرید ۵ عدد", callback_data=f"mkt:buy:{item.id}:5"
                ),
                InlineKeyboardButton(
                    text="🛒 خرید ۱۰ عدد", callback_data=f"mkt:buy:{item.id}:10"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🎒 رفتن به انبار من", callback_data="inv:list:1"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔙 بازگشت به لیست",
                    callback_data=f"mkt:cat:{item.category}",
                )
            ],
        ]
    )


def get_inventory_list_keyboard(
    stacks: list[UserEquipment], page: int, total_pages: int
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    status_icon = {
        EquipmentStatus.FREE.value: "🟢",
        EquipmentStatus.DEFENSE.value: "🛡️",
        EquipmentStatus.IN_ATTACK.value: "⚔️",
    }
    for st in stacks:
        icon = status_icon.get(st.status, "🔹")
        builder.button(
            text=f"{icon} {st.catalog.name} (Lv.{st.level}) × {st.quantity}",
            callback_data=f"inv:item:{st.id}",
        )
    builder.adjust(1)

    nav_row: list[InlineKeyboardButton] = []
    if page > 1:
        nav_row.append(
            InlineKeyboardButton(text="⬅️ قبلی", callback_data=f"inv:list:{page - 1}")
        )
    nav_row.append(
        InlineKeyboardButton(text=f"صفحه {page}/{total_pages}", callback_data="noop")
    )
    if page < total_pages:
        nav_row.append(
            InlineKeyboardButton(text="بعدی ➡️", callback_data=f"inv:list:{page + 1}")
        )
    builder.row(*nav_row)

    builder.row(
        InlineKeyboardButton(text="🛒 فروشگاه تسلیحات", callback_data="menu:market"),
        InlineKeyboardButton(text="🏠 منوی اصلی", callback_data="menu:main"),
    )
    return builder.as_markup()


def get_inventory_item_keyboard(
    stack: UserEquipment, upgrade_cost: int | None
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []

    if stack.status == EquipmentStatus.FREE.value:
        if upgrade_cost is not None:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"⬆️ ارتقای ۱ عدد به سطح {stack.level + 1} ({upgrade_cost:,} SC)",
                        callback_data=f"inv:upg:{stack.id}",
                    )
                ]
            )
        sell_row = [
            InlineKeyboardButton(
                text="💸 فروش ۱ عدد", callback_data=f"inv:sell_ask:{stack.id}:one"
            )
        ]
        if stack.quantity > 1:
            sell_row.append(
                InlineKeyboardButton(
                    text=f"💸 فروش کل ({stack.quantity} عدد)",
                    callback_data=f"inv:sell_ask:{stack.id}:all",
                )
            )
        rows.append(sell_row)

    rows.append(
        [InlineKeyboardButton(text="🔙 بازگشت به انبار", callback_data="inv:list:1")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_sell_confirm_keyboard(stack_id: int, mode: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ تأیید فروش",
                    callback_data=f"inv:sell_do:{stack_id}:{mode}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ انصراف",
                    callback_data=f"inv:item:{stack_id}",
                )
            ],
        ]
    )