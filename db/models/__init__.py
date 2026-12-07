from datetime import datetime
from enum import Enum

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.session import Base


class TribeStatus(str, Enum):
    ACTIVE = "active"
    ELIMINATED = "eliminated"


class UserRole(str, Enum):
    MEMBER = "member"
    DEPUTY = "deputy"
    COMMANDER = "commander"


class TxType(str, Enum):
    START_BONUS = "start_bonus"
    HOURLY_INCOME = "hourly_income"
    TRANSFER_OUT = "transfer_out"
    TRANSFER_IN = "transfer_in"
    TREASURY_DONATE = "treasury_donate"
    BANK_DEPOSIT = "bank_deposit"
    BANK_PROFIT = "bank_profit"
    BANK_WITHDRAW = "bank_withdraw"
    WORKBOOK_BUY = "workbook_buy"
    WORKBOOK_PROFIT = "workbook_profit"
    WORKBOOK_UNSTAKE = "workbook_unstake"
    EQUIP_BUY = "equip_buy"
    EQUIP_SELL = "equip_sell"
    EQUIP_UPGRADE = "equip_upgrade"
    WAR_LOOT = "war_loot"
    WAR_DEFENSE_REWARD = "war_defense_reward"
    TRIBE_REVIVAL = "tribe_revival"
    MISSION_REWARD = "mission_reward"
    TERRITORY_CLAIM = "territory_claim"
    COIN_PURCHASE = "coin_purchase"
    ADMIN_ADJUST = "admin_adjust"
    # ورژن ۲
    BATTLEPASS_BUY = "battlepass_buy"
    BATTLEPASS_REWARD = "battlepass_reward"
    STREAK_REWARD = "streak_reward"
    REFERRAL_REWARD = "referral_reward"
    TRIBE_REPAIR = "tribe_repair"
    TRIBE_SHIELD = "tribe_shield"
    TRIBE_UPGRADE = "tribe_upgrade"
    SHARED_EQUIP_BUY = "shared_equip_buy"
    SPY_COST = "spy_cost"
    BLACK_MARKET_BUY = "black_market_buy"
    BLACK_MARKET_SELL = "black_market_sell"
    EVENT_REWARD = "event_reward"


class StakeStatus(str, Enum):
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class EquipmentCategory(str, Enum):
    MISSILE = "missile"
    FIGHTER = "fighter"
    DEFENSE = "defense"


class EquipmentStatus(str, Enum):
    FREE = "free"
    DEFENSE = "defense"
    IN_ATTACK = "in_attack"


class OperationType(str, Enum):
    SOLO = "solo"
    GROUP = "group"


class OperationStatus(str, Enum):
    STAGING = "staging"
    RECRUITING = "recruiting"
    RESOLVED = "resolved"
    CANCELLED = "cancelled"


class ParticipantStatus(str, Enum):
    JOINED = "joined"
    REJECTED = "rejected"


class RelationType(str, Enum):
    ALLIANCE = "alliance"
    NAP = "nap"
    CEASEFIRE = "ceasefire"
    PEACE = "peace"


class RelationStatus(str, Enum):
    PENDING = "pending"
    ACTIVE = "active"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    BETRAYED = "betrayed"
    EXPIRED = "expired"


class StatementType(str, Enum):
    POLITICAL = "political"
    MILITARY = "military"
    WAR_DECLARATION = "war_declaration"
    VICTORY = "victory"
    PEACE_REQUEST = "peace_request"
    ALLIANCE_REQUEST = "alliance_request"
    POLITICAL_THREAT = "political_threat"
    OFFICIAL_PROTEST = "official_protest"
    ALERT = "alert"
    PUBLIC_NOTICE = "public_notice"


class OrderStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


ROLE_LABELS: dict[str, str] = {
    UserRole.MEMBER.value: "سرباز رسمی",
    UserRole.DEPUTY.value: "معاون / سخنگو",
    UserRole.COMMANDER.value: "فرمانده قبیله",
}

