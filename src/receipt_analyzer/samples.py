"""Synthetic sample receipts with embedded ground truth.

Every file carries its `ReceiptExtraction` (PNG text chunk or PDF `subject` metadata), so
the offline `FixtureExtractor` can "read" it. The manifest lists the policy each sample is
submitted for and the expected first status; it doubles as a labelled benchmark set for
comparing extractors (`receipt-analyzer benchmark`). All merchants are fictional.
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont, PngImagePlugin

from .extraction.fixture import GROUND_TRUTH_KEY
from .models import ExtractionResult, ItemCategory, LineItem, ReceiptExtraction, ReceiptType, Retailer

C = ItemCategory


@dataclass
class Sample:
    file_name: str
    policy_id: str | None
    expected_status: str
    extraction: ReceiptExtraction
    header: list[str] = field(default_factory=list)
    footer: list[str] = field(default_factory=list)
    blur: float = 0.0
    kind: str = "receipt"  # receipt | brochure

    def manifest_entry(self) -> dict[str, Any]:
        return {"file": self.file_name, "policy_id": self.policy_id, "expected_status": self.expected_status}


def _items(*rows: tuple[str, float, float, ItemCategory]) -> list[LineItem]:
    return [
        LineItem(description=d, quantity=q, unit_price=round(p / q, 2) if q else None, total_price=p, category=c)
        for d, q, p, c in rows
    ]


def _ex(
    rtype: ReceiptType,
    retailer: Retailer,
    purchase: date | None,
    items: list[LineItem],
    *,
    confidence: float = 0.96,
    stay: tuple[date, date] | None = None,
    total: float | None = None,
    result: ExtractionResult = ExtractionResult.SUCCESS,
    notes: str | None = None,
) -> ReceiptExtraction:
    return ReceiptExtraction(
        result=result,
        receipt_type=rtype,
        retailer=retailer,
        purchase_date=purchase,
        stay_start=stay[0] if stay else None,
        stay_end=stay[1] if stay else None,
        currency="EUR",
        total_amount=round(sum(i.total_price for i in items), 2) if total is None else total,
        items=items,
        confidence=confidence,
        notes=notes,
    )


def _shop(name: str, street: str, zip_code: str, city: str) -> Retailer:
    return Retailer(name=name, address=street, zip_code=zip_code, city=city, country="DE", vat_id="DE123456789")


FRISCHMARKT = _shop("Frischmarkt Ehrenfeld", "Venloer Str. 210", "50823", "Köln")
BIOLADEN = _shop("Biokorb am Ring", "Hohenzollernring 12", "50672", "Köln")
RHEINBLICK = _shop("Hotel Rheinblick", "Rheinuferpromenade 5", "40213", "Düsseldorf")
ELBBLICK = _shop("Elbblick Hotel & Suites", "Große Elbstraße 80", "22767", "Hamburg")
SPREE = _shop("Trattoria an der Spree", "Friedrichstraße 101", "10117", "Berlin")


def build_samples() -> list[Sample]:
    return [
        Sample(
            "grocery-offsite-ok.png",
            "team-offsite-groceries",
            "auto_validated",
            _ex(
                ReceiptType.GROCERY,
                FRISCHMARKT,
                date(2026, 12, 5),
                _items(
                    ("Bio Bananen", 1, 1.99, C.FRUIT_VEGETABLES),
                    ("Äpfel Elstar 1kg", 1, 2.49, C.FRUIT_VEGETABLES),
                    ("Mineralwasser 6x1,5l", 1, 3.54, C.BEVERAGE_NON_ALCOHOLIC),
                    ("Kaffee Bohnen 500g", 1, 7.99, C.COFFEE_TEA),
                    ("Vollmilch 3,5% 1l", 1, 1.19, C.DAIRY),
                    ("Brötchen", 6, 2.40, C.BAKERY),
                ),
            ),
        ),
        Sample(
            "grocery-offsite-with-beer.png",
            "team-offsite-groceries",
            "auto_validated",
            _ex(
                ReceiptType.GROCERY,
                FRISCHMARKT,
                date(2026, 12, 6),
                _items(
                    ("Kölsch 6x0,33l", 1, 7.49, C.ALCOHOL),
                    ("Pfand", 6, 0.48, C.DEPOSIT),
                    ("Kartoffelchips Paprika", 2, 3.58, C.SNACKS_SWEETS),
                    ("Rispentomaten 500g", 1, 2.29, C.FRUIT_VEGETABLES),
                    ("Apfelschorle 1l", 2, 2.58, C.BEVERAGE_NON_ALCOHOLIC),
                ),
            ),
        ),
        Sample(
            "grocery-outside-range.png",
            "team-offsite-groceries",
            "auto_rejected",
            _ex(
                ReceiptType.GROCERY,
                FRISCHMARKT,
                date(2026, 11, 20),
                _items(
                    ("Spaghetti 500g", 1, 1.29, C.PANTRY),
                    ("Passierte Tomaten", 2, 1.78, C.PANTRY),
                    ("Parmesan 200g", 1, 3.99, C.DAIRY),
                ),
            ),
        ),
        Sample(
            "grocery-office-fruit-coffee.png",
            "office-fruit-and-coffee",
            "manual_validation_needed",
            _ex(
                ReceiptType.GROCERY,
                BIOLADEN,
                date(2026, 12, 3),
                _items(
                    ("Bio Äpfel Boskoop", 1, 3.20, C.FRUIT_VEGETABLES),
                    ("Bananen Fairtrade", 1, 2.10, C.FRUIT_VEGETABLES),
                    ("Hafermilch Barista 1l", 2, 4.38, C.DAIRY),
                    ("Kaffee Espresso 1kg", 1, 18.90, C.COFFEE_TEA),
                    ("Zartbitter Schokolade", 2, 4.58, C.SNACKS_SWEETS),
                ),
            ),
        ),
        Sample(
            "hotel-business-trip-ok.png",
            "business-trip-hotel",
            "auto_validated",
            _ex(
                ReceiptType.HOTEL,
                RHEINBLICK,
                date(2026, 11, 19),
                _items(
                    ("Übernachtung Einzelzimmer", 2, 258.00, C.ACCOMMODATION),
                    ("Frühstücksbuffet", 2, 36.00, C.BREAKFAST),
                    ("Beherbergungssteuer", 2, 7.00, C.CITY_TAX),
                    ("Minibar", 1, 6.50, C.MINIBAR),
                ),
                stay=(date(2026, 11, 17), date(2026, 11, 19)),
            ),
            header=["Rechnung Nr. 2026-11873", "Anreise 17.11.2026  Abreise 19.11.2026"],
        ),
        Sample(
            "hotel-over-nightly-cap.pdf",
            "business-trip-hotel",
            "manual_validation_needed",
            _ex(
                ReceiptType.HOTEL,
                ELBBLICK,
                date(2026, 12, 4),
                _items(
                    ("Uebernachtung Superior Doppelzimmer", 3, 735.00, C.ACCOMMODATION),
                    ("Kultur- und Tourismustaxe", 3, 12.00, C.CITY_TAX),
                    ("Tiefgarage", 3, 75.00, C.PARKING),
                ),
                stay=(date(2026, 12, 1), date(2026, 12, 4)),
            ),
            header=["Invoice 88-4471", "Arrival 01.12.2026  Departure 04.12.2026"],
        ),
        Sample(
            "hotel-missing-dates.png",
            "business-trip-hotel",
            "manual_validation_needed",
            _ex(
                ReceiptType.HOTEL,
                RHEINBLICK,
                date(2026, 12, 2),
                _items(("Übernachtung", 1, 119.00, C.ACCOMMODATION), ("Parken", 1, 18.00, C.PARKING)),
                confidence=0.9,
            ),
            header=["Quittung"],
        ),
        Sample(
            "not-a-receipt-brochure.png",
            None,
            "auto_rejected",
            ReceiptExtraction.empty(ExtractionResult.NOT_A_RECEIPT, notes="supermarket brochure, no payment"),
            kind="brochure",
        ),
        Sample(
            "grocery-blurry-low-confidence.png",
            "team-offsite-groceries",
            "manual_validation_needed",
            _ex(
                ReceiptType.GROCERY,
                FRISCHMARKT,
                date(2026, 12, 7),
                _items(
                    ("Gouda jung", 1, 2.79, C.DAIRY),
                    ("Vollkornbrot", 1, 2.99, C.BAKERY),
                    ("Orangensaft 1l", 1, 1.89, C.BEVERAGE_NON_ALCOHOLIC),
                ),
                confidence=0.55,
                notes="image is blurry, prices partly guessed",
            ),
            blur=1.6,
        ),
        Sample(
            "restaurant-conference-dinner.png",
            "berlin-conference-2026",
            "auto_validated",
            _ex(
                ReceiptType.RESTAURANT,
                SPREE,
                date(2026, 11, 18),
                _items(
                    ("Mineralwasser 0,75l", 1, 6.50, C.BEVERAGE_NON_ALCOHOLIC),
                    ("Spaghetti alle Vongole", 1, 19.50, C.MEAL),
                    ("Tiramisu", 1, 8.00, C.MEAL),
                    ("Espresso", 1, 3.20, C.COFFEE_TEA),
                    ("Trinkgeld", 1, 3.80, C.TIP),
                ),
            ),
            header=["Tisch 12  Bedienung: Luca"],
        ),
    ]


# --------------------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------------------

WIDTH = 640


@lru_cache(maxsize=1)
def _font_bytes() -> bytes:
    """Helvetica (Nimbus Sans) bundled with PyMuPDF: has umlauts and € on every OS, unlike Pillow's default."""
    import pymupdf

    return bytes(pymupdf.Font("helv").buffer)


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(io.BytesIO(_font_bytes()), size)


