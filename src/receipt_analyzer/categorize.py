"""Deterministic item categorization (keyword lexicon, German + English).

The LLM already assigns a category per line item. This lexicon is the cheap, explainable
second opinion: it fills gaps (`OTHER`), overrides the model on hard policy categories
(alcohol, tobacco, deposits) where a keyword is unambiguous, and is the baseline the
optional scikit-learn model (`receipt_analyzer.ml`) is compared against.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from .models import ItemCategory as C
from .models import LineItem, ReceiptExtraction

# Order matters: the first matching category wins. Hard policy categories come first.
# Text is lower-cased, punctuation becomes spaces and it is padded with one space on each side,
# so a keyword with a leading space only matches at a word start (" tee" does not match "kaffee"),
# while a keyword without one also matches inside German compounds ("milch" in "vollmilch").
# Each entry: (category, keywords, exclusions). An exclusion vetoes the category.
LEXICON: list[tuple[C, tuple[str, ...], tuple[str, ...]]] = [
    (C.DEPOSIT, ("pfand", "leergut", "deposit", " einweg", " mehrweg"), ()),
    (C.TOBACCO, ("tabak", "zigarett", "cigarette", "tobacco", " e zig"), ()),
    (
        C.ALCOHOL,
        (
            "bier ",
            " beer",
            "wein ",
            "rotwein",
            "weisswein",
            "weißwein",
            "rosé",
            " wine",
            " sekt",
            "prosecco",
            "vodka",
            "wodka",
            "whisky",
            " gin ",
            " rum ",
            " lager",
            " pils",
            "kölsch",
            "koelsch",
            "weizenbier",
            "hefeweizen",
            "weissbier",
            "weißbier",
            "radler",
            "champagner",
            "aperol",
            "likör",
            "spirituose",
            "alkohol ",
        ),
        ("alkoholfrei", "alcohol free", " 0 0 ", "weintraube", "essig", "vinegar"),
    ),
    (C.TIP, ("trinkgeld", " tip ", "gratuity"), ()),
    (C.DISCOUNT, ("rabatt", "discount", "coupon", "gutschein", "nachlass"), ()),
    (C.SERVICE_FEE, ("servicegebühr", "service charge", "bearbeitungsgebühr", "buchungsgebühr", " fee "), ()),
    (
        C.CITY_TAX,
        (
            "city tax",
            "citytax",
            "kurtaxe",
            "beherbergungssteuer",
            "übernachtungssteuer",
            "tourist tax",
            "tourismustaxe",
            "kulturtaxe",
            "bettensteuer",
        ),
        (),
    ),
    (C.MINIBAR, ("minibar",), ()),
    (C.PARKING, ("parken", "parking", "parkhaus", "stellplatz", "tiefgarage"), ()),
    (
        C.ACCOMMODATION,
        (
            "übernachtung",
            "uebernachtung",
            " logis",
            " zimmer",
            " room ",
            "accommodation",
            " night",
            " nacht ",
            " nächte",
            "lodging",
            "hotel",
        ),
        (),
    ),
    (C.BREAKFAST, ("frühstück", "fruehstueck", "breakfast"), ()),
    (
        C.HOUSEHOLD,
        (
            "spülmittel",
            "reiniger",
            "cleaner",
            "küchenrolle",
            "toilettenpapier",
            "müllbeutel",
            "waschmittel",
            "detergent",
            "batterie",
            "battery",
            "serviette",
            "napkin",
        ),
        (),
    ),
    (
        C.PERSONAL_CARE,
        ("shampoo", "duschgel", "zahnpasta", "toothpaste", " deo", "seife", " soap", "pflaster", "tampon", "rasier"),
        (),
    ),
    (
        C.SNACKS_SWEETS,
        (
            "schoko",
            "chocolate",
            "chips",
            "keks",
            "cookie",
            "gummi",
            "riegel",
            "nüsse",
            " nuts",
            "snack",
            "bonbon",
            "candy",
            "speiseeis",
            "vanilleeis",
            "eiscreme",
            " eis ",
            "ice cream",
            "salzstange",
            "erdnüsse",
            "popcorn",
        ),
        (),
    ),
    (
        C.BEVERAGE_NON_ALCOHOLIC,
        (
            "wasser",
            "water",
            "saft",
            "juice",
            " limo",
            " cola",
            "schorle",
            " mate ",
            "sprudel",
            "softdrink",
            "smoothie",
            "eistee",
            "ice tea",
            "alkoholfrei",
            "alcohol free",
        ),
        (),
    ),
    (C.COFFEE_TEA, ("kaffee", "coffee", "espresso", "cappuccino", "tee ", " tea ", "teebeutel", " latte"), ()),
    (
        C.PANTRY,
        (
            "nudel",
            "pasta",
            "spaghetti",
            "penne",
            "fusilli",
            " reis ",
            " rice",
            "mehl",
            "flour",
            "zucker",
            "sugar",
            "öl ",
            " oil",
            "müsli",
            "muesli",
            "cornflakes",
            "honig",
            "marmelade",
            " jam ",
            "soße",
            "sauce",
            "ketchup",
            "senf",
            "gewürz",
            " salz",
            " salt",
            "haferflocken",
            " oats",
            " eier",
            " eggs",
            "passiert",
            "tomatenmark",
            "konserve",
        ),
        (),
    ),
    (
        C.FRUIT_VEGETABLES,
        (
            "apfel",
            "äpfel",
            "aepfel",
            "apple",
            "banane",
            "banana",
            "orange",
            "mandarine",
            "clementine",
            "birne",
            "traube",
            "grape",
            "beere",
            "berry",
            "berries",
            "tomate",
            "tomato",
            "gurke",
            "cucumber",
            "salat",
            "lettuce",
            "paprika",
            "karotte",
            "möhre",
            "carrot",
            "kartoffel",
            "potato",
            "zwiebel",
            "onion",
            "zitrone",
            "lemon",
            "avocado",
            " kiwi",
            " obst",
            "gemüse",
            "gemuese",
            " fruit",
            "vegetable",
            "brokkoli",
            "spinat",
            "pilz",
            "champignon",
            "mushroom",
        ),
        (),
    ),
    (
        C.BAKERY,
        (
            "brot",
            "bread",
            "brötchen",
            "broetchen",
            "semmel",
            "croissant",
            "baguette",
            "bagel",
            "brezel",
            "kuchen",
            " cake",
            "muffin",
            " toast",
            "stollen",
            "stuten",
            "sourdough",
            " loaf",
        ),
        (),
    ),
    (
        C.DAIRY,
        (
            "milch",
            " milk",
            "joghurt",
            "yogurt",
            "jogurt",
            "käse",
            "kaese",
            "cheese",
            "butter",
            "quark",
            "sahne",
            " cream",
            " skyr",
            "gouda",
            "mozzarella",
            "emmentaler",
            "camembert",
            "parmesan",
            " feta",
        ),
        (),
    ),
    (
        C.MEAT_FISH,
        (
            "fleisch",
            " meat",
            "wurst",
            "sausage",
            "schinken",
            " ham ",
            "hähnchen",
            "chicken",
            " rind",
            " beef",
            " lachs",
            "salmon",
            "fisch",
            " fish",
            "thunfisch",
            " tuna",
            "salami",
        ),
        (),
    ),
    (C.TRANSPORT, (" taxi", "fahrkarte", "fahrschein", " bahn", " train", " bus ", " uber", " flug", " flight"), ()),
    (
        C.MEAL,
        ("menü", " menu", "mittagessen", " lunch", " dinner", "abendessen", "burger", "pizza", "schnitzel", "vongole"),
        (),
    ),
]

HARD_CATEGORIES = frozenset({C.DEPOSIT, C.TOBACCO, C.ALCOHOL, C.TIP, C.DISCOUNT, C.MINIBAR, C.CITY_TAX})

_NON_WORD = re.compile(r"[^\w]+", re.UNICODE)


def normalize(text: str) -> str:
    """Lower-case, NFC, punctuation to single spaces, padded: `"Bio-Äpfel 1kg"` -> `" bio äpfel 1kg "`."""
    text = unicodedata.normalize("NFC", text).lower()
    return " " + _NON_WORD.sub(" ", text).strip() + " "


def categorize_text(text: str) -> C | None:
    """Return the first lexicon category whose keyword occurs in `text`, else None."""
    norm = normalize(text)
    for category, keywords, exclusions in LEXICON:
        if any(k in norm for k in keywords) and not any(x in norm for x in exclusions):
            return category
    return None


def matches_keywords(text: str, keywords: Iterable[str]) -> bool:
    norm = normalize(text)
    return any(normalize(k).strip() in norm for k in keywords)


def enrich(extraction: ReceiptExtraction) -> ReceiptExtraction:
    """Fill or correct item categories with the lexicon. Returns a new object."""
    items: list[LineItem] = []
    for item in extraction.items:
        guess = categorize_text(item.description)
        category = item.category
        if guess is not None and (category is C.OTHER or guess in HARD_CATEGORIES):
            category = guess
        if item.total_price < 0 and category not in (C.DEPOSIT, C.DISCOUNT):
            category = C.DISCOUNT
        items.append(item.model_copy(update={"category": category}))
    return extraction.model_copy(update={"items": items})
