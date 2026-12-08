import pytest

from receipt_analyzer.categorize import categorize_text, enrich, matches_keywords
from receipt_analyzer.models import ItemCategory as C
from tests.conftest import grocery


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Bio-Äpfel 1kg", C.FRUIT_VEGETABLES),
        ("Weintrauben hell", C.FRUIT_VEGETABLES),  # not wine
        ("Heidelbeeren 125g", C.FRUIT_VEGETABLES),  # not beer
        ("Rotwein Merlot", C.ALCOHOL),
        ("Kölsch 6x0,33l", C.ALCOHOL),
        ("Alkoholfreies Bier 0,0", C.BEVERAGE_NON_ALCOHOLIC),
        ("Coca-Cola 1,5l", C.BEVERAGE_NON_ALCOHOLIC),
        ("Chocolate cookies", C.SNACKS_SWEETS),  # 'cola' inside 'chocolate'
        ("Weihnachtsstollen", C.BAKERY),  # 'nacht' inside 'weihnacht'
        ("Übernachtung inkl. Frühstück", C.ACCOMMODATION),
        ("Pfand 0,25", C.DEPOSIT),
        ("Zahnpasta Sensitive", C.PERSONAL_CARE),  # 'pasta'
        ("Basmati Reis", C.PANTRY),
        ("Preis", None),
    ],
)
def test_categorize_text(text: str, expected: C | None) -> None:
    assert categorize_text(text) == expected


def test_enrich_fills_other_and_overrides_hard_categories() -> None:
    ex = grocery(
        ("Bananen", 1.99, C.OTHER),
        ("Pils 0,5l", 0.89, C.BEVERAGE_NON_ALCOHOLIC),  # model mistake on a hard category
        ("Vollkornbrot", 2.49, C.PANTRY),  # soft category: model wins
        ("Coupon", -1.00, C.OTHER),
    )
    cats = [i.category for i in enrich(ex).items]
    assert cats == [C.FRUIT_VEGETABLES, C.ALCOHOL, C.PANTRY, C.DISCOUNT]


def test_matches_keywords() -> None:
    assert matches_keywords("Bio Äpfel Boskoop", ["äpfel"])
    assert matches_keywords("Hafermilch Barista", ["milch"])
    assert not matches_keywords("Zartbitter Schokolade", ["kaffee", "milch"])
