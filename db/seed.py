from sqlalchemy import select

from db.models import (
    CoinPackage,
    EquipmentCatalog,
    EquipmentCategory,
    GameSetting,
    Mission,
    Territory,
    Tribe,
    WorkbookPlan,
)
from db.session import async_session_maker

INITIAL_TRIBES: list[tuple[str, str, str]] = [
    ("سلام تجریش", "آبی سلطنتی", "#1D4ED8"),
    ("سلام اسلام", "سبز یشمی", "#047857"),
    ("سلام یوسف‌آباد", "قرمز یاقوتی", "#DC2626"),
    ("سلام دیباجی", "نارنجی", "#EA580C"),
    ("سلام فرمانیه", "طلایی", "#D97706"),
    ("سلام نجم‌الثاقب", "بنفش تیره", "#6D28D9"),
    ("سلام نیک‌فرجام", "فیروزه‌ای", "#0891B2"),
    ("سلام زین‌الدین", "زرشکی", "#9F1239"),
    ("سلام البرز", "آبی یخی", "#0284C7"),
    ("سلام ونک", "خاکستری نقره‌ای", "#64748B"),
    ("سلام سبز", "سبز زمردی", "#16A34A"),
    ("سلام گلبانگ", "سرخابی", "#DB2777"),
    ("سلام ندای اندیشه", "نیلی", "#4338CA"),
    ("سلام صادقیه", "قهوه‌ای برنزی", "#B45309"),
    ("سلام رسالت", "زرد کهربایی", "#CA8A04"),
]

INITIAL_SETTINGS: list[tuple[str, str, str]] = [
    ("transfer_fee_percent", "2", "درصد کارمزد انتقال سکه بین بازیکنان"),
    ("transfer_min_amount", "50", "حداقل مبلغ انتقال سکه"),
    ("transfer_min_account_hours", "0", "حداقل سن اکانت (ساعت) برای مجوز انتقال سکه"),
    ("hourly_income_base", "150", "درآمد پایه ساعتی هر بازیکن"),
    ("hourly_income_per_workbook", "50", "پاداش ساعتی اضافه به ازای هر ۱۰۰۰ سکه سرمایه کتاب‌کار فعال"),
    ("hourly_workbook_bonus_cap", "1000", "حداکثر پاداش ساعتی ناشی از کتاب‌کارها"),
    ("bank_min_deposit", "500", "حداقل مبلغ سپرده‌گذاری بانکی"),
    ("bank_rate_7d", "3.0", "نرخ سود روزانه سپرده ۷ روزه (درصد)"),
    ("bank_rate_14d", "4.0", "نرخ سود روزانه سپرده ۱۴ روزه (درصد)"),
    ("bank_rate_30d", "5.0", "نرخ سود روزانه سپرده ۳۰ روزه (درصد)"),
    ("bank_early_penalty_percent", "15", "جریمه شکستن زودهنگام سپرده بانکی (درصد)"),
    ("workbook_early_penalty_percent", "20", "جریمه بازخرید زودهنگام کتاب‌کار سلام (درصد)"),
    ("upgrade_power_step_percent", "20", "درصد افزایش قدرت در هر سطح ارتقای تسلیحات"),
    ("upgrade_cost_multiplier", "0.45", "ضریب هزینه ارتقا نسبت به قیمت پایه"),
    ("group_op_duration_minutes", "30", "مدت زمان باز بودن لابی حمله گروهی (دقیقه)"),
    ("post_defeat_shield_minutes", "60", "مدت سپر ترمیم پس از شکست قبیله (دقیقه)"),
    ("normal_loot_percent", "15", "درصد غنیمت از خزانه دشمن در پیروزی عادی"),
    ("elimination_treasury_share_percent", "30", "درصد سهم خزانه فاتح در سقوط قبیله"),
    ("revival_cooldown_hours", "24", "دوره انتظار پیش از احیای قبیله سقوط‌کرده (ساعت)"),
    ("revival_min_votes", "5", "حداقل امضای اعضای قبیله برای احیا"),
    ("revival_cost_per_vote", "1000", "مشارکت سکه هر عضو برای امضای احیای قبیله"),
    ("nap_duration_days", "3", "مدت اعتبار پیمان عدم تعرض (روز)"),
    ("ceasefire_duration_hours", "24", "مدت اعتبار آتش‌بس موقت (ساعت)"),
    ("betrayal_ban_hours", "48", "محدودیت عقد اتحاد جدید پس از خیانت (ساعت)"),
    ("coalition_max_members", "5", "حداکثر تعداد قبایل در یک ائتلاف"),
    ("statement_cooldown_minutes", "15", "فاصله زمانی مجاز بین دو بیانیه هر قبیله (دقیقه)"),
    ("payment_card_number", "6037-9900-0000-0000", "شماره کارت بانکی برای واریز کارت به کارت"),
    ("payment_card_owner", "نام صاحب حساب", "نام و نام خانوادگی صاحب کارت بانکی"),
    ("payment_card_bank", "بانک ملی", "نام بانک صادرکننده کارت"),
    ("force_join_channels", "0", "کانال‌های عضویت اجباری (مثال: @ch1,@ch2 یا 0 برای غیرفعال)"),
    # تنظیمات جدید ورژن ۲
    ("battlepass_coin_price", "25000", "قیمت خرید بتل‌پس ۳۰ روزه با سکه بازی (0 = فقط کارت‌به‌کارت)"),
    ("battlepass_duration_days", "30", "مدت اعتبار بتل‌پس (روز)"),
    ("battlepass_hourly_bonus_percent", "20", "درصد افزایش درآمد ساعتی برای دارندگان بتل‌پس"),
    ("battlepass_xp_bonus_percent", "25", "درصد افزایش XP برای دارندگان بتل‌پس"),
    ("referral_reward_inviter", "800", "پاداش سکه برای دعوت‌کننده بازیکن جدید"),
    ("referral_reward_invitee", "500", "پاداش سکه اضافی برای بازیکن دعوت‌شده"),
    ("tribe_repair_cost_per_10hp", "50", "هزینه خزانه قبیله برای تعمیر هر ۱۰ واحد HP"),
    ("tribe_emergency_shield_cost", "4000", "هزینه خزانه قبیله برای سپر اضطراری"),
    ("tribe_emergency_shield_hours", "2", "مدت سپر اضطراری خریداری‌شده از خزانه (ساعت)"),
    ("tribe_emergency_shield_cooldown_hours", "24", "کول‌داون خرید مجدد سپر اضطراری (ساعت)"),
    ("spy_cost_coins", "750", "هزینه هر عملیات جاسوسی برای مشاهده جزئیات دقیق دشمن"),
    ("spy_detect_chance_percent", "25", "احتمال لو رفتن عملیات جاسوسی به فرمانده دشمن (درصد)"),
    ("black_market_fee_percent", "5", "کارمزد فروش تجهیزات بازیکنان در بازار سیاه (درصد)"),
    ("territory_capture_protect_hours", "24", "مدت محافظت منطقه پس از تصرف در نبرد (ساعت)"),
]

INITIAL_WORKBOOKS: list[dict] = [
    {"code": "basic", "title": "کتاب‌کار پایه سلام", "price": 1000, "lock_days": 7, "daily_profit": 40, "instant_tribe_score": 10, "daily_tribe_score": 2},
    {"code": "advanced", "title": "کتاب‌کار پیشرفته سلام", "price": 5000, "lock_days": 14, "daily_profit": 275, "instant_tribe_score": 60, "daily_tribe_score": 12},
    {"code": "olympiad", "title": "کتاب‌کار المپیاد سلام", "price": 15000, "lock_days": 30, "daily_profit": 1050, "instant_tribe_score": 200, "daily_tribe_score": 40},
]

