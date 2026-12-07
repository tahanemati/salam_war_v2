from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from db.models import (
    REACTION_EMOJIS,
    STATEMENT_TYPE_LABELS,
    Statement,
    Tribe,
)


def get_media_hub_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✍️ صدور بیانیه رسمی جدید",
                    callback_data="med:new",
                )
            ],
            [
                InlineKeyboardButton(
                    text="📢 آرشیو بیانیه‌های رسمی",
                    callback_data="med:list:1:0",
                ),
                InlineKeyboardButton(
                    text="📰 اخبار زنده بازی",
                    callback_data="med:news",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🔍 فیلتر بیانیه‌ها بر اساس قبیله",
                    callback_data="med:filter_tribes",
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


def get_statement_types_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for code, label in STATEMENT_TYPE_LABELS.items():
        builder.button(text=label, callback_data=f"med:type:{code}")
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="❌ انصراف", callback_data="menu:media"))
    return builder.as_markup()


def get_statement_target_keyboard(
    tribes: list[Tribe], my_tribe_id: int
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🌍 خطاب به همه قبایل (عمومی)",
            callback_data="med:target:0",
        )
    )
    btns = [
        InlineKeyboardButton(text=f"🏰 {t.name}", callback_data=f"med:target:{t.id}")
        for t in tribes
        if t.id != my_tribe_id
    ]
    for i in range(0, len(btns), 2):
        builder.row(*btns[i : i + 2])
    builder.row(InlineKeyboardButton(text="❌ انصراف", callback_data="menu:media"))
    return builder.as_markup()


def get_statements_list_keyboard(
    items: list[Statement], page: int, total_pages: int, tribe_filter: int
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for s in items:
        t_lbl = STATEMENT_TYPE_LABELS.get(s.statement_type, "📰")
        short_icon = t_lbl.split(" ")[0]
        builder.button(
            text=f"{short_icon} #{s.id} | {s.tribe.name}",
            callback_data=f"med:view:{s.id}",
        )
    builder.adjust(1)

    nav: list[InlineKeyboardButton] = []
    if page > 1:
        nav.append(
            InlineKeyboardButton(
                text="⬅️ قبلی", callback_data=f"med:list:{page - 1}:{tribe_filter}"
            )
        )
    nav.append(InlineKeyboardButton(text=f"صفحه {page}/{total_pages}", callback_data="noop"))
    if page < total_pages:
        nav.append(
            InlineKeyboardButton(
                text="بعدی ➡️", callback_data=f"med:list:{page + 1}:{tribe_filter}"
            )
        )
    builder.row(*nav)
    builder.row(InlineKeyboardButton(text="🔙 بازگشت به رسانه", callback_data="menu:media"))
    return builder.as_markup()


def get_statement_detail_keyboard(
    statement_id: int, reaction_counts: dict[str, int], comments_count: int
) -> InlineKeyboardMarkup:
    react_row = [
        InlineKeyboardButton(
            text=f"{emoji} {reaction_counts.get(key, 0)}",
            callback_data=f"med:react:{statement_id}:{key}",
        )
        for key, emoji in REACTION_EMOJIS.items()
    ]
    return InlineKeyboardMarkup(
        inline_keyboard=[
            react_row,
            [
                InlineKeyboardButton(
                    text=f"💬 مشاهده نظرات ({comments_count})",
                    callback_data=f"med:comments:{statement_id}",
                ),
                InlineKeyboardButton(
                    text="✍️ ثبت نظر",
                    callback_data=f"med:comment_add:{statement_id}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🔙 آرشیو بیانیه‌ها",
                    callback_data="med:list:1:0",
                ),
                InlineKeyboardButton(
                    text="🏠 منوی اصلی",
                    callback_data="menu:main",
                ),
            ],
        ]
    )


def get_filter_tribes_keyboard(tribes: list[Tribe]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for t in tribes:
        builder.button(text=f"🏰 {t.name}", callback_data=f"med:list:1:{t.id}")
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="🔙 بازگشت به رسانه", callback_data="menu:media"))
    return builder.as_markup()