CATEGORY_LABELS: dict[str, str] = {
    EquipmentCategory.MISSILE.value: "🚀 موشک‌ها",
    EquipmentCategory.FIGHTER.value: "✈️ جنگنده‌ها",
    EquipmentCategory.DEFENSE.value: "🛡️ پدافندها",
}

EQUIP_STATUS_LABELS: dict[str, str] = {
    EquipmentStatus.FREE.value: "🟢 آزاد در انبار",
    EquipmentStatus.DEFENSE.value: "🛡️ مستقر در دفاع قبیله",
    EquipmentStatus.IN_ATTACK.value: "⚔️ قفل‌شده در عملیات",
}

RELATION_LABELS: dict[str, str] = {
    RelationType.ALLIANCE.value: "🤝 اتحاد رسمی",
    RelationType.NAP.value: "🛡️ پیمان عدم تعرض (NAP)",
    RelationType.CEASEFIRE.value: "🏳️ آتش‌بس موقت",
    RelationType.PEACE.value: "🕊️ پیمان صلح",
}

STATEMENT_TYPE_LABELS: dict[str, str] = {
    StatementType.POLITICAL.value: "🏛️ بیانیه سیاسی",
    StatementType.MILITARY.value: "🎖️ بیانیه نظامی",
    StatementType.WAR_DECLARATION.value: "⚔️ اعلام جنگ",
    StatementType.VICTORY.value: "🏆 اعلام پیروزی",
    StatementType.PEACE_REQUEST.value: "🕊️ درخواست صلح",
    StatementType.ALLIANCE_REQUEST.value: "🤝 درخواست اتحاد",
    StatementType.POLITICAL_THREAT.value: "⚠️ تهدید سیاسی",
    StatementType.OFFICIAL_PROTEST.value: "📢 اعتراض رسمی",
    StatementType.ALERT.value: "🚨 اعلام آماده‌باش",
    StatementType.PUBLIC_NOTICE.value: "📰 اطلاعیه عمومی",
}

REACTION_EMOJIS: dict[str, str] = {
    "fire": "🔥",
    "like": "👍",
    "dislike": "👎",
    "war": "⚔️",
    "peace": "🕊️",
}

TX_TYPE_LABELS: dict[str, str] = {
    TxType.START_BONUS.value: "🎁 هدیه شروع",
    TxType.HOURLY_INCOME.value: "⏱ درآمد ساعتی",
    TxType.TRANSFER_OUT.value: "📤 انتقال ارسالی",
    TxType.TRANSFER_IN.value: "📥 انتقال دریافتی",
    TxType.TREASURY_DONATE.value: "🏰 واریز به خزانه قبیله",
    TxType.BANK_DEPOSIT.value: "🏦 سپرده‌گذاری بانکی",
    TxType.BANK_PROFIT.value: "💹 سود خودکار بانک",
    TxType.BANK_WITHDRAW.value: "💵 برداشت سپرده بانکی",
    TxType.WORKBOOK_BUY.value: "📚 خرید کتاب‌کار سلام",
    TxType.WORKBOOK_PROFIT.value: "📈 سود کتاب‌کار سلام",
    TxType.WORKBOOK_UNSTAKE.value: "🔓 بازخرید کتاب‌کار سلام",
    TxType.EQUIP_BUY.value: "🛒 خرید تسلیحات",
    TxType.EQUIP_SELL.value: "💸 فروش تسلیحات",
    TxType.EQUIP_UPGRADE.value: "⬆️ ارتقای تسلیحات",
    TxType.WAR_LOOT.value: "🏆 غنیمت جنگی",
    TxType.WAR_DEFENSE_REWARD.value: "🛡️ پاداش دفاع موفق",
    TxType.TRIBE_REVIVAL.value: "🔥 هزینه احیای قبیله",
    TxType.MISSION_REWARD.value: "🎯 پاداش مأموریت روزانه",
    TxType.TERRITORY_CLAIM.value: "🗺️ تصرف منطقه بی‌طرف",
    TxType.COIN_PURCHASE.value: "💳 خرید سکه (کارت به کارت)",
    TxType.ADMIN_ADJUST.value: "⚙️ تراکنش مدیریت",
    TxType.BATTLEPASS_BUY.value: "🎟️ خرید بتل‌پس ۳۰ روزه",
    TxType.BATTLEPASS_REWARD.value: "🎁 جایزه بتل‌پس",
    TxType.STREAK_REWARD.value: "🔥 پاداش حضور متوالی",
    TxType.REFERRAL_REWARD.value: "🤝 پاداش دعوت بازیکن",
    TxType.TRIBE_REPAIR.value: "🔧 تعمیر پایگاه قبیله",
    TxType.TRIBE_SHIELD.value: "🔰 سپر اضطراری قبیله",
    TxType.TRIBE_UPGRADE.value: "🔬 ارتقای فناوری قبیله",
    TxType.SHARED_EQUIP_BUY.value: "🏛️ خرید تجهیز مشترک قبیله",
    TxType.SPY_COST.value: "🕵️ هزینه عملیات جاسوسی",
    TxType.BLACK_MARKET_BUY.value: "🏴‍☠️ خرید از بازار سیاه",
    TxType.BLACK_MARKET_SELL.value: "🏴‍☠️ فروش در بازار سیاه",
    TxType.EVENT_REWARD.value: "🎉 جایزه رویداد زنده",
}


