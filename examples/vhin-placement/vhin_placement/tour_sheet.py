"""The one-page resident tour sheet a community reads before a tour, as a web page and as a PDF.

It carries only the second-step intake facts: age, timeline, budget, payer, preferred area and daily
care. It never carries contact details, the advisor's private notes, earlier tours or other
communities. The name is initials unless the advisor asks for the first name.
"""

import re
from decimal import Decimal
from html import escape
from pathlib import Path
from string import Template

from vhin_placement.models import CARE_FIELDS
from vhin_placement.pdf import PAGE_WIDTH, Page, document, text_width
from vhin_placement.roster import EASTERN, first_name_last_initial, initials, when

TEMPLATES = Path(__file__).parent / "templates"
PAGE = Template((TEMPLATES / "tour-sheet.html").read_text(encoding="utf-8"))
SHEET = Template((TEMPLATES / "tour-sheet-page.html").read_text(encoding="utf-8"))
UNKNOWN = "To confirm"
DEFAULT_FOCUS = "Confirm any outstanding care details with the placement advisor before the tour."
CONTACT = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+|(?:\+?\d[\s().-]*){7,}")
STREET_SEGMENT = re.compile(
    r"(?i)(?:\d|#|\bp\.?\s*o\.?\s*box\b|\bbox\b|"
    r"\b(?:street|st|avenue|ave|road|rd|drive|dr|lane|ln|boulevard|blvd|court|ct|circle|cir|"
    r"way|place|pl|terrace|ter|parkway|pkwy|highway|hwy|trail|trl|apt|apartment|suite|ste|unit|building|bldg|lot|floor)\b\.?)"
)
SAINT_LOCALITY = re.compile(
    r"(?i)^st\.?\s+(?:petersburg|pete(?:\s+beach)?|cloud|augustine(?:\s+beach)?|johns|lucie|clairsville|marys|louis|paul|charles|george|thomas|joseph)$"
)
LOCALITY_SEGMENT = re.compile(r"^[A-Za-z][A-Za-z .'/&-]{0,60}$")
WIDE = ' style="grid-column: 1 / -1;"'


def shareable(value):
    """A recorded fact, or 'To confirm' when it is blank or carries a phone number or email."""
    text = " ".join(str(value or "").split())
    return UNKNOWN if not text or CONTACT.search(text) else text


def shareable_area(value):
    """City or region only: keep only clean locality segments (broad street/unit/PO-box rejection with saint-city allowlist)."""
    text = " ".join(str(value or "").split())
    if not text or CONTACT.search(text):
        return UNKNOWN
    parts = [part.strip() for part in text.split(",") if part.strip()]
    safe = [
        part
        for part in parts
        if LOCALITY_SEGMENT.fullmatch(part) and (SAINT_LOCALITY.fullmatch(part) or not STREET_SEGMENT.search(part))
    ]
    return shareable(", ".join(safe))


def _resident_sheet_title(referral, include_first_name):
    """Derive tour-sheet title strictly from resident_name; never fall back to the family caller's name."""
    resident_name = " ".join(str(referral.get("resident_name") or "").split())
    if not resident_name:
        return "Resident"
    only_resident = {"resident_name": resident_name}
    return first_name_last_initial(only_resident) if include_first_name else f"Resident {initials(only_resident)}"


def sheet_values(referral, brand, moment, include_first_name=False, tour=None, community_name=None):
    budget = referral.get("budget_cents")
    age = referral.get("resident_age")
    area = shareable_area(referral.get("location"))
    chips = []
    if tour is not None:
        chips = [("Community", shareable(community_name)), ("Tour time", when(tour["start_at"]))]
    today = moment.astimezone(EASTERN)
    return {
        "title": _resident_sheet_title(referral, include_first_name),
        "subline": " · ".join(part for part in (f"{age} years old" if age else "Age to confirm", area if area != UNKNOWN else "") if part),
        "chips": chips,
        "kpis": [
            ("Target timeline", shareable(referral.get("timing"))),
            ("Monthly budget", f"${Decimal(budget) / 100:,.0f}/mo" if type(budget) is int and budget > 0 else UNKNOWN),
            ("Payment type", shareable(referral.get("payment_type"))),
            ("Preferred area", area),
        ],
        "care": [(label, shareable(referral.get(key))) for key, label in CARE_FIELDS],
        "focus": shareable(referral.get("tour_focus")) if referral.get("tour_focus") else DEFAULT_FOCUS,
        "prepared": f"Prepared {today:%b} {today.day}, {today.year}",
        "brand_name": brand["name"],
        "brand_line": " · ".join(part for part in (brand["site"], "Resident care profile") if part),
        "contact": " · ".join(part for part in (brand["advisor_name"], brand["advisor_contact"]) if part) or brand["name"],
        "site": brand["site"],
        "logo": brand.get("logo_data_uri") or "",
    }


def render_html(sheets, pdf_path, name_toggle_path, showing_first_name):
    pages = []
    for values in sheets:
        pages.append(
            SHEET.substitute(
                logo=f'<img alt="" height="44" width="44" src="{escape(values["logo"], quote=True)}"/>\n' if values["logo"] else "",
                brand_name=escape(values["brand_name"]),
                brand_line=escape(values["brand_line"]),
                prepared=escape(values["prepared"]),
                title=escape(values["title"]),
                subline=escape(values["subline"]),
                chips='<div class="chips">'
                + "".join(f'<div class="meta-chip"><span>{escape(k)}</span><strong>{escape(v)}</strong></div>' for k, v in values["chips"])
                + "</div>\n"
                if values["chips"]
                else "",
                kpis="".join(f'<div class="kpi"><div class="k">{escape(k)}</div><div class="v">{escape(v)}</div></div>\n' for k, v in values["kpis"]),
                care="".join(
                    f'<div class="care-item"{WIDE if index == len(values["care"]) - 1 and len(values["care"]) % 2 else ""}>'
                    f'<div class="label">{escape(k)}</div><div class="value">{escape(v)}</div></div>\n'
                    for index, (k, v) in enumerate(values["care"])
                ),
                focus=escape(values["focus"]),
                contact=escape(values["contact"]),
                site=escape(f" · {values['site']}") if values["site"] else "",
            )
        )
    toolbar = (
        f'<a href="{escape(pdf_path, quote=True)}">Download PDF</a>'
        f'<a class="quiet" href="{escape(name_toggle_path, quote=True)}">{"Show initials only" if showing_first_name else "Show first name"}</a>'
        "<span>Send the PDF to the community before the tour.</span>"
    )
    return PAGE.substitute(
        brand_name=escape(sheets[0]["brand_name"]) if sheets else "", toolbar=toolbar, sheets="".join(pages) or "<p>No active residents yet.</p>"
    )


INK, MUTED, GREEN, BLUE = "#0f242e", "#46606b", "#1f6e5c", "#185a82"


def _page(values):
    page = Page()
    left, right, width = 42, PAGE_WIDTH - 42, PAGE_WIDTH - 84
    page.rect(0, 0, PAGE_WIDTH, 92, "#e7f0eb")
    page.rect(0, 92, PAGE_WIDTH, 4, "#81ac9c")
    page.text(left, 46, values["brand_name"], 20, True, "#163e44")
    page.text(left, 64, values["brand_line"].upper(), 8.5, False, "#385e62")
    page.text(right, 42, "RESIDENT TOUR SHEET", 10, True, "#385e62", "right")
    page.text(right, 58, values["prepared"], 9, False, "#385e62", "right")
    page.text(left, 138, values["title"], 26, True, INK)
    page.text(left, 158, values["subline"], 11.5, False, MUTED)
    top = 176
    if values["chips"]:
        x = left
        for label, value in values["chips"]:
            box = max(text_width(value, 10.5, True), text_width(label.upper(), 7.5, True)) + 28
            box = min(box, width / 2 - 5)
            page.rect(x, top, box, 36, "#f3f9f7")
            page.text(x + 11, top + 13, label.upper(), 7.5, True, GREEN)
            page.paragraph(x + 11, top + 27, value, 10.5, box - 20, 12, True, INK, 1)
            x += box + 10
        top += 50
    page.rect(left, top, width, 1.5, "#e3efeb")
    top += 16
    gap, box = 10, (width - 30) / 4
    for index, (label, value) in enumerate(values["kpis"]):
        x = left + index * (box + gap)
        page.rect(x, top, box, 72, "#f7fbfa")
        page.rect(x, top, box, 2.5, "#8bb3c1")
        page.text(x + 10, top + 18, label.upper(), 7.5, True, "#4b6872")
        page.paragraph(x + 10, top + 34, value, 11.5 if len(value) < 40 else 10, box - 20, 14 if len(value) < 40 else 12.5, True, INK, 3)
    top += 98
    page.text(left, top, "DAILY CARE AND SUPPORT", 9, True, BLUE)
    top += 12
    column = (width - 16) / 2
    care = values["care"]
    for index, (label, value) in enumerate(care):
        full = index == len(care) - 1 and len(care) % 2 == 1
        x = left + (index % 2) * (column + 16)
        cell = width if full else column
        row_top = top + (index // 2) * 50
        page.text(x, row_top + 14, label.upper(), 7.5, True, GREEN)
        page.paragraph(x, row_top + 29, value, 11, cell, 13, False, INK, 2)
        page.rect(x, row_top + 46, cell, 0.8, "#d8e4df")
    top += ((len(care) + 1) // 2) * 50 + 14
    focus_height = 86
    page.rect(left, top, width, focus_height, "#f6faf8")
    page.rect(left, top, 4, focus_height, BLUE)
    page.text(left + 16, top + 19, "CARE PREFERENCES AND TOUR FOCUS", 9, True, BLUE)
    page.paragraph(left + 16, top + 36, values["focus"], 10.5, width - 32, 13.5, False, "#243b45", 4)
    page.rect(0, 742, PAGE_WIDTH, 50, "#f2f7f5")
    page.rect(0, 742, PAGE_WIDTH, 0.8, "#d9e7e2")
    page.paragraph(left, 771, values["contact"], 9.5, width * 0.62, 12, True, INK, 1)
    page.text(right, 771, " · ".join(part for part in ("Resident tour sheet", values["site"]) if part), 9, False, "#36505b", "right")
    return page


def render_pdf(sheets, title="Resident tour sheets"):
    """One letter page per resident."""
    return document([_page(values) for values in sheets], title)
