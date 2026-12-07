from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from bot.services.economy_service import ensure_utc, utcnow
from db.models import (
    DiplomacyRelation,
    RelationStatus,
    RelationType,
    Territory,
    TribeStatus,
)

try:
    import arabic_reshaper
    from bidi.algorithm import get_display

    _HAS_RTL = True
except Exception:
    _HAS_RTL = False


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return (100, 116, 139)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _load_font(size: int) -> tuple[ImageFont.ImageFont, bool]:
    fonts_dir = Path("assets/fonts")
    if fonts_dir.exists():
        for ext in ("*.ttf", "*.otf"):
            found = sorted(fonts_dir.glob(ext))
            if found:
                try:
                    return ImageFont.truetype(str(found[0]), size=size), True
                except Exception:
                    pass
    return ImageFont.load_default(), False


def _shape_fa(text: str) -> str:
    if not _HAS_RTL:
        return text
    return get_display(arabic_reshaper.reshape(text))


def _bonus_tag(label: str) -> str:
    if "درآمد" in label:
        return "$"
    if "حمله" in label:
        return "ATK"
    if "دفاع" in label:
        return "DEF"
    if "امتیاز" in label:
        return "VIP"
    return ""


async def render_strategic_map(session: AsyncSession) -> bytes:
    """تولید تصویر PNG نقشه استراتژیک V2 شامل نوار HP، سپر، منطقه درگیر نبرد و خطوط اتحاد."""
    territories = list(
        (
            await session.execute(
                select(Territory)
                .options(selectinload(Territory.owner_tribe))
                .order_by(Territory.id)
            )
        ).scalars().all()
    )
    alliances = list(
        (
            await session.execute(
                select(DiplomacyRelation).where(
                    DiplomacyRelation.rel_type == RelationType.ALLIANCE.value,
                    DiplomacyRelation.status == RelationStatus.ACTIVE.value,
                )
            )
        ).scalars().all()
    )

    now = utcnow()
    width, height = 1040, 810
    img = Image.new("RGB", (width, height), color=(11, 18, 33))
    draw = ImageDraw.Draw(img)

    # شبکه تاکتیکی پس‌زمینه
    for gx in range(0, width, 45):
        draw.line([(gx, 62), (gx, height - 34)], fill=(23, 35, 58), width=1)
    for gy in range(62, height - 34, 45):
        draw.line([(0, gy), (width, gy)], fill=(23, 35, 58), width=1)

    font_title, has_ttf = _load_font(17)
    font_node, _ = _load_font(13)
    font_small, _ = _load_font(11)

    # نوار عنوان بالا
    draw.rectangle([(0, 0), (width, 60)], fill=(15, 23, 42))
    draw.line([(0, 60), (width, 60)], fill=(51, 65, 85), width=2)
    draw.text(
        (22, 18),
        "SALAM WAR V2  |  LIVE STRATEGIC TERRITORY MAP",
        fill=(248, 250, 252),
        font=font_title,
    )
    draw.text(
        (600, 22),
        "GOLD=CAPITAL  |  CYAN=SHIELD  |  ORANGE=CONTESTED  |  GREEN=ALLY",
        fill=(148, 163, 184),
        font=font_small,
    )

    # مختصات پایتخت‌ها برای رسم خطوط اتحاد
    capital_pos: dict[int, tuple[int, int]] = {}
    for t in territories:
        if t.is_capital and t.home_tribe_id:
            capital_pos[t.home_tribe_id] = (t.x + 20, t.y + 15)

    for rel in alliances:
        p1 = capital_pos.get(rel.tribe_a_id)
        p2 = capital_pos.get(rel.tribe_b_id)
        if p1 and p2:
            draw.line([p1, p2], fill=(34, 197, 94), width=3)

    # رسم ۳۰ قلمرو
    for t in territories:
        cx, cy = t.x + 20, t.y + 15
        r = 30 if t.is_capital else 22
        owner = t.owner_tribe
        is_eliminated = owner is not None and owner.status == TribeStatus.ELIMINATED.value
        has_shield = (
            t.is_capital
            and owner is not None
            and owner.shield_until is not None
            and ensure_utc(owner.shield_until) > now
        )
        is_protected = t.protected_until is not None and ensure_utc(t.protected_until) > now

        if owner is not None:
            fill_rgb = (71, 85, 105) if is_eliminated else _hex_to_rgb(owner.color_hex)
        else:
            fill_rgb = (71, 85, 105)

        # هاله بیرونی سپر فعال یا محافظت قلمرو
        if has_shield:
            draw.ellipse(
                [(cx - r - 6, cy - r - 6), (cx + r + 6, cy + r + 6)],
                outline=(34, 211, 238),
                width=3,
            )
        elif is_protected:
            draw.ellipse(
                [(cx - r - 5, cy - r - 5), (cx + r + 5, cy + r + 5)],
                outline=(59, 130, 246),
                width=2,
            )

        if t.is_contested:
            outline = (249, 115, 22)
            outline_w = 4
        elif t.is_capital and t.home_tribe_id != t.owner_tribe_id:
            outline = (239, 68, 68)
            outline_w = 4
        elif t.is_capital:
            outline = (250, 204, 21)
            outline_w = 3
        else:
            outline = (226, 232, 240)
            outline_w = 2

        draw.ellipse(
            [(cx - r, cy - r), (cx + r, cy + r)],
            fill=fill_rgb,
            outline=outline,
            width=outline_w,
        )

        # کد منطقه در مرکز گره
        draw.text((cx - 13, cy - 8), t.code, fill=(255, 255, 255), font=font_node)

        # برچسب نوع بونوس روی مناطق استراتژیک
        if not t.is_capital:
            btag = _bonus_tag(t.bonus_label)
            if btag:
                draw.text((cx - 10, cy + 5), btag, fill=(253, 224, 71), font=font_small)

        # زیرنویس مالک (اگر فونت فارسی + RTL نصب باشد نام فارسی قبیله، وگرنه T#ID)
        if owner is not None:
            if has_ttf and _HAS_RTL:
                short_name = owner.name.replace("سلام ", "")[:10]
                sub = _shape_fa(short_name)
            else:
                sub = f"T#{t.owner_tribe_id}"
        else:
            sub = "FREE"

        draw.text((cx - 18, cy + r + 4), sub, fill=(226, 232, 240), font=font_small)

        # نوار HP زیر پایتخت‌ها
        if t.is_capital and owner is not None:
            bar_w = 54
            bar_h = 6
            bx = cx - bar_w // 2
            by = cy + r + 20
            ratio = max(0.0, min(1.0, owner.base_hp / max(1, owner.max_hp)))
            draw.rectangle([(bx, by), (bx + bar_w, by + bar_h)], fill=(30, 41, 59))
            hp_color = (
                (34, 197, 94)
                if ratio > 0.5
                else ((250, 204, 21) if ratio > 0.25 else (239, 68, 68))
            )
            if ratio > 0:
                draw.rectangle(
                    [(bx, by), (bx + int(bar_w * ratio), by + bar_h)],
                    fill=hp_color,
                )

    # فوتر راهنما
    draw.rectangle([(0, height - 34), (width, height)], fill=(15, 23, 42))
    draw.line([(0, height - 34), (width, height - 34)], fill=(51, 65, 85), width=1)
    draw.text(
        (22, height - 24),
        "C01..C15: Capitals + HP Bar | N01..N15: Strategic Zones ($:Income  ATK:Attack  DEF:Defense  VIP:Score)",
        fill=(148, 163, 184),
        font=font_small,
    )

    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()