class GameSetting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)


class Tribe(Base):
    __tablename__ = "tribes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    color_name: Mapped[str] = mapped_column(String(50), nullable=False)
    color_hex: Mapped[str] = mapped_column(String(7), nullable=False)

    treasury: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    base_hp: Mapped[int] = mapped_column(Integer, default=1000, nullable=False)
    max_hp: Mapped[int] = mapped_column(Integer, default=1000, nullable=False)

    attack_power: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    defense_power: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)

    wins: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    losses: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_score: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)

    status: Mapped[str] = mapped_column(
        String(20), default=TribeStatus.ACTIVE.value, nullable=False
    )
    is_neutral: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    betrayal_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    alliance_ban_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    media_muted_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    shield_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    eliminated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    conquered_by_tribe_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # فیلدهای ورژن ۲
    pinned_order: Mapped[str] = mapped_column(Text, default="", nullable=False)
    last_ping_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_emergency_shield_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    members: Mapped[list["User"]] = relationship("User", back_populates="tribe")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(
        BigInteger, unique=True, index=True, nullable=False
    )
    username: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)

    tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    role: Mapped[str] = mapped_column(
        String(20), default=UserRole.MEMBER.value, nullable=False
    )

    salam_coin: Mapped[int] = mapped_column(BigInteger, default=1000, nullable=False)
    personal_attack: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    personal_defense: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)

    operations_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    wins: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    losses: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    is_banned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_hourly_claim_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # فیلدهای ورژن ۲ (درجه نظامی، استریک، رفرال، بتل‌پس و مدال)
    xp: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    streak_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_streak_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    referred_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    bp_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    bp_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    bp_cycle_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    medal_badge: Mapped[str] = mapped_column(String(30), default="", nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_active_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    tribe: Mapped["Tribe"] = relationship("Tribe", back_populates="members")


class Transaction(Base):
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    idempotency_key: Mapped[str] = mapped_column(
        String(120), unique=True, index=True, nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    counterparty_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True
    )
    tribe_id: Mapped[int | None] = mapped_column(
        ForeignKey("tribes.id"), nullable=True
    )
    tx_type: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fee: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    balance_after: Mapped[int] = mapped_column(BigInteger, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )


class BankDeposit(Base):
    __tablename__ = "bank_deposits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    principal: Mapped[int] = mapped_column(BigInteger, nullable=False)
    daily_rate_percent: Mapped[float] = mapped_column(Float, nullable=False)
    lock_days: Mapped[int] = mapped_column(Integer, nullable=False)
    total_profit_paid: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    last_payout_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    matures_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(20), default=StakeStatus.ACTIVE.value, index=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class WorkbookPlan(Base):
    __tablename__ = "workbook_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    lock_days: Mapped[int] = mapped_column(Integer, nullable=False)
    daily_profit: Mapped[int] = mapped_column(BigInteger, nullable=False)
    instant_tribe_score: Mapped[int] = mapped_column(Integer, nullable=False)
    daily_tribe_score: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class WorkbookStake(Base):
    __tablename__ = "workbook_stakes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    plan_id: Mapped[int] = mapped_column(
        ForeignKey("workbook_plans.id"), nullable=False
    )
    principal: Mapped[int] = mapped_column(BigInteger, nullable=False)
    daily_profit: Mapped[int] = mapped_column(BigInteger, nullable=False)
    daily_tribe_score: Mapped[int] = mapped_column(Integer, nullable=False)
    total_profit_paid: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    last_payout_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    matures_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(20), default=StakeStatus.ACTIVE.value, index=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    plan: Mapped["WorkbookPlan"] = relationship("WorkbookPlan")