INITIAL_EQUIPMENT: list[dict] = [
    {"code": "shahab_1", "name": "شهاب ۱", "category": EquipmentCategory.MISSILE.value, "tier": 1, "buy_price": 500, "resale_price": 300, "base_attack": 30, "base_defense": 0},
    {"code": "azarakhsh", "name": "آذرخش", "category": EquipmentCategory.MISSILE.value, "tier": 1, "buy_price": 800, "resale_price": 480, "base_attack": 50, "base_defense": 0},
    {"code": "shahab_2", "name": "شهاب ۲", "category": EquipmentCategory.MISSILE.value, "tier": 2, "buy_price": 1500, "resale_price": 900, "base_attack": 95, "base_defense": 0},
    {"code": "shahab_3", "name": "شهاب ۳", "category": EquipmentCategory.MISSILE.value, "tier": 2, "buy_price": 3000, "resale_price": 1800, "base_attack": 200, "base_defense": 0},
    {"code": "rastakhiz", "name": "رستاخیز", "category": EquipmentCategory.MISSILE.value, "tier": 3, "buy_price": 5500, "resale_price": 3300, "base_attack": 380, "base_defense": 0},
    {"code": "sejjil", "name": "سجیل", "category": EquipmentCategory.MISSILE.value, "tier": 3, "buy_price": 8500, "resale_price": 5100, "base_attack": 600, "base_defense": 0},
    {"code": "tomahawk", "name": "تاماهاک", "category": EquipmentCategory.MISSILE.value, "tier": 4, "buy_price": 12000, "resale_price": 7200, "base_attack": 880, "base_defense": 0},
    {"code": "khorramshahr", "name": "خرمشهر", "category": EquipmentCategory.MISSILE.value, "tier": 4, "buy_price": 18000, "resale_price": 10800, "base_attack": 1350, "base_defense": 0},
    {"code": "fattah", "name": "فتاح", "category": EquipmentCategory.MISSILE.value, "tier": 5, "buy_price": 30000, "resale_price": 18000, "base_attack": 2400, "base_defense": 0},
    {"code": "f_14", "name": "F-14", "category": EquipmentCategory.FIGHTER.value, "tier": 1, "buy_price": 4000, "resale_price": 2400, "base_attack": 200, "base_defense": 150},
    {"code": "f_16", "name": "F-16", "category": EquipmentCategory.FIGHTER.value, "tier": 2, "buy_price": 6500, "resale_price": 3900, "base_attack": 350, "base_defense": 200},
    {"code": "f_15", "name": "F-15", "category": EquipmentCategory.FIGHTER.value, "tier": 2, "buy_price": 9000, "resale_price": 5400, "base_attack": 500, "base_defense": 280},
    {"code": "su_37", "name": "SU-37", "category": EquipmentCategory.FIGHTER.value, "tier": 3, "buy_price": 13500, "resale_price": 8100, "base_attack": 780, "base_defense": 420},
    {"code": "f_35", "name": "F-35", "category": EquipmentCategory.FIGHTER.value, "tier": 4, "buy_price": 22000, "resale_price": 13200, "base_attack": 1300, "base_defense": 700},
    {"code": "su_57", "name": "SU-57", "category": EquipmentCategory.FIGHTER.value, "tier": 4, "buy_price": 26000, "resale_price": 15600, "base_attack": 1550, "base_defense": 850},
    {"code": "f_22", "name": "F-22", "category": EquipmentCategory.FIGHTER.value, "tier": 5, "buy_price": 35000, "resale_price": 21000, "base_attack": 2100, "base_defense": 1150},
    {"code": "aa_gun", "name": "ضدهوایی", "category": EquipmentCategory.DEFENSE.value, "tier": 1, "buy_price": 600, "resale_price": 360, "base_attack": 0, "base_defense": 40},
    {"code": "iron_dome", "name": "گنبد آهنین", "category": EquipmentCategory.DEFENSE.value, "tier": 2, "buy_price": 2500, "resale_price": 1500, "base_attack": 0, "base_defense": 180},
    {"code": "patriot", "name": "پاتریوت", "category": EquipmentCategory.DEFENSE.value, "tier": 2, "buy_price": 4500, "resale_price": 2700, "base_attack": 0, "base_defense": 340},
    {"code": "s_300", "name": "S-300", "category": EquipmentCategory.DEFENSE.value, "tier": 3, "buy_price": 7000, "resale_price": 4200, "base_attack": 0, "base_defense": 540},
    {"code": "bavar_373", "name": "باور-۳۷۳", "category": EquipmentCategory.DEFENSE.value, "tier": 3, "buy_price": 10000, "resale_price": 6000, "base_attack": 0, "base_defense": 800},
    {"code": "s_400", "name": "S-400", "category": EquipmentCategory.DEFENSE.value, "tier": 4, "buy_price": 16000, "resale_price": 9600, "base_attack": 0, "base_defense": 1300},
    {"code": "golden_dome", "name": "گنبد طلایی", "category": EquipmentCategory.DEFENSE.value, "tier": 4, "buy_price": 24000, "resale_price": 14400, "base_attack": 0, "base_defense": 2000},
    {"code": "s_500", "name": "S-500", "category": EquipmentCategory.DEFENSE.value, "tier": 5, "buy_price": 38000, "resale_price": 22800, "base_attack": 0, "base_defense": 3300},
]

NEUTRAL_TERRITORIES: list[tuple[str, str, int, int, str, int, int]] = [
    ("N01", "تنگه استراتژیک شمال", 180, 320, "+۵٪ درآمد", 40, 2500),
    ("N02", "پایگاه رادار البرز", 340, 290, "+۵٪ دفاع", 45, 3000),
    ("N03", "میدان نفتی مرکزی", 500, 310, "+۸٪ درآمد", 60, 4500),
    ("N04", "ارتفاعات شرقی", 660, 290, "+۵٪ حمله", 45, 3000),
    ("N05", "بندر تجاری شرق", 820, 320, "+۶٪ درآمد", 50, 3500),
    ("N06", "سیلوی موشکی غرب", 180, 470, "+۸٪ حمله", 60, 4500),
    ("N07", "دژ آهنین میانی", 360, 460, "+۸٪ دفاع", 60, 4500),
    ("N08", "پایتخت طلایی سلام", 500, 460, "+۱۰٪ کل امتیاز", 100, 8000),
    ("N09", "فرودگاه تاکتیکی", 640, 460, "+۷٪ حمله", 55, 4000),
    ("N10", "معادن الماس شرق", 820, 470, "+۷٪ درآمد", 55, 4000),
    ("N11", "گذرگاه جنوب غرب", 220, 610, "+۵٪ دفاع", 40, 2500),
    ("N12", "پالایشگاه جنوب", 390, 610, "+۶٪ درآمد", 50, 3500),
    ("N13", "مرکز فرماندهی مشترک", 560, 610, "+۷٪ دفاع", 55, 4000),
    ("N14", "سکوهای پرتاب جنوب", 730, 610, "+۷٪ حمله", 55, 4000),
    ("N15", "جزیره آزاد استراتژیک", 900, 610, "+۸٪ درآمد", 65, 5000),
]

INITIAL_MISSIONS: list[dict] = [
    {"code": "daily_checkin", "title": "حضور روزانه در میدان", "description": "ورود روزانه به ربات و ثبت حضور", "reward_coins": 250, "reward_tribe_score": 3},
    {"code": "daily_hourly", "title": "دریافت حقوق ساعتی", "description": "حداقل یک‌بار امروز درآمد ساعتی خود را دریافت کنید", "reward_coins": 300, "reward_tribe_score": 5},
    {"code": "daily_treasury", "title": "حمایت از خزانه قبیله", "description": "امروز به خزانه قبیله خود کمک مالی واریز کنید", "reward_coins": 400, "reward_tribe_score": 8},
    {"code": "daily_market", "title": "تجهیز زرادخانه", "description": "امروز حداقل یک تجهیز نظامی خریداری یا ارتقا دهید", "reward_coins": 500, "reward_tribe_score": 10},
    {"code": "daily_media", "title": "فعالیت رسانه‌ای", "description": "امروز یک واکنش، نظر یا بیانیه در بخش رسانه ثبت کنید", "reward_coins": 300, "reward_tribe_score": 5},
]

