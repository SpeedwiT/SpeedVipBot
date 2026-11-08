"""Automatic country detection for VPN configs — from the inbound name, config link or host.

Panels almost always put the country (a flag emoji, a name, or a code) in the inbound/config
remark, so we read it from there first; otherwise we fall back to the host's leading label
(e.g. ``de.example.com`` → Germany). Everything is best-effort and never raises.

    cc, name_fa, flag = detect("🇩🇪 Reality-Germany", host="de.speedit.ir")
    #   -> ("de", "آلمان", "🇩🇪")
"""

from __future__ import annotations

import re

# ISO-3166 alpha-2 → (Persian name, English name). Common VPN server locations.
COUNTRIES: dict[str, tuple[str, str]] = {
    "ir": ("ایران", "Iran"), "de": ("آلمان", "Germany"), "nl": ("هلند", "Netherlands"),
    "fr": ("فرانسه", "France"), "gb": ("انگلیس", "United Kingdom"), "uk": ("انگلیس", "United Kingdom"),
    "us": ("آمریکا", "United States"), "ca": ("کانادا", "Canada"), "fi": ("فنلاند", "Finland"),
    "se": ("سوئد", "Sweden"), "no": ("نروژ", "Norway"), "dk": ("دانمارک", "Denmark"),
    "pl": ("لهستان", "Poland"), "ru": ("روسیه", "Russia"), "tr": ("ترکیه", "Turkey"),
    "ae": ("امارات", "UAE"), "qa": ("قطر", "Qatar"), "om": ("عمان", "Oman"),
    "sa": ("عربستان", "Saudi Arabia"), "kw": ("کویت", "Kuwait"), "bh": ("بحرین", "Bahrain"),
    "at": ("اتریش", "Austria"), "ch": ("سوئیس", "Switzerland"), "it": ("ایتالیا", "Italy"),
    "es": ("اسپانیا", "Spain"), "pt": ("پرتغال", "Portugal"), "be": ("بلژیک", "Belgium"),
    "ie": ("ایرلند", "Ireland"), "ro": ("رومانی", "Romania"), "bg": ("بلغارستان", "Bulgaria"),
    "cz": ("چک", "Czechia"), "sk": ("اسلواکی", "Slovakia"), "hu": ("مجارستان", "Hungary"),
    "gr": ("یونان", "Greece"), "ua": ("اوکراین", "Ukraine"), "lt": ("لیتوانی", "Lithuania"),
    "lv": ("لتونی", "Latvia"), "ee": ("استونی", "Estonia"), "md": ("مولداوی", "Moldova"),
    "rs": ("صربستان", "Serbia"), "hr": ("کرواسی", "Croatia"), "is": ("ایسلند", "Iceland"),
    "jp": ("ژاپن", "Japan"), "kr": ("کره", "South Korea"), "sg": ("سنگاپور", "Singapore"),
    "hk": ("هنگ‌کنگ", "Hong Kong"), "tw": ("تایوان", "Taiwan"), "cn": ("چین", "China"),
    "in": ("هند", "India"), "id": ("اندونزی", "Indonesia"), "my": ("مالزی", "Malaysia"),
    "th": ("تایلند", "Thailand"), "vn": ("ویتنام", "Vietnam"), "au": ("استرالیا", "Australia"),
    "nz": ("نیوزیلند", "New Zealand"), "br": ("برزیل", "Brazil"), "ar": ("آرژانتین", "Argentina"),
    "mx": ("مکزیک", "Mexico"), "za": ("آفریقای جنوبی", "South Africa"), "eg": ("مصر", "Egypt"),
    "il": ("اسرائیل", "Israel"), "am": ("ارمنستان", "Armenia"), "ge": ("گرجستان", "Georgia"),
    "az": ("آذربایجان", "Azerbaijan"), "kz": ("قزاقستان", "Kazakhstan"), "pk": ("پاکستان", "Pakistan"),
    "iq": ("عراق", "Iraq"), "cy": ("قبرس", "Cyprus"), "lu": ("لوکزامبورگ", "Luxembourg"),
    "md5": ("", ""),  # guard (never matched)
}
COUNTRIES.pop("md5", None)

# Extra names/words that map to a code (Persian + English synonyms, lowercase).
ALIASES: dict[str, str] = {
    "iran": "ir", "ایران": "ir", "germany": "de", "german": "de", "آلمان": "de", "deutschland": "de",
    "netherlands": "nl", "holland": "nl", "هلند": "nl", "dutch": "nl", "amsterdam": "nl",
    "france": "fr", "فرانسه": "fr", "paris": "fr", "england": "gb", "britain": "gb", "london": "gb",
    "انگلیس": "gb", "بریتانیا": "gb", "usa": "us", "america": "us", "united states": "us",
    "آمریکا": "us", "امریکا": "us", "canada": "ca", "کانادا": "ca", "finland": "fi", "فنلاند": "fi",
    "helsinki": "fi", "sweden": "se", "سوئد": "se", "stockholm": "se", "norway": "no", "نروژ": "no",
    "denmark": "dk", "دانمارک": "dk", "poland": "pl", "لهستان": "pl", "warsaw": "pl",
    "russia": "ru", "روسیه": "ru", "moscow": "ru", "turkey": "tr", "turkiye": "tr", "ترکیه": "tr",
    "istanbul": "tr", "استانبول": "tr", "emirates": "ae", "dubai": "ae", "امارات": "ae", "دبی": "ae",
    "uae": "ae", "qatar": "qa", "قطر": "qa", "oman": "om", "عمان": "om", "austria": "at", "اتریش": "at",
    "vienna": "at", "switzerland": "ch", "سوئیس": "ch", "zurich": "ch", "italy": "it", "ایتالیا": "it",
    "spain": "es", "اسپانیا": "es", "portugal": "pt", "پرتغال": "pt", "belgium": "be", "بلژیک": "be",
    "ireland": "ie", "ایرلند": "ie", "romania": "ro", "رومانی": "ro", "bulgaria": "bg", "بلغارستان": "bg",
    "czech": "cz", "czechia": "cz", "چک": "cz", "slovakia": "sk", "hungary": "hu", "مجارستان": "hu",
    "greece": "gr", "یونان": "gr", "ukraine": "ua", "اوکراین": "ua", "lithuania": "lt", "لیتوانی": "lt",
    "latvia": "lv", "estonia": "ee", "استونی": "ee", "serbia": "rs", "صربستان": "rs",
    "japan": "jp", "ژاپن": "jp", "tokyo": "jp", "korea": "kr", "کره": "kr", "singapore": "sg",
    "سنگاپور": "sg", "hongkong": "hk", "hong kong": "hk", "هنگ کنگ": "hk", "هنگ‌کنگ": "hk",
    "taiwan": "tw", "تایوان": "tw", "china": "cn", "چین": "cn", "india": "in", "هند": "in",
    "indonesia": "id", "اندونزی": "id", "malaysia": "my", "مالزی": "my", "thailand": "th", "تایلند": "th",
    "vietnam": "vn", "ویتنام": "vn", "australia": "au", "استرالیا": "au", "sydney": "au",
    "brazil": "br", "برزیل": "br", "mexico": "mx", "مکزیک": "mx", "egypt": "eg", "مصر": "eg",
    "israel": "il", "اسرائیل": "il", "armenia": "am", "ارمنستان": "am", "georgia": "ge", "گرجستان": "ge",
    "azerbaijan": "az", "آذربایجان": "az", "kazakhstan": "kz", "قزاقستان": "kz", "pakistan": "pk",
    "پاکستان": "pk", "iraq": "iq", "عراق": "iq", "cyprus": "cy", "قبرس": "cy", "luxembourg": "lu",
}

_WORD = re.compile(r"[a-z؀-ۿ]{2,}")


def flag(cc: str) -> str:
    """Flag emoji for a 2-letter country code (regional-indicator pair), or 🏳 if unknown."""
    cc = (cc or "").strip().lower()
    if len(cc) == 2 and cc.isascii() and cc.isalpha():
        return chr(0x1F1E6 + ord(cc[0]) - 97) + chr(0x1F1E6 + ord(cc[1]) - 97)
    return "🏳"


def name_fa(cc: str) -> str:
    return COUNTRIES.get((cc or "").lower(), ("", ""))[0]


def _flag_to_cc(text: str) -> str:
    """If the text contains a flag emoji (two regional indicators), return its country code."""
    ris = [ord(ch) - 0x1F1E6 for ch in text if 0x1F1E6 <= ord(ch) <= 0x1F1FF]
    if len(ris) >= 2:
        cc = chr(97 + ris[0]) + chr(97 + ris[1])
        return cc if cc in COUNTRIES or _valid_cc(cc) else ""
    return ""


def _valid_cc(cc: str) -> bool:
    return len(cc) == 2 and cc.isascii() and cc.isalpha()


def detect(text: str | None, host: str = "") -> tuple[str, str, str]:
    """Best-effort country of a config. Returns (cc, persian_name, flag_emoji).

    Order: flag emoji in the remark → a known country word/code in the remark → the host's
    leading label. ('', '', '🏳') when nothing matches.
    """
    text = str(text or "")
    # 1) flag emoji
    cc = _flag_to_cc(text)
    if cc:
        return cc, name_fa(cc) or COUNTRIES.get(cc, ("", ""))[0], flag(cc)
    low = text.lower()
    # 2) multi-word aliases (e.g. "hong kong", "united states")
    for alias, code in ALIASES.items():
        if " " in alias and alias in low:
            return code, name_fa(code), flag(code)
    # 3) single words / codes in the remark
    for w in _WORD.findall(low):
        if w in COUNTRIES:
            return w, name_fa(w), flag(w)
        if w in ALIASES:
            code = ALIASES[w]
            return code, name_fa(code), flag(code)
    # 4) host leading label (de.example.com, us1.host.net)
    label = (host or "").strip().lower().split(".", 1)[0]
    label = re.sub(r"[0-9_-]+$", "", label)  # drop trailing digits (us1 -> us)
    if label in COUNTRIES:
        return label, name_fa(label), flag(label)
    if label in ALIASES:
        code = ALIASES[label]
        return code, name_fa(code), flag(code)
    return "", "", "🏳"
