"""Text normalisation and similarity helpers used by the matcher."""
import re
from difflib import SequenceMatcher

STREET_ABBR = {
    "street": "st", "avenue": "ave", "av": "ave", "road": "rd", "drive": "dr",
    "boulevard": "blvd", "lane": "ln", "court": "ct", "place": "pl", "parkway": "pkwy",
    "highway": "hwy", "pike": "pk", "circle": "cir", "terrace": "ter", "trail": "trl", "way": "way",
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northeast": "ne", "northwest": "nw", "southeast": "se", "southwest": "sw",
}

# Words that say nothing about WHICH facility this is. Brand words are included
# because a rebrand changes them while the building stays the same.
BRANDS = {"bellhaven", "harborview"}
BRAND_PHRASES = ["cedar trail", "harborview care group", "bellhaven senior living"]
GENERIC = {
    "of", "at", "the", "and", "a", "senior", "living", "care", "center", "centre",
    "healthcare", "health", "rehabilitation", "rehab", "nursing", "skilled", "assisted",
    "memory", "support", "community", "communities", "home", "facility", "group",
    "llc", "inc", "co", "corp", "snf", "alf",
}


def clean(text):
    text = (text or "").lower().replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text)).strip()


def street(text):
    """'1800 North Blanchard Street, Suite 2' -> '1800 n blanchard st'"""
    text = re.split(r"\b(?:suite|ste|unit|apt|#)\b", clean(text))[0]
    return " ".join(STREET_ABBR.get(w, w) for w in text.split())


def is_po_box(text):
    return bool(re.match(r"p\s?o\s?box\b", clean(text)))


def house_number(text):
    match = re.match(r"\d+", street(text))
    return match.group(0) if match else ""


def zip5(text):
    match = re.search(r"\d{5}", str(text or ""))
    return match.group(0) if match else ""


def phone(text):
    digits = re.sub(r"\D", "", str(text or ""))
    return digits[-10:] if len(digits) >= 10 else ""


def name_core(text):
    """Distinctive words in a facility name: 'Bellhaven Meadows of Findlay' -> {'meadows','findlay'}"""
    text = clean(text)
    for phrase in BRAND_PHRASES:
        text = text.replace(phrase, " ")
    return {w for w in text.split() if w not in BRANDS and w not in GENERIC}


def ratio(a, b):
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def name_similarity(a, b):
    """0..1. Token overlap on distinctive words, with a fuzzy fallback for typos."""
    core_a, core_b = name_core(a), name_core(b)
    if not core_a or not core_b:
        return ratio(clean(a), clean(b))
    overlap = len(core_a & core_b) / len(core_a | core_b)
    fuzzy = ratio(" ".join(sorted(core_a)), " ".join(sorted(core_b)))
    return max(overlap, fuzzy)


def same_text(a, b):
    return clean(a) == clean(b)