def _money(value: float) -> str:
    return f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _render_receipt(sample: Sample) -> Image.Image:
    ex = sample.extraction
    lines: list[tuple[str, str, int]] = []  # left, right, size
    r = ex.retailer
    if r is None:
        raise ValueError(f"sample {sample.file_name} has no retailer")
    lines += [(r.name or "", "", 30), (r.address or "", "", 20), (f"{r.zip_code} {r.city}", "", 20)]
    lines += [(f"USt-IdNr. {r.vat_id}", "", 16), ("", "", 12)]
    lines += [(h, "", 20) for h in sample.header]
    if ex.purchase_date:
        lines.append((f"Datum {ex.purchase_date:%d.%m.%Y}  14:32", "", 20))
    lines.append(("-" * 60, "", 16))
    for item in ex.items:
        qty = f"{item.quantity:g} x " if item.quantity != 1 else ""
        lines.append((f"{qty}{item.description}", _money(item.total_price), 22))
    lines.append(("-" * 60, "", 16))
    lines.append(("SUMME EUR", _money(ex.total_amount or 0.0), 28))
    lines.append(("Kartenzahlung", _money(ex.total_amount or 0.0), 20))
    lines += [("", "", 12), ("Vielen Dank für Ihren Einkauf!", "", 18)] + [(f, "", 18) for f in sample.footer]

    height = 60 + sum(s + 14 for _, _, s in lines)
    img = Image.new("RGB", (WIDTH, height), (252, 251, 247))
    draw = ImageDraw.Draw(img)
    y = 30
    for left, right, size in lines:
        font = _font(size)
        draw.text((32, y), left, font=font, fill=(25, 25, 25))
        if right:
            width = draw.textlength(right, font=font)
            draw.text((WIDTH - 32 - width, y), right, font=font, fill=(25, 25, 25))
        y += size + 14
    if sample.blur:
        img = img.filter(ImageFilter.GaussianBlur(sample.blur))
    return img


