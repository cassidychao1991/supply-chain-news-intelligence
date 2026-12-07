"""Data Contract v1.4, L1 rules (copied from contract_v1/scripts/contract_v1.py on 2026-10-23 and updated:
reporting timezone America/Los_Angeles (section 2.1) and the signal spelled "Lead Time" (v1.4)).

The contract's own rules for L1: dates (4.5), market_effect (4.1), the signal_type spelling (4.2),
timeframe and lifecycle_status (4.3), driver_class (4.6),
magnitude_text, reference_period and source_name. What rule 4.4 takes from the
Keyword Master (categories, product terms, suppliers) is read by taxonomy.py.
"""
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pandas as pd

UTC = timezone.utc
REPORTING_TZ = ZoneInfo("America/Los_Angeles")   # Data Contract v1.4, section 2.1

# --------------------------------------------------------------------------- 4.5 dates
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"


def parse_publication_date(value):
    """Return (utc datetime, precision, format label) for one raw publication_date."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None, None, None
    text = str(value).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        y, m, d = map(int, text.split("-"))
        return datetime(y, m, d, tzinfo=UTC), "day", "YYYY-MM-DD"
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:      # 4th format seen in the full run: no offset given
            return parsed.replace(tzinfo=UTC), "datetime", "ISO without offset (assumed UTC)"
        label = "ISO with Z" if text.endswith("Z") else "ISO with offset"
        return parsed.astimezone(UTC), "datetime", label
    except ValueError:
        pass
    match = re.fullmatch(rf"({MONTHS}) (\d{{1,2}}), (\d{{4}})", text)
    if match:                          # 5th format seen in the full run
        parsed = datetime.strptime(text, "%B %d, %Y")
        return parsed.replace(tzinfo=UTC), "day", "Month D, YYYY"
    return None, None, "unparsed"


def date_from_url(url):
    """Day-precision date embedded in a URL (same patterns as notebook Cell 4)."""
    for pattern in (r"/([12]\d{3})/(\d{2})/(\d{2})/", r"/([12]\d{3})(\d{2})(\d{2})[-_/]",
                    r"/([12]\d{3})-(\d{2})-(\d{2})[-_/]", r"/([12]\d{3})(\d{2})/(\d{2})/",
                    r"(?<!\d)(20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)"):
        match = re.search(pattern, url)
        if match:
            y, m, d = map(int, match.groups())
            try:
                return datetime(y, m, d, tzinfo=UTC)
            except ValueError:
                continue
    return None


def week_start(pub_utc, precision):
    """Monday of the publication week in the reporting timezone.

    A date-only value keeps its calendar day (shifting 00:00 UTC to Pacific
    time would move it to the previous day)."""
    if pub_utc is None:
        return None
    local_day = pub_utc.date() if precision == "day" else pub_utc.astimezone(REPORTING_TZ).date()
    return local_day - timedelta(days=local_day.weekday())


# --------------------------------------------------------------------------- 4.2 signal_type
LEAD_TIME = "Lead Time"
SIGNAL_TYPES = ["Price", LEAD_TIME, "Availability", "Capacity", "Lifecycle"]


def signal_type(raw_signal, evidence):
    """raw_signal with the lead-time value spelled as the contract's enum ("LeadTime" -> "Lead Time").
    The rule 4.2 relabel (Availability or Capacity -> Lead Time when the evidence names a lead time) was removed
    on 2026-10-31: it kept the direction, so "on allocation, lead times 24 to 52 weeks" (Availability Decreasing,
    tightening) became Lead Time Decreasing, easing; the model gives Lead Time itself since 03B-v2."""
    if str(raw_signal).replace(" ", "").lower() == "leadtime":
        return LEAD_TIME, "" if raw_signal == LEAD_TIME else f"spelled '{raw_signal}' in 03B"
    return raw_signal, ""


# --------------------------------------------------------------------------- 4.3 lifecycle / timeframe
LIFECYCLE_RULES = [   # first match wins, in the contract's order
    ("EOL", r"(?i)end[- ]of[- ]life|\bEOL\b|discontinu|phas(e|ed|es|ing)[- ]?out|obsolescen"),
    ("LTB", r"(?i)last[- ]time[- ]buy|\bLTB\b"),
    ("NRND", r"(?i)not recommended for new design|\bNRND\b"),
    ("Delay", r"(?i)\bdelay|postpon"),
    ("Launch", r"(?i)\blaunch|volume production|mass[- ]production"),
]
# Wordings found in the full run that the contract's keyword list does not cover.
LIFECYCLE_ADDITIONS = [
    ("LTB", r"(?i)order deadline|final shipments?|last orders?"),
    ("EOL", r"(?i)\b(end|halt|stop)\w*( of)? production"),
    ("Launch", r"(?i)mass[- ]produced"),
]


def lifecycle_status(sig_type, evidence):
    if sig_type != "Lifecycle":
        return None
    for status, pattern in LIFECYCLE_RULES + LIFECYCLE_ADDITIONS:
        if re.search(pattern, str(evidence)):
            return status
    return "Unknown"


def lifecycle_status_contract_only(sig_type, evidence):
    """The same rule with only the contract's keywords (to measure what the additions change)."""
    if sig_type != "Lifecycle":
        return None
    return next((status for status, pattern in LIFECYCLE_RULES if re.search(pattern, str(evidence))), "Unknown")


FUTURE_MARKER = re.compile(
    r"(?i)\bwill\b|expected to|\bplan(s|ned|ning)? to\b|forecast|\bto rise\b|next year|\bby 20\d{2}\b")


def period_end(reference_period):
    """(year, quarter) at which a reference period ends, e.g. 4Q25 -> (2025, 4)."""
    if not reference_period:
        return None
    match = re.fullmatch(r"([1-4])Q(\d{2})", reference_period)
    if match:
        return 2000 + int(match.group(2)), int(match.group(1))
    match = re.fullmatch(r"([12])H(\d{2})", reference_period)
    if match:
        return 2000 + int(match.group(2)), 2 * int(match.group(1))
    if re.fullmatch(r"20\d{2}", reference_period):
        return int(reference_period), 4
    return None


def timeframe(evidence, reference_period, pub_utc):
    if FUTURE_MARKER.search(str(evidence)):
        return "Forward"
    end = period_end(reference_period)
    if end and pub_utc is not None and end > (pub_utc.year, (pub_utc.month - 1) // 3 + 1):
        return "Forward"
    return "Current"


# --------------------------------------------------------------------------- 4.3 Historical (2026-10-29)
HISTORICAL_DAYS = 45      # a period that ended more than 45 days before publication is past, not current
_MONTH_NUM = {m[:3].lower(): i for i, m in enumerate(MONTHS.split("|"), start=1)}
_ORDINAL = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4}
_YEAR = r"(?:20)?(\d{2})"


def _month_range(year, first, last):
    from datetime import date
    end = date(year + (last == 12), last % 12 + 1, 1) - timedelta(days=1)
    return date(year, first, 1), end


def _full_year(two_or_four):
    value = int(two_or_four)
    return value if value > 1000 else 2000 + value


def period_range(text, pub_day, frame=None):
    """reference_period text -> (first day, last day), or None when it cannot be read (fiscal periods,
    durations such as "three years"). A period without a year takes the publication year, moved to the
    previous year when the model calls the record Current and that period would start after publication,
    or to the next year when the model calls it Forward and it would have ended before publication ("Q2"
    in October: this year's Q2 if Current, next year's if Forward). Several periods give their union."""
    from datetime import date
    if not isinstance(text, str) or not text.strip() or pub_day is None:
        return None
    t = text.lower().replace("\u2013", "-")
    if re.search(r"\bfiscal\b|\bfy\s?\d|\b(?:years?|months?|weeks?|quarters?)\b(?! of\b)(?<!last year)(?<!next year)(?<!this year)", t) \
            and not re.search(r"(?:last|next|this) year|half of the year|end of the year", t):
        return None
    year = pub_day.year
    spans = []

    def undated(first, last, y=None):
        lo, hi = _month_range(y if y is not None else year, first, last)
        if y is None and frame == "Current" and lo > pub_day:
            lo, hi = _month_range(year - 1, first, last)
        elif y is None and frame == "Forward" and hi < pub_day:
            lo, hi = _month_range(year + 1, first, last)
        spans.append((lo, hi))

    for q, y in re.findall(r"\b([1-4])q\s?" + _YEAR + r"\b", t) + re.findall(r"\bq([1-4])\s?(?:20)?(\d{2})\b", t):
        spans.append(_month_range(2000 + int(y), 3 * int(q) - 2, 3 * int(q)))
    for word, y in re.findall(r"\b(first|second|third|fourth|1st|2nd|3rd|4th) quarter(?: of)?\s*(20\d{2})?", t):
        q = _ORDINAL[word]
        undated(3 * q - 2, 3 * q, int(y) if y else None)
    for q in re.findall(r"\bq([1-4])\b(?!\s?(?:20)?\d{2})", t):
        undated(3 * int(q) - 2, 3 * int(q))
    for h, y in re.findall(r"\b([12])h\s?" + _YEAR + r"\b", t) + re.findall(r"\bh([12])\s?(?:20)?(\d{2})\b", t):
        spans.append(_month_range(2000 + int(y), 6 * int(h) - 5, 6 * int(h)))
    for word, y in re.findall(r"\b(first|second) half(?: of)?(?: the year)?\s*(20\d{2})?", t):
        h = _ORDINAL[word]
        undated(6 * h - 5, 6 * h, int(y) if y else None)
    for mon, day, y in re.findall(r"\b(" + MONTHS.lower().replace("|", "|") + r"|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\.?"
                                  r"(?:\s+(\d{1,2})(?:st|nd|rd|th)?)?,?\s*(20\d{2})?\b", t):
        m = _MONTH_NUM[mon[:3]]
        if day and not y:
            d = date(year, m, int(day))
            if frame == "Current" and d > pub_day:
                d = date(year - 1, m, int(day))
            elif frame == "Forward" and d < pub_day:
                d = date(year + 1, m, int(day))
            spans.append((d, d))
        elif day:
            spans.append((date(int(y), m, int(day)),) * 2)
        else:
            undated(m, m, int(y) if y else None)
    for part, y in re.findall(r"\b(early|mid|late|end of|the end of|toward the end of)[- ]+(20\d{2}|last year|this year|next year)", t):
        y = {"last year": year - 1, "this year": year, "next year": year + 1}.get(y) or int(y)
        first, last = {"early": (1, 4), "mid": (5, 8), "late": (9, 12)}.get(part, (10, 12))
        spans.append(_month_range(y, first, last))
    if not spans:
        for y in re.findall(r"\b(20[0-4]\d)\b", t):
            spans.append(_month_range(int(y), 1, 12))
        for word, offset in (("last year", -1), ("this year", 0), ("next year", 1)):
            if word in t:
                spans.append(_month_range(year + offset, 1, 12))
    if not spans:
        return None
    return min(lo for lo, _ in spans), max(hi for _, hi in spans)


def timeframe_with_period(frame, span, pub_day, evidence="", period_text=""):
    """Rule 4.3 (2026-10-29): Historical when the reference period ended more than HISTORICAL_DAYS before
    publication; Forward when a record called Current refers to a period that starts after publication.
    A period the evidence gives as a start ("since July 2026") is ongoing, never Historical.
    Returns (timeframe, decided by)."""
    if span is None or pub_day is None:
        return frame, "model" if frame else None
    start, end = span
    ongoing = bool(period_text) and re.search(r"(?i)\b(?:since|from)\s+(?:the\s+)?" + re.escape(period_text), str(evidence))
    if end < pub_day - timedelta(days=HISTORICAL_DAYS) and not ongoing:
        return "Historical", f"period ended {(pub_day - end).days} days before publication"
    if frame == "Current" and start > pub_day:
        return "Forward", "period starts after publication"
    return frame, "model"


# --------------------------------------------------------------------------- 4.1 market_effect
EFFECT = {
    "Price":        {"Increasing": "Tightening", "Decreasing": "Easing"},
    LEAD_TIME:      {"Increasing": "Tightening", "Decreasing": "Easing"},
    "Availability": {"Increasing": "Easing",     "Decreasing": "Tightening"},
    "Capacity":     {"Decreasing": "Tightening"},      # Increasing = Neutral: new supply is future
}


def market_effect(sig_type, raw_direction, life_status):
    if sig_type == "Lifecycle":
        return "Tightening" if life_status in ("EOL", "LTB", "NRND", "Delay") else "Neutral"
    return EFFECT.get(sig_type, {}).get(raw_direction, "Neutral")


# --------------------------------------------------------------------------- 4.6 driver_class
UNKNOWN_DRIVER = "Unknown"
DRIVER_KEYWORDS = {   # the contract's lists, in its order; a tie goes to the class listed first
    "Demand": r"\bAI\b|\bEVs?\b|(?i:\bservers?\b|data cent(?:er|re)s?|\borders\b|automotive|\bindustrial\b|\benterprise\b|consumer electronics)",
    "Supply_Capacity": r"(?i)capacity|\boutput\b|\bbooked\b|sold out|inventor(?:y|ies)|allocation|phas(?:e|ed|ing)[- ]out",
    "Technology_Manufacturing": r"(?i)process nodes?|\b\d+(?:\.\d+)?\s?nm\b|\b\d+[- ]nanometer|\bwafers?\b|\bfoundr(?:y|ies)\b|\bfabs?\b|"
                                r"advanced packaging|\bcowos\b|\bchiplets?\b|\byields?\b|\bIDMs?\b|\bfabless\b|\bOSATs?\b",
    "Raw_Material": r"(?i)copper|silver|\bgold\b|rare earths?|gallium|germanium|quartz|chemicals?|\bsilicon\b|ruthenium|antimony",
    "Geopolitical_Trade": r"(?i)tariffs?|export controls?|sanctions?|section 232|chips act",
}
# v1.4 additions (Data Contract v1.4, rule 4.6): phrasings found in pilot run 2a530d62 that the lists above missed.
# Bare "demand" is left out on purpose: it appears in most supply sentences ("supply and demand").
DRIVER_KEYWORDS_V14 = {
    "Demand": r"(?i:(?:strong|booming|rising|surging|robust|growing|customer|end[- ]market|weak|soft|sluggish)\w* (?:\w+ ){0,2}demand"
              r"|demand (?:is |has |remains )?(?:exceed|outpac|outstrip|ris|surg|grow|weak|soft|slow|declin)\w*"
              r"|artificial intelligence|purchasing momentum|notebooks?|smartphones?|edge computing|high-performance computing|\bHPC\b)",
    "Supply_Capacity": r"(?i:supply[- ](?:is |remains )?constrain(?:ed|ts?)|supply challenges|shortages?|tight(?:er|ening)? supply|become tighter"
                       r"|production cuts?|(?:reduc|cut|scal)\w* (?:back )?production|exit(?:ing)? the market|already (?:been )?committed"
                       r"|volume (?:production|shipments?)|workforce|workers)",
    "Technology_Manufacturing": r"\bN\d[A-Z]{0,2}\b|(?i:advanced nodes?|architecture|technical challenges)",
    "Geopolitical_Trade": r"(?i:export bans?|bann(?:ed|ing) exports?|government[- ]backed|subsid(?:y|ies)|trade restrictions?)",
}
for _name, _extra in DRIVER_KEYWORDS_V14.items():
    DRIVER_KEYWORDS[_name] = f"(?:{DRIVER_KEYWORDS[_name]})|{_extra}" if not DRIVER_KEYWORDS[_name].startswith("(?i)") \
        else "(?i)(?:" + DRIVER_KEYWORDS[_name][4:] + ")|" + _extra
DRIVER_CLASSES = list(DRIVER_KEYWORDS) + [UNKNOWN_DRIVER]


def driver_hits(text):
    if text is None or (isinstance(text, float) and pd.isna(text)):
        return None
    hits = {name: len(re.findall(pattern, str(text))) for name, pattern in DRIVER_KEYWORDS.items()}
    return max(hits, key=lambda name: hits[name]) if max(hits.values()) > 0 else None


def driver_class(raw_driver, evidence, sig_type):
    """(driver_class, what decided it). Keyword hits on raw_driver, then evidence; most hits wins."""
    found = driver_hits(raw_driver)
    if found:
        return found, "raw_driver"
    found = driver_hits(evidence)
    if found == "Supply_Capacity" and sig_type in ("Capacity", "Availability"):
        return UNKNOWN_DRIVER, "evidence restates the signal"      # signal versus driver
    return (found, "evidence") if found else (UNKNOWN_DRIVER, "no keyword")


# --------------------------------------------------------------------------- magnitude / period
MAGNITUDE = re.compile(
    r"[+\-−]?\d+(?:\.\d+)?\s?(?:–|-|to)\s?\d+(?:\.\d+)?\s?(?:%|percent)"
    r"|[+\-−]?\d+(?:\.\d+)?\s?(?:%|percent)"
    r"|(?:US|NT|S)?\$\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:trillion|billion|million|bn|mn))?"
    r"|\b\d{1,2}\s?(?:–|-|to)\s?\d{1,2}\s?weeks?\b|\b\d{1,2}\s?weeks?\b")
PERIOD = re.compile(r"\b([1-4])Q\s?(?:20)?(\d{2})\b|\bQ([1-4])\s?(?:20)?(\d{2})\b|\b([12])H\s?(?:20)?(\d{2})\b"
                    r"|\bH([12])\s?(?:20)?(\d{2})\b|\b(20[1-3]\d)\b")


def magnitude_text(evidence):
    match = MAGNITUDE.search(str(evidence))
    return match.group(0).strip() if match else None


def reference_period(evidence):
    match = PERIOD.search(str(evidence))
    if not match:
        return None
    q1, y1, q2, y2, h1, yh1, h2, yh2, year = match.groups()
    if q1:
        return f"{q1}Q{y1}"
    if q2:
        return f"{q2}Q{y2}"
    if h1 or h2:
        return f"{h1 or h2}H{yh1 or yh2}"
    return year


# --------------------------------------------------------------------------- source_name
def normalise(text):
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def build_source_lookup(registry):
    """domain -> list of Source_Organization names from the Citation Census."""
    lookup = {}
    for _, row in registry.iterrows():
        for domain in str(row["Linked_Domains"]).split(","):
            domain = domain.strip().lower()
            if domain and domain != "nan":
                lookup.setdefault(domain, []).append(row["Source_Organization"])
    return lookup


def source_name(raw_source, source_url, lookup):
    domain = re.sub(r"^(www|m)\.", "", urlparse(str(source_url)).netloc.lower())
    names = lookup.get(domain, [])
    if len(names) == 1:
        return names[0]
    for name in names:   # shared domain: the page's own site name decides
        if normalise(name) and (normalise(name) in normalise(raw_source) or normalise(name) in normalise(domain)):
            return name
    return names[0] if names else str(raw_source)
