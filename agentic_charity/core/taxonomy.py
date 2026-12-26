from babel import Locale

_LOCALE = Locale("en")

# Aligned with humanitarian clusters, plus reconstruction and livelihoods.
SECTORS = ["food", "health", "shelter", "wash", "education", "protection",
           "reconstruction", "livelihoods", "logistics", "other"]

# OECD DAC purpose code prefixes used by IATI, longest prefix first.
DAC_PREFIXES = {
    "72040": "food", "72010": "shelter", "72050": "logistics", "73010": "reconstruction",
    "151": "protection", "152": "protection", "160": "protection",
    "11": "education", "12": "health", "13": "health", "14": "wash",
    "21": "logistics", "31": "livelihoods", "32": "livelihoods", "24": "livelihoods",
    "52": "food",
}


def sector_from_dac(code: str) -> str:
    for prefix in sorted(DAC_PREFIXES, key=len, reverse=True):
        if code.startswith(prefix):
            return DAC_PREFIXES[prefix]
    return "other"


def _codes() -> set[str]:
    return {c for c in _LOCALE.territories if len(c) == 2 and c.isalpha()} - {"EU", "EZ", "UN", "ZZ", "XA", "XB", "QO"}


COUNTRIES = _codes()


def country_name(code: str) -> str:
    return _LOCALE.territories.get(code, code)


def country_choices() -> list[tuple[str, str]]:
    return sorted(((c, country_name(c)) for c in COUNTRIES), key=lambda x: x[1])