def _render_brochure() -> Image.Image:
    img = Image.new("RGB", (WIDTH, 820), (255, 222, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, WIDTH, 140), fill=(200, 16, 46))
    draw.text((32, 36), "ANGEBOTE DER WOCHE", font=_font(44), fill="white")
    offers = [
        ("Bananen 1kg", "0,99"),
        ("Grillwürstchen 400g", "2,49"),
        ("Kaffee 500g", "4,44"),
        ("Orangen 2kg", "1,99"),
    ]
    y = 180
    for name, price in offers:
        draw.rounded_rectangle((32, y, WIDTH - 32, y + 120), radius=18, fill="white")
        draw.text((56, y + 38), name, font=_font(30), fill=(30, 30, 30))
        draw.text((WIDTH - 200, y + 28), price, font=_font(52), fill=(200, 16, 46))
        y += 145
    draw.text((32, y + 10), "Gültig vom 07.12. bis 13.12. – solange der Vorrat reicht", font=_font(20), fill="black")
    return img


def _png_bytes(img: Image.Image, ground_truth: str) -> bytes:
    info = PngImagePlugin.PngInfo()
    info.add_itxt(GROUND_TRUTH_KEY, ground_truth)
    buf = io.BytesIO()
    img.save(buf, format="PNG", pnginfo=info, optimize=True)
    return buf.getvalue()


def _pdf_bytes(sample: Sample, ground_truth: str) -> bytes:
    import pymupdf

    ex = sample.extraction
    r = ex.retailer
    if r is None:
        raise ValueError(f"sample {sample.file_name} has no retailer")
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)  # A4
    y = 72.0

    def line(text: str, size: int = 11, x: float = 56, right: str | None = None) -> None:
        nonlocal y
        page.insert_text((x, y), text, fontsize=size, fontname="helv")
        if right:
            width = pymupdf.get_text_length(right, fontname="helv", fontsize=size)
            page.insert_text((539 - width, y), right, fontsize=size, fontname="helv")
        y += size + 8

    line(r.name or "", 20)
    line(f"{r.address}, {r.zip_code} {r.city}", 10)
    y += 16
    for h in sample.header:
        line(h, 12)
    line(f"Date {ex.purchase_date:%d.%m.%Y}", 12)
    y += 12
    for item in ex.items:
        line(f"{item.quantity:g} x {item.description}", 11, right=f"{_money(item.total_price)} EUR")
    y += 8
    line("Total (incl. VAT)", 13, right=f"{_money(ex.total_amount or 0.0)} EUR")
    line("Paid by credit card", 10)
    doc.set_metadata({"title": "Hotel invoice (synthetic sample)", "subject": ground_truth})
    data: bytes = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return data


def render(sample: Sample) -> bytes:
    ground_truth = sample.extraction.model_dump_json()
    if sample.file_name.endswith(".pdf"):
        return _pdf_bytes(sample, ground_truth)
    img = _render_brochure() if sample.kind == "brochure" else _render_receipt(sample)
    return _png_bytes(img, ground_truth)


def write_samples(out_dir: str | Path) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    samples = build_samples()
    paths = []
    for sample in samples:
        path = out / sample.file_name
        path.write_bytes(render(sample))
        paths.append(path)
    manifest = {"samples": [s.manifest_entry() for s in samples]}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return paths


def load_manifest(directory: str | Path) -> list[dict[str, Any]]:
    data = json.loads((Path(directory) / "manifest.json").read_text(encoding="utf-8"))
    entries: list[dict[str, Any]] = data["samples"]
    return entries
