from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from db.models import Tribe, UserRole


def get_tribes_keyboard(tribes: list[Tribe]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for tribe in tribes:
        builder.button(
            text=f"🏰 {tribe.name}",
            callback_data=f"tribe_pick:{tribe.id}",
        )
    builder.adjust(2)
    return builder.as_markup()


def get_tribe_confirm_keyboard(tribe_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ تأیید و عضویت قطعی در قبیله",
                    callback_data=f"tribe_join:{tribe_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔙 بازگشت به فهرست قبایل",
                    callback_data="tribe_back",
                )
            ],
        ]
    )


def get_main_menu_keyboard(
    is_admin: bool = False,
    user_role: str = UserRole.MEMBER.value,
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text="🎟️ بتل‌پس ۳۰ روزه VIP (جوایز روزانه)",
                callback_data="menu:battlepass",
            )
        ],
        [
            InlineKeyboardButton(text="👤 پروفایل من", callback_data="menu:profile"),
            InlineKeyboardButton(text="🏰 قبیله من", callback_data="menu:tribe"),
        ],
        [
            InlineKeyboardButton(text="🏦 بانک و اقتصاد", callback_data="menu:economy"),
            InlineKeyboardButton(text="🛒 فروشگاه تسلیحات", callback_data="menu:market"),
        ],
        [
            InlineKeyboardButton(text="🏴‍☠️ بازار سیاه", callback_data="menu:black_market"),
            InlineKeyboardButton(text="🎉 رویدادهای زنده", callback_data="menu:events"),
        ],
        [
            InlineKeyboardButton(text="⚔️ حمله و جاسوسی", callback_data="menu:attack"),
            InlineKeyboardButton(text="🛡️ دفاع", callback_data="menu:defense"),
        ],
        [
            InlineKeyboardButton(text="🤝 اتحاد و دیپلماسی", callback_data="menu:diplomacy"),
            InlineKeyboardButton(text="📰 اخبار و رسانه", callback_data="menu:media"),
        ],
        [
            InlineKeyboardButton(text="🗺️ نقشه قلمرو", callback_data="menu:map"),
            InlineKeyboardButton(text="🏆 رتبه‌بندی و فصل‌ها", callback_data="menu:ranking"),
        ],
        [
            InlineKeyboardButton(text="🎯 مأموریت و استریک", callback_data="menu:missions"),
            InlineKeyboardButton(text="🛟 پشتیبانی", callback_data="menu:support"),
        ],
    ]

    if user_role == UserRole.COMMANDER.value:
        rows.append(
            [InlineKeyboardButton(text="👑 پنل فرمانده قبیله", callback_data="cmd:panel")]
        )
    elif user_role == UserRole.DEPUTY.value:
        rows.append(
            [InlineKeyboardButton(text="🎖 پنل معاون قبیله", callback_data="cmd:panel")]
        )

    if is_admin:
        rows.append(
            [InlineKeyboardButton(text="⚙️ پنل مدیریت", callback_data="menu:admin")]
        )

    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_back_to_main_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🏠 بازگشت به منوی اصلی", callback_data="menu:main")]
        ]
    )