class EquipmentCatalog(Base):
    __tablename__ = "equipment_catalog"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    tier: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    buy_price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    resale_price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    base_attack: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    base_defense: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_level: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class UserEquipment(Base):
    __tablename__ = "user_equipment"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=True
    )
    tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    is_shared: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    catalog_id: Mapped[int] = mapped_column(
        ForeignKey("equipment_catalog.id"), index=True, nullable=False
    )
    level: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=EquipmentStatus.FREE.value, index=True, nullable=False
    )
    operation_id: Mapped[int | None] = mapped_column(
        ForeignKey("operations.id"), index=True, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    catalog: Mapped["EquipmentCatalog"] = relationship("EquipmentCatalog")


class Operation(Base):
    __tablename__ = "operations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    op_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=OperationStatus.STAGING.value, index=True, nullable=False
    )
    creator_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    attacker_tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    defender_tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    total_attack_power: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_defense_power: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    hp_damage: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    loot_amount: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    winner_tribe_id: Mapped[int | None] = mapped_column(
        ForeignKey("tribes.id"), nullable=True
    )
    caused_elimination: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    target_territory_id: Mapped[int | None] = mapped_column(
        ForeignKey("territories.id"), nullable=True
    )
    report_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    launch_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True, nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    creator: Mapped["User"] = relationship("User", foreign_keys=[creator_user_id])
    attacker_tribe: Mapped["Tribe"] = relationship(
        "Tribe", foreign_keys=[attacker_tribe_id]
    )
    defender_tribe: Mapped["Tribe"] = relationship(
        "Tribe", foreign_keys=[defender_tribe_id]
    )
    target_territory: Mapped["Territory | None"] = relationship(
        "Territory", foreign_keys=[target_territory_id]
    )
    participants: Mapped[list["OperationParticipant"]] = relationship(
        "OperationParticipant", back_populates="operation", cascade="all, delete-orphan"
    )


