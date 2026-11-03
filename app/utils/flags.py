"""Map a country name (Persian or English) to its flag emoji, for the virtual-number shop.

The product title in the virtual-number category is a country name (e.g. «آمریکا», "USA"), so the
shop can show a flag next to each one automatically. Unknown names fall back to a neutral globe.
"""

from __future__ import annotations

# Persian and English names -> ISO-3166 alpha-2. Kept lowercase/normalised at lookup time.
_NAMES: dict[str, str] = {
    # very common for virtual numbers
    "آمریکا": "us", "امریکا": "us", "ایالات متحده": "us", "usa": "us", "us": "us", "united states": "us",
    "انگلیس": "gb", "انگلستان": "gb", "بریتانیا": "gb", "uk": "gb", "gb": "gb", "england": "gb", "united kingdom": "gb",
    "کانادا": "ca", "canada": "ca",
    "آلمان": "de", "المان": "de", "germany": "de",
    "فرانسه": "fr", "france": "fr",
    "هلند": "nl", "netherlands": "nl",
    "روسیه": "ru", "russia": "ru",
    "اوکراین": "ua", "ukraine": "ua",
    "لهستان": "pl", "poland": "pl",
    "ایتالیا": "it", "italy": "it",
    "اسپانیا": "es", "spain": "es",
    "سوئد": "se", "sweden": "se",
    "فنلاند": "fi", "finland": "fi",
    "نروژ": "no", "norway": "no",
    "دانمارک": "dk", "denmark": "dk",
    "سوئیس": "ch", "switzerland": "ch",
    "اتریش": "at", "austria": "at",
    "بلژیک": "be", "belgium": "be",
    "پرتغال": "pt", "portugal": "pt",
    "یونان": "gr", "greece": "gr",
    "رومانی": "ro", "romania": "ro",
    "مجارستان": "hu", "hungary": "hu",
    "چک": "cz", "czech": "cz", "جمهوری چک": "cz",
    "ترکیه": "tr", "turkey": "tr", "türkiye": "tr",
    "آذربایجان": "az", "azerbaijan": "az",
    "گرجستان": "ge", "georgia": "ge",
    "ارمنستان": "am", "armenia": "am",
    "قزاقستان": "kz", "kazakhstan": "kz",
    "ازبکستان": "uz", "uzbekistan": "uz",
    "امارات": "ae", "uae": "ae", "امارات متحده عربی": "ae",
    "عربستان": "sa", "saudi": "sa", "saudi arabia": "sa",
    "قطر": "qa", "qatar": "qa",
    "کویت": "kw", "kuwait": "kw",
    "عمان": "om", "oman": "om",
    "بحرین": "bh", "bahrain": "bh",
    "عراق": "iq", "iraq": "iq",
    "ایران": "ir", "iran": "ir",
    "اسرائیل": "il", "israel": "il",
    "مصر": "eg", "egypt": "eg",
    "نیجریه": "ng", "nigeria": "ng",
    "آفریقای جنوبی": "za", "south africa": "za",
    "کنیا": "ke", "kenya": "ke",
    "غنا": "gh", "ghana": "gh",
    "مراکش": "ma", "morocco": "ma",
    "الجزایر": "dz", "algeria": "dz",
    "ماداگاسکار": "mg", "madagascar": "mg",
    "هند": "in", "india": "in",
    "پاکستان": "pk", "pakistan": "pk",
    "بنگلادش": "bd", "bangladesh": "bd",
    "سریلانکا": "lk", "sri lanka": "lk",
    "چین": "cn", "china": "cn",
    "هنگ کنگ": "hk", "hongkong": "hk", "hong kong": "hk",
    "ژاپن": "jp", "japan": "jp",
    "کره": "kr", "کره جنوبی": "kr", "korea": "kr", "south korea": "kr",
    "تایوان": "tw", "taiwan": "tw",
    "ویتنام": "vn", "vietnam": "vn",
    "تایلند": "th", "thailand": "th",
    "اندونزی": "id", "indonesia": "id",
    "مالزی": "my", "malaysia": "my",
    "سنگاپور": "sg", "singapore": "sg",
    "فیلیپین": "ph", "philippines": "ph",
    "کامبوج": "kh", "cambodia": "kh",
    "میانمار": "mm", "myanmar": "mm",
    "استرالیا": "au", "australia": "au",
    "نیوزیلند": "nz", "new zealand": "nz",
    "برزیل": "br", "brazil": "br",
    "آرژانتین": "ar", "argentina": "ar",
    "شیلی": "cl", "chile": "cl",
    "کلمبیا": "co", "colombia": "co",
    "پرو": "pe", "peru": "pe",
    "مکزیک": "mx", "mexico": "mx",
    "کاستاریکا": "cr", "costa rica": "cr",
    "ونزوئلا": "ve", "venezuela": "ve",
    "بولیوی": "bo", "bolivia": "bo",
    "اکوادور": "ec", "ecuador": "ec",
    "پاراگوئه": "py", "paraguay": "py",
    "اروگوئه": "uy", "uruguay": "uy",
}

GLOBE = "🌐"


def _to_emoji(code: str) -> str:
    """ISO alpha-2 -> regional-indicator flag emoji."""
    code = code.strip().lower()
    if len(code) != 2 or not code.isalpha():
        return GLOBE
    return "".join(chr(0x1F1E6 + (ord(ch) - ord("a"))) for ch in code)


def flag_emoji(name: str | None) -> str:
    """Flag for a country name (Persian/English), or the globe when unknown.

    Already contains a flag emoji? keep it. ISO alpha-2 code? use it. Otherwise look the name up,
    trying the whole string and then its first word (e.g. «آمریکا (AT&T)» -> آمریکا)."""
    if not name:
        return GLOBE
    raw = name.strip()
    # if the title already starts with a flag emoji, reuse it
    if raw and ord(raw[0]) in range(0x1F1E6, 0x1F200):
        return raw[:2] if len(raw) >= 2 and ord(raw[1]) in range(0x1F1E6, 0x1F200) else GLOBE
    key = raw.casefold()
    if key in _NAMES:
        return _to_emoji(_NAMES[key])
    if len(key) == 2 and key.isalpha():
        return _to_emoji(key)
    first = key.replace("(", " ").replace("-", " ").replace("،", " ").split()
    if first and first[0] in _NAMES:
        return _to_emoji(_NAMES[first[0]])
    return GLOBE