INITIAL_COIN_PACKAGES: list[dict] = [
    {"code": "pack_2k", "title": "بسته برنزی — ۲,۰۰۰ سکه", "coins_amount": 2000, "price_toman": 20000, "item_type": "coins"},
    {"code": "pack_5k", "title": "بسته نقره‌ای — ۵,۰۰۰ سکه", "coins_amount": 5000, "price_toman": 45000, "item_type": "coins"},
    {"code": "pack_12k", "title": "بسته طلایی — ۱۲,۰۰۰ سکه", "coins_amount": 12000, "price_toman": 95000, "item_type": "coins"},
    {"code": "pack_30k", "title": "بسته فرماندهی — ۳۰,۰۰۰ سکه", "coins_amount": 30000, "price_toman": 220000, "item_type": "coins"},
    {"code": "battlepass_30d", "title": "🎟️ بتل‌پس طلایی ۳۰ روزه (VIP + ۳۰ جایزه)", "coins_amount": 0, "price_toman": 75000, "item_type": "battlepass"},
]


async def seed_all() -> None:
    async with async_session_maker() as session:
        existing_tribes = set((await session.execute(select(Tribe.name))).scalars().all())
        for name, color_name, color_hex in INITIAL_TRIBES:
            if name not in existing_tribes:
                session.add(Tribe(name=name, color_name=color_name, color_hex=color_hex))
        await session.flush()

        existing_settings = set(
            (await session.execute(select(GameSetting.key))).scalars().all()
        )
        for key, value, desc in INITIAL_SETTINGS:
            if key not in existing_settings:
                session.add(GameSetting(key=key, value=value, description=desc))

        existing_plans = set(
            (await session.execute(select(WorkbookPlan.code))).scalars().all()
        )
        for item in INITIAL_WORKBOOKS:
            if item["code"] not in existing_plans:
                session.add(WorkbookPlan(**item))

        existing_equip = set(
            (await session.execute(select(EquipmentCatalog.code))).scalars().all()
        )
        for eq in INITIAL_EQUIPMENT:
            if eq["code"] not in existing_equip:
                session.add(EquipmentCatalog(**eq))

        existing_terr = set((await session.execute(select(Territory.code))).scalars().all())
        tribes_ordered = list(
            (await session.execute(select(Tribe).order_by(Tribe.id))).scalars().all()
        )
        capital_coords = [
            (130, 120), (310, 120), (500, 120), (690, 120), (870, 120),
            (100, 220), (290, 220), (500, 210), (710, 220), (900, 220),
            (130, 700), (310, 700), (500, 700), (690, 700), (870, 700),
        ]
        for idx, tribe in enumerate(tribes_ordered):
            code = f"C{idx + 1:02d}"
            if code not in existing_terr:
                cx, cy = capital_coords[idx % len(capital_coords)]
                session.add(
                    Territory(
                        code=code,
                        name=f"پایگاه مرکزی {tribe.name}",
                        x=cx,
                        y=cy,
                        is_capital=True,
                        home_tribe_id=tribe.id,
                        owner_tribe_id=tribe.id,
                        bonus_label="پایگاه اصلی قبیله",
                        score_value=80,
                        claim_cost=0,
                    )
                )

        for code, name, x, y, bonus, score_v, cost in NEUTRAL_TERRITORIES:
            if code not in existing_terr:
                session.add(
                    Territory(
                        code=code,
                        name=name,
                        x=x,
                        y=y,
                        is_capital=False,
                        home_tribe_id=None,
                        owner_tribe_id=None,
                        bonus_label=bonus,
                        score_value=score_v,
                        claim_cost=cost,
                    )
                )

        existing_missions = set(
            (await session.execute(select(Mission.code))).scalars().all()
        )
        for m in INITIAL_MISSIONS:
            if m["code"] not in existing_missions:
                session.add(Mission(**m))

        existing_packs = set(
            (await session.execute(select(CoinPackage.code))).scalars().all()
        )
        for pk in INITIAL_COIN_PACKAGES:
            if pk["code"] not in existing_packs:
                session.add(CoinPackage(**pk))

        await session.commit()