class OperationParticipant(Base):
    __tablename__ = "operation_participants"
    __table_args__ = (
        UniqueConstraint("operation_id", "user_id", name="uq_op_participant"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_id: Mapped[int] = mapped_column(
        ForeignKey("operations.id"), index=True, nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    tribe_id: Mapped[int] = mapped_column(ForeignKey("tribes.id"), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=ParticipantStatus.JOINED.value, nullable=False
    )
    attack_power: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    loot_earned: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    operation: Mapped["Operation"] = relationship(
        "Operation", back_populates="participants"
    )
    user: Mapped["User"] = relationship("User")


class OperationSnapshot(Base):
    __tablename__ = "operation_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operation_id: Mapped[int] = mapped_column(
        ForeignKey("operations.id"), unique=True, index=True, nullable=False
    )
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    rolled_back: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class TribeRevivalVote(Base):
    __tablename__ = "tribe_revival_votes"
    __table_args__ = (
        UniqueConstraint("tribe_id", "user_id", name="uq_tribe_revival_vote"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    contributed_coins: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DiplomacyRelation(Base):
    __tablename__ = "diplomacy_relations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tribe_a_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    tribe_b_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    initiator_tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), nullable=False
    )
    target_tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), nullable=False
    )
    rel_type: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=RelationStatus.PENDING.value, index=True, nullable=False
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    initiator_tribe: Mapped["Tribe"] = relationship(
        "Tribe", foreign_keys=[initiator_tribe_id]
    )
    target_tribe: Mapped["Tribe"] = relationship(
        "Tribe", foreign_keys=[target_tribe_id]
    )


class DiplomacyHistory(Base):
    __tablename__ = "diplomacy_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    target_tribe_id: Mapped[int | None] = mapped_column(
        ForeignKey("tribes.id"), nullable=True
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    is_betrayal: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )


class Coalition(Base):
    __tablename__ = "coalitions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    leader_tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    leader_tribe: Mapped["Tribe"] = relationship("Tribe")
    members: Mapped[list["CoalitionMember"]] = relationship(
        "CoalitionMember", back_populates="coalition", cascade="all, delete-orphan"
    )


class CoalitionMember(Base):
    __tablename__ = "coalition_members"
    __table_args__ = (
        UniqueConstraint("coalition_id", "tribe_id", name="uq_coalition_tribe"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    coalition_id: Mapped[int] = mapped_column(
        ForeignKey("coalitions.id"), index=True, nullable=False
    )
    tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(20), default=RelationStatus.PENDING.value, nullable=False
    )
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    coalition: Mapped["Coalition"] = relationship("Coalition", back_populates="members")
    tribe: Mapped["Tribe"] = relationship("Tribe")


class Statement(Base):
    __tablename__ = "statements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    author_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    target_tribe_id: Mapped[int | None] = mapped_column(
        ForeignKey("tribes.id"), nullable=True
    )
    statement_type: Mapped[str] = mapped_column(String(30), index=True, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    channel_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )

    tribe: Mapped["Tribe"] = relationship("Tribe", foreign_keys=[tribe_id])
    target_tribe: Mapped["Tribe | None"] = relationship(
        "Tribe", foreign_keys=[target_tribe_id]
    )
    author: Mapped["User"] = relationship("User")


class StatementReaction(Base):
    __tablename__ = "statement_reactions"
    __table_args__ = (
        UniqueConstraint("statement_id", "user_id", name="uq_stmt_user_reaction"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    statement_id: Mapped[int] = mapped_column(
        ForeignKey("statements.id"), index=True, nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    reaction: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class StatementComment(Base):
    __tablename__ = "statement_comments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    statement_id: Mapped[int] = mapped_column(
        ForeignKey("statements.id"), index=True, nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped["User"] = relationship("User")


class NewsEvent(Base):
    __tablename__ = "news_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    category: Mapped[str] = mapped_column(String(30), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    published_to_channel: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )


class Territory(Base):
    __tablename__ = "territories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    x: Mapped[int] = mapped_column(Integer, nullable=False)
    y: Mapped[int] = mapped_column(Integer, nullable=False)

    is_capital: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    home_tribe_id: Mapped[int | None] = mapped_column(
        ForeignKey("tribes.id"), nullable=True
    )
    owner_tribe_id: Mapped[int | None] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=True
    )
    is_contested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    bonus_label: Mapped[str] = mapped_column(String(80), default="+۵٪ درآمد", nullable=False)
    score_value: Mapped[int] = mapped_column(Integer, default=40, nullable=False)
    claim_cost: Mapped[int] = mapped_column(BigInteger, default=3000, nullable=False)
    protected_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    owner_tribe: Mapped["Tribe | None"] = relationship(
        "Tribe", foreign_keys=[owner_tribe_id]
    )


class Mission(Base):
    __tablename__ = "missions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    reward_coins: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reward_tribe_score: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class UserMission(Base):
    __tablename__ = "user_missions"
    __table_args__ = (
        UniqueConstraint("user_id", "mission_id", "mission_date", name="uq_user_daily_mission"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    mission_id: Mapped[int] = mapped_column(
        ForeignKey("missions.id"), nullable=False
    )
    mission_date: Mapped[str] = mapped_column(String(10), index=True, nullable=False)
    claimed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_tg_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    action: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )


class CoinPackage(Base):
    __tablename__ = "coin_packages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    coins_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    price_toman: Mapped[int] = mapped_column(BigInteger, nullable=False)
    item_type: Mapped[str] = mapped_column(String(20), default="coins", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class CoinOrder(Base):
    __tablename__ = "coin_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    package_id: Mapped[int] = mapped_column(
        ForeignKey("coin_packages.id"), nullable=False
    )
    coins_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    price_toman: Mapped[int] = mapped_column(BigInteger, nullable=False)
    item_type: Mapped[str] = mapped_column(String(20), default="coins", nullable=False)

    receipt_file_id: Mapped[str] = mapped_column(String(255), nullable=False)
    user_note: Mapped[str] = mapped_column(Text, default="", nullable=False)

    status: Mapped[str] = mapped_column(
        String(20), default=OrderStatus.PENDING.value, index=True, nullable=False
    )
    reviewed_by_tg_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )

    user: Mapped["User"] = relationship("User")
    package: Mapped["CoinPackage"] = relationship("CoinPackage")


# ════════════════════ جداول جدید ورژن ۲ ════════════════════


class BattlePassClaim(Base):
    __tablename__ = "battlepass_claims"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "cycle_id", "day_number", "track", name="uq_bp_claim"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    cycle_id: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    day_number: Mapped[int] = mapped_column(Integer, nullable=False)
    track: Mapped[str] = mapped_column(String(16), nullable=False)  # free | premium
    claimed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class TribeUpgrade(Base):
    __tablename__ = "tribe_upgrades"
    __table_args__ = (
        UniqueConstraint("tribe_id", "upgrade_code", name="uq_tribe_upgrade"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    upgrade_code: Mapped[str] = mapped_column(String(32), nullable=False)
    level: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class SpyReport(Base):
    __tablename__ = "spy_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=False
    )
    attacker_tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    target_tribe_id: Mapped[int] = mapped_column(
        ForeignKey("tribes.id"), index=True, nullable=False
    )
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    was_detected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class BlackMarketListing(Base):
    __tablename__ = "black_market_listings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    seller_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), index=True, nullable=True
    )
    catalog_id: Mapped[int] = mapped_column(
        ForeignKey("equipment_catalog.id"), index=True, nullable=False
    )
    level: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default="active", index=True, nullable=False
    )  # active | sold | cancelled | expired
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    catalog: Mapped["EquipmentCatalog"] = relationship("EquipmentCatalog")
    seller: Mapped["User | None"] = relationship("User")


class WorldEvent(Base):
    __tablename__ = "world_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False
    )  # double_hourly | convoy | rebellion
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    multiplier: Mapped[float] = mapped_column(Float, default=2.0, nullable=False)
    reward_coins: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    target_territory_id: Mapped[int | None] = mapped_column(
        ForeignKey("territories.id"), nullable=True
    )
    winner_tribe_id: Mapped[int | None] = mapped_column(
        ForeignKey("tribes.id"), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True, nullable=False)
    starts_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    ends_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class SeasonArchive(Base):
    __tablename__ = "season_archives"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    season_number: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    winner_tribe_id: Mapped[int | None] = mapped_column(
        ForeignKey("tribes.id"), nullable=True
    )
    summary_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )