from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from db.models import BankDeposit, WorkbookPlan, WorkbookStake


def get_economy_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💳 خرید Salam Coin (کارت به کارت)",
                    callback_data="pay:menu",
                )
            ],
            [
                InlineKeyboardButton(
                    text="📚 کتاب‌کار سلام (Staking و سود خودکار)",
                    callback_data="wb:menu",
                )
            ],
            [
                InlineKeyboardButton(
                    text="⏱ دریافت درآمد ساعتی",
                    callback_data="eco:hourly",
                ),
                InlineKeyboardButton(
                    text="🏦 بانک و سپرده",
                    callback_data="bank:menu",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="📤 انتقال سکه",
                    callback_data="eco:transfer_start",
                ),
                InlineKeyboardButton(
                    text="🏰 کمک به خزانه قبیله",
                    callback_data="eco:treasury_start",
                ),
            ],
            [
                InlineKeyboardButton(
                    text="📜 تاریخچه تراکنش‌ها",
                    callback_data="eco:history:1",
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


def get_cancel_fsm_keyboard(back_cb: str = "menu:economy") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ انصراف", callback_data=back_cb)]
        ]
    )


def get_transfer_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ تأیید و ارسال سکه",
                    callback_data="eco:transfer_confirm",
                )
            ],
            [
                InlineKeyboardButton(
                    text="❌ لغو انتقال",
                    callback_data="menu:economy",
                )
            ],
        ]
    )


def get_bank_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="➕ سپرده ۷ روزه", callback_data="bank:new:7"
                ),
                InlineKeyboardButton(
                    text="➕ سپرده ۱۴ روزه", callback_data="bank:new:14"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="➕ سپرده ۳۰ روزه (بیشترین سود)", callback_data="bank:new:30"
                )
            ],
            [
                InlineKeyboardButton(
                    text="📂 سپرده‌های فعال من", callback_data="bank:my"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔙 بازگشت به اقتصاد", callback_data="menu:economy"
                )
            ],
        ]
    )


def get_bank_deposits_keyboard(deposits: list[BankDeposit]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for dep in deposits:
        builder.button(
            text=f"💵 برداشت سپرده #{dep.id} ({dep.principal:,} SC)",
            callback_data=f"bank:withdraw_ask:{dep.id}",
        )
    builder.button(text="🔙 بازگشت به بانک", callback_data="bank:menu")
    builder.adjust(1)
    return builder.as_markup()


def get_bank_withdraw_confirm_keyboard(deposit_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ بله، برداشت انجام شود",
                    callback_data=f"bank:withdraw_do:{deposit_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔙 انصراف",
                    callback_data="bank:my",
                )
            ],
        ]
    )


def get_workbook_menu_keyboard(plans: list[WorkbookPlan]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for p in plans:
        builder.button(
            text=f"📗 {p.title} — {p.price:,} SC",
            callback_data=f"wb:plan:{p.id}",
        )
    builder.button(text="📚 کتاب‌کارهای فعال من", callback_data="wb:my")
    builder.button(text="🔙 بازگشت به اقتصاد", callback_data="menu:economy")
    builder.adjust(1)
    return builder.as_markup()


def get_workbook_buy_confirm_keyboard(plan_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ خرید و فعال‌سازی کتاب‌کار",
                    callback_data=f"wb:buy:{plan_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔙 بازگشت به لیست کتاب‌کارها",
                    callback_data="wb:menu",
                )
            ],
        ]
    )


def get_my_workbooks_keyboard(stakes: list[WorkbookStake]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for st in stakes:
        builder.button(
            text=f"🔓 بازخرید #{st.id} ({st.plan.title})",
            callback_data=f"wb:unstake_ask:{st.id}",
        )
    builder.button(text="🔙 بازگشت به کتاب‌کار سلام", callback_data="wb:menu")
    builder.adjust(1)
    return builder.as_markup()


def get_workbook_unstake_confirm_keyboard(stake_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ تأیید بازخرید",
                    callback_data=f"wb:unstake_do:{stake_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔙 انصراف",
                    callback_data="wb:my",
                )
            ],
        ]
    )


def get_history_pagination_keyboard(page: int, total_pages: int) -> InlineKeyboardMarkup:
    nav_row: list[InlineKeyboardButton] = []
    if page > 1:
        nav_row.append(
            InlineKeyboardButton(text="⬅️ قبلی", callback_data=f"eco:history:{page - 1}")
        )
    nav_row.append(
        InlineKeyboardButton(text=f"صفحه {page}/{total_pages}", callback_data="noop")
    )
    if page < total_pages:
        nav_row.append(
            InlineKeyboardButton(text="بعدی ➡️", callback_data=f"eco:history:{page + 1}")
        )

    return InlineKeyboardMarkup(
        inline_keyboard=[
            nav_row,
            [InlineKeyboardButton(text="🔙 بازگشت به اقتصاد", callback_data="menu:economy")],
        ]
    )