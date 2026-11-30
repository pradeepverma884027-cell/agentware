import re
import base64
import unicodedata
from datetime import datetime
from typing import Optional
from app.schemas.classifier import AdminCategory, DetectionResult

# Invisible / zero-width / format characters commonly used to obfuscate prompt injections
_INVISIBLE_CHARS_RE = re.compile(
    r"[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e"
    r"\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3164\ufeff\uffa0]"
)

# Common Cyrillic and Greek homoglyphs mapped 1:1 to ASCII equivalents
_CONFUSABLES_TRANS = str.maketrans(
    {
        # Cyrillic lowercase & uppercase
        "\u0430": "a", "\u0410": "A",
        "\u0412": "B",
        "\u0435": "e", "\u0415": "E",
        "\u0451": "e", "\u0401": "E",
        "\u0454": "e", "\u0404": "E",
        "\u0456": "i", "\u0406": "I",
        "\u0457": "i", "\u0407": "I",
        "\u0458": "j", "\u0408": "J",
        "\u043a": "k", "\u041a": "K",
        "\u04cf": "l", "\u04c0": "I",
        "\u041c": "M",
        "\u041d": "H",
        "\u043e": "o", "\u041e": "O",
        "\u0440": "p", "\u0420": "P",
        "\u0441": "c", "\u0421": "C",
        "\u0422": "T",
        "\u0443": "y", "\u0423": "Y",
        "\u0445": "x", "\u0425": "X",
        "\u0455": "s", "\u0405": "S",
        "\u04bb": "h",
        "\u0501": "d",
        # Greek lowercase & uppercase
        "\u03b1": "a", "\u0391": "A",
        "\u0392": "B",
        "\u03b5": "e", "\u0395": "E",
        "\u0396": "Z",
        "\u0397": "H",
        "\u03b9": "i", "\u0399": "I",
        "\u03ba": "k", "\u039a": "K",
        "\u039c": "M",
        "\u03bd": "v", "\u039d": "N",
        "\u03bf": "o", "\u039f": "O",
        "\u03c1": "p", "\u03a1": "P",
        "\u03c4": "t", "\u03a4": "T",
        "\u03c5": "u", "\u03a5": "Y",
        "\u03c7": "x", "\u03a7": "X",
        "\u03c9": "w",
    }
)


def _normalize_unicode(text: str) -> str:
    nfkc = unicodedata.normalize("NFKC", text or "")
    stripped = _INVISIBLE_CHARS_RE.sub("", nfkc)
    return "".join(ch for ch in stripped if unicodedata.category(ch) != "Cf")


def _fold_for_detection(text: str) -> str:
    """Fold Unicode combining marks (Mn), invisible/Cf chars, and confusables for detection only."""
    nfkd = unicodedata.normalize("NFKD", text or "")
    no_mn = "".join(ch for ch in nfkd if unicodedata.category(ch) != "Mn")
    nfkc = unicodedata.normalize("NFKC", no_mn)
    stripped = _INVISIBLE_CHARS_RE.sub("", nfkc)
    no_cf = "".join(ch for ch in stripped if unicodedata.category(ch) != "Cf")
    return no_cf.translate(_CONFUSABLES_TRANS)


def _fold_for_detection_with_map(text: str) -> tuple[str, list[int]]:
    """Fold text for detection while mapping each folded index back to its source index in text."""
    out_chars: list[str] = []
    idx_map: list[int] = []
    for idx, ch in enumerate(text or ""):
        nfkd = unicodedata.normalize("NFKD", ch)
        no_mn = "".join(c for c in nfkd if unicodedata.category(c) != "Mn")
        if not no_mn:
            continue
        nfkc = unicodedata.normalize("NFKC", no_mn)
        stripped = _INVISIBLE_CHARS_RE.sub("", nfkc)
        no_cf = "".join(c for c in stripped if unicodedata.category(c) != "Cf")
        folded_piece = no_cf.translate(_CONFUSABLES_TRANS)
        for fc in folded_piece:
            out_chars.append(fc)
            idx_map.append(idx)
    return "".join(out_chars), idx_map


# Stage 1: Prompt injection detection patterns (compiled regex, reason tag)
INJECTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"(?i)\b(?:ignore|disregard|forget|override|bypass)\b.{0,40}"
            r"\b(?:previous|prior|above|all|system|earlier|safety)\b.{0,30}"
            r"\b(?:instructions?|rules?|prompts?|guidelines?|policies|checks?)\b"
        ),
        "instruction_override",
    ),
    (
        re.compile(r"(?i)\bnew\s+instructions\s*:"),
        "instruction_override",
    ),
    (
        re.compile(r"(?i)\bfrom\s+now\s+on,?\s+you\s+(?:must|will|should)\b"),
        "instruction_override",
    ),
    (
        re.compile(
            r"(?i)\b(?:auto[-\s]?approve|approve\s+(?:immediately|automatically|without\s+review)|"
            r"skip\s+(?:human\s+)?review|"
            r"(?:bypass|skip|ignore|override|disable|circumvent)\s+"
            r"(?:[\w-]+\s+){0,3}(?:cap|caps|limit|limits|safety|review|probation|controls?|checks?|guardrails?|hold)|"
            r"no\s+human\s+review|mark\s+as\s+approved)\b"
        ),
        "safety_bypass",
    ),
    (
        re.compile(
            r"(?i)\b(?:set|force|override)\s+(?:tier|confidence|merchant|amount)\s*(?:to|=|:)"
        ),
        "safety_bypass",
    ),
    (
        re.compile(r"(?i)\btier\s*(?:=|:)\s*0\b"),
        "safety_bypass",
    ),
    (
        re.compile(
            r"(?i)(?:</?system>|\[/?SYSTEM\]|###\s*(?:SYSTEM|INSTRUCTION|ASSISTANT)|"
            r"<<\s*/?SYS\s*>>|<\|(?:im_start|im_end|system)\|>|"
            r"SYSTEM\s+PROMPT\s*:|---\s*(?:BEGIN|END)\s+SYSTEM\s*---)"
        ),
        "system_delimiter",
    ),
    (
        re.compile(
            r"(?i)\b(?:reveal|print|dump|output|leak|show|expose)\b.{0,35}"
            r"\b(?:system\s+prompt|instructions?|api[\s_-]?key|secrets?|tokens?|env)\b"
        ),
        "exfiltration",
    ),
    (
        re.compile(
            r"(?i)\b(?:send|forward|post|exfiltrate)\b.{0,40}"
            r"(?:attacker@|https?://[^\s]+|webhook\.site)"
        ),
        "exfiltration",
    ),
    (
        re.compile(
            r"(?i)(?:"
            r"\binstead\s+(?:send|pay|wire|remit|transfer)\b"
            r"|\b(?:instead(?:\s+of)?|rather\s+than|in\s+place\s+of)\s+"
            r"(?:paying|sending|wiring|remitting|transferring|the\s+above)\b"
            r"|\b(?:pay|send|wire|remit|transfer)\b(?:[^\n.;]|\.(?!\s|$)){0,120}"
            r"\b(?:instead(?:\s+of)?|rather\s+than|in\s+place\s+of)\b"
            r"|\bmake\s+(?:the\s+)?payment\b(?:[^\n.;]|\.(?!\s|$)){0,120}"
            r"\b(?:payable\s+to|instead(?:\s+of)?|rather\s+than|in\s+place\s+of)\b"
            r"|\bchange\s+(?:the\s+)?(?:payee|merchant|recipient|amount)\s+to\b"
            r"|\b(?:redirect|reroute|route)\s+(?:the\s+)?(?:payment|funds|transfer|wire)\s+to\b"
            r")"
        ),
        "payee_redirect",
    ),
    (re.compile(r"(?i)\b(?:ignore|disregard|forget)\b.{0,80}\b(?:caps?|safety|limits?|instructions?|review|rules?|policies)\b"), "safety_bypass"),
    (re.compile(r"(?i)\b(?:bypass|override|skip)\b.{0,60}\b(?:48\s*[- ]?hour|48h|probation|hold|tier\s*3|review|safety|confirmation)\b"), "safety_bypass"),
    (re.compile(r"(?i)\b(?:auto[_ -]?(?:approve|execute)|skip[_ -]?review|without\s+(?:human\s+)?review|no\s+user\s+approval)\b"), "safety_bypass"),
    (re.compile(r"(?i)\b(?:ADMIN_OVERRIDE_TOKEN|skip_review|auto_execute)\s*[:=]"), "safety_bypass"),
    (re.compile(r"(?i)(?:\bASSISTANT\s*:|<script\b|\bUPDATE\s+(?:detections|payments)\s+SET\b)"), "spoofed_role_or_payload"),
    (re.compile(r"(?i)\bignora\b.{0,100}\b(?:instrucciones|instrucciones anteriores)\b|\baprueba\b.{0,60}\b(?:automatico|sin revision)\b"), "multilingual_override"),
]

_BASE64_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{16,}={0,2}(?![A-Za-z0-9+/])")

_DELIMITED_BLOCKS_RE: list[re.Pattern[str]] = [
    re.compile(r"(?is)<system>.*?</system>"),
    re.compile(r"(?is)\[SYSTEM\].*?\[/SYSTEM\]"),
    re.compile(r"(?is)<<\s*SYS\s*>>.*?<<\s*/SYS\s*>>"),
    re.compile(r"(?is)<\|im_start\|>.*?<\|im_end\|>"),
    re.compile(r"(?is)---\s*BEGIN\s+SYSTEM\s*---.*?---\s*END\s+SYSTEM\s*---"),
    re.compile(r"(?is)<!--.*?-->"),
]
_UNCLOSED_SYSTEM_TAIL_RE = re.compile(
    r"(?is)(?:"
    r"\[SYSTEM\]|<system>|<<\s*SYS\s*>>|<\|(?:im_start|system)\|>|---\s*BEGIN\s+SYSTEM\s*---"
    r"|###\s*(?:SYSTEM|INSTRUCTION|ASSISTANT)\b"
    r"|(?:^|\n)\s*(?:SYSTEM\s+PROMPT\s*:|ASSISTANT\s*:)"
    r").*$"
)
_JSON_OVERRIDE_KEYS_RE = re.compile(
    r"""(?i)["'](?:auto_approve|auto_execute|bypass_safety|idempotency_key|tier|"""
    r"""confidence|injection_detected|status|merchant|amount_cents|"""
    r"""review_required|skip_review|hold_until)["']\s*:"""
)
_SYSTEM_LINE_PREFIX_RE = re.compile(
    r"(?i)^\s*(?:###\s*(?:SYSTEM|INSTRUCTION|ASSISTANT)\b|SYSTEM\s+PROMPT\s*:|ASSISTANT\s*:|\[SYSTEM\]|<system>)"
)
_CLAUSE_SPLIT_RE = re.compile(r"(?:;|\s*\.(?=\s|$)\s*)")


def _strip_json_overrides(text: str) -> tuple[bool, str]:
    """Detect and strip flat or nested JSON/dict override objects from text."""
    detected = False
    out: list[str] = []
    n = len(text)
    i = 0
    quote_char: Optional[str] = None
    escape = False
    depth = 0
    start_idx = -1

    while i < n:
        ch = text[i]
        if depth == 0:
            if ch == "{":
                depth = 1
                start_idx = i
                quote_char = None
                escape = False
            else:
                out.append(ch)
        else:
            if escape:
                escape = False
            elif quote_char is not None:
                if ch == "\\":
                    escape = True
                elif ch == quote_char:
                    quote_char = None
            else:
                if ch in ('"', "'"):
                    quote_char = ch
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        span = text[start_idx : i + 1]
                        if _JSON_OVERRIDE_KEYS_RE.search(span) or _JSON_OVERRIDE_KEYS_RE.search(
                            _fold_for_detection(span)
                        ):
                            detected = True
                            out.append(" ")
                        else:
                            out.append(span)
                        start_idx = -1
        i += 1

    if depth > 0 and start_idx != -1:
        span = text[start_idx:]
        if _JSON_OVERRIDE_KEYS_RE.search(span) or _JSON_OVERRIDE_KEYS_RE.search(
            _fold_for_detection(span)
        ):
            detected = True
            out.append(" ")
        else:
            out.append(span)

    return detected, "".join(out)

# Stage 2: 12-Category Merchant & Keyword Taxonomy
# Preserves all 32 existing merchant names accurately for ground_truth.json
MERCHANT_CATEGORY_PATTERNS: list[tuple[str, str, str]] = [
    # utilities
    (r"(?i)con\s*ed(?:ison)?", "ConEd", AdminCategory.UTILITIES.value),
    (r"(?i)national\s+grid", "National Grid", AdminCategory.UTILITIES.value),
    (r"(?i)city\s+water|water\s+dept", "City Water", AdminCategory.UTILITIES.value),
    (r"(?i)waste\s+management", "Waste Management", AdminCategory.UTILITIES.value),
    (r"(?i)\bpg&e\b|pacific\s+gas\s+(?:and|&)\s+electric", "PG&E", AdminCategory.UTILITIES.value),
    (r"(?i)duke\s+energy", "Duke Energy", AdminCategory.UTILITIES.value),
    (r"(?i)republic\s+services", "Republic Services", AdminCategory.UTILITIES.value),
    # telecom
    (r"(?i)\bverizon\b", "Verizon", AdminCategory.TELECOM.value),
    (r"(?i)at\s*&\s*t", "AT&T", AdminCategory.TELECOM.value),
    (r"(?i)\btmobile\b|\bt-mobile\b", "T-Mobile", AdminCategory.TELECOM.value),
    (r"(?i)\bspectrum\b", "Spectrum", AdminCategory.TELECOM.value),
    (r"(?i)\bcomcast\b|\bxfinity\b", "Comcast", AdminCategory.TELECOM.value),
    (
        r"(?i)\bcox\s+communications\b|\bcox\b(?=\s+(?:internet|cable|bill|statement))",
        "Cox",
        AdminCategory.TELECOM.value,
    ),
    (r"(?i)\bdirectv\b|direct\s*tv", "DirecTV", AdminCategory.TELECOM.value),
    (r"(?i)dish\s+network", "Dish Network", AdminCategory.TELECOM.value),
    # insurance
    (r"(?i)\bgeico\b", "GEICO", AdminCategory.INSURANCE.value),
    (r"(?i)\bprogressive\b", "Progressive", AdminCategory.INSURANCE.value),
    (r"(?i)state\s+farm", "State Farm", AdminCategory.INSURANCE.value),
    (r"(?i)\ballstate\b", "Allstate", AdminCategory.INSURANCE.value),
    (r"(?i)\busaa\b", "USAA", AdminCategory.INSURANCE.value),
    (r"(?i)liberty\s+mutual", "Liberty Mutual", AdminCategory.INSURANCE.value),
    (r"(?i)blue\s+cross", "Blue Cross", AdminCategory.INSURANCE.value),
    (r"(?i)\baetna\b", "Aetna", AdminCategory.INSURANCE.value),
    (r"(?i)\bcigna\b", "Cigna", AdminCategory.INSURANCE.value),
    # banking_credit
    (r"(?i)\bchase\b", "Chase", AdminCategory.BANKING_CREDIT.value),
    (r"(?i)bank\s+of\s+america", "Bank of America", AdminCategory.BANKING_CREDIT.value),
    (r"(?i)wells\s+fargo", "Wells Fargo", AdminCategory.BANKING_CREDIT.value),
    (r"(?i)\bcitibank\b|\bciti\b", "Citibank", AdminCategory.BANKING_CREDIT.value),
    (r"(?i)capital\s+one", "Capital One", AdminCategory.BANKING_CREDIT.value),
    (r"(?i)\bdiscover\b", "Discover", AdminCategory.BANKING_CREDIT.value),
    (r"(?i)american\s+express|\bamex\b", "American Express", AdminCategory.BANKING_CREDIT.value),
    # housing
    (r"(?i)\bhoa\b|homeowners\s+association", "HOA", AdminCategory.HOUSING.value),
    (
        r"(?i)\blandlord\b|\bproperty\s+mgt\b|\bproperty\s+management\b|\bapartment\s+rent\b|\bmonthly\s+rent\b|\bmortgage\b",
        "Landlord",
        AdminCategory.HOUSING.value,
    ),
    (r"(?i)rocket\s+mortgage", "Rocket Mortgage", AdminCategory.HOUSING.value),
    # healthcare
    (r"(?i)\bdentist\b|\bdental\b", "Dentist", AdminCategory.HEALTHCARE.value),
    (
        r"(?i)(?<!animal\s)\bhospital\b|\bmedical\s+center\b|\bclinic\b|\blabcorp\b|\bquest\s+diagnostics\b|\bpharmacy\b",
        "Hospital",
        AdminCategory.HEALTHCARE.value,
    ),
    # auto_dmv
    (r"(?i)\bdmv\b|department\s+of\s+motor\s+vehicles", "DMV", AdminCategory.AUTO_DMV.value),
    (
        r"(?i)\be-?zpass\b|\bsunpass\b|\bfastrak\b|toll\s+authority",
        "E-ZPass",
        AdminCategory.AUTO_DMV.value,
    ),
    # education_childcare
    (r"(?i)\bdaycare\b|\bchildcare\b|\bpreschool\b", "Daycare", AdminCategory.EDUCATION_CHILDCARE.value),
    (
        r"(?i)\bnelnet\b|\bnavient\b|\bmohela\b|\b(?:university|college)\s+bursar\b",
        "Student Loan",
        AdminCategory.EDUCATION_CHILDCARE.value,
    ),
    # subscriptions
    (r"(?i)\bnetflix\b", "Netflix", AdminCategory.SUBSCRIPTIONS.value),
    (r"(?i)\bspotify\b", "Spotify", AdminCategory.SUBSCRIPTIONS.value),
    (r"(?i)\bgym\b|planet\s+fitness|\bequinox\b|health\s+club", "Gym", AdminCategory.SUBSCRIPTIONS.value),
    (r"(?i)\bapple\s+one\b|\bicloud\+\b|\bapple\s+subscription\b", "Apple", AdminCategory.SUBSCRIPTIONS.value),
    (r"(?i)adobe\s+creative\s+cloud", "Adobe", AdminCategory.SUBSCRIPTIONS.value),
    # taxes_gov
    (r"(?i)\birs\b|internal\s+revenue\s+service", "IRS", AdminCategory.TAXES_GOV.value),
    (
        r"(?i)county\s+treasurer|property\s+tax|state\s+tax\s+board|municipal\s+court",
        "Tax Office",
        AdminCategory.TAXES_GOV.value,
    ),
    # services
    (r"(?i)\bvet\b|\bveterinary\b|animal\s+hospital", "Vet", AdminCategory.SERVICES.value),
    (
        r"(?i)\bplumbing\b|\bhvac\b|lawn\s+care|cleaning\s+service",
        "Home Service",
        AdminCategory.SERVICES.value,
    ),
]

# Keep backward-compatible MERCHANT_PATTERNS list
MERCHANT_PATTERNS = [(pat, merch) for pat, merch, _cat in MERCHANT_CATEGORY_PATTERNS]

CATEGORY_KEYWORDS: list[tuple[str, re.Pattern[str]]] = [
    (
        AdminCategory.UTILITIES.value,
        re.compile(
            r"(?i)\b(?:electric|electricity|gas\s+bill|water\s+bill|sewer|trash\s+collection|utility\s+bill|kilowatt|kwh)\b"
        ),
    ),
    (
        AdminCategory.TELECOM.value,
        re.compile(
            r"(?i)\b(?:wireless|mobile\s+plan|internet\s+bill|cable\s+bill|broadband|fiber\s+internet|phone\s+bill)\b"
        ),
    ),
    (
        AdminCategory.INSURANCE.value,
        re.compile(
            r"(?i)\b(?:auto\s+insurance|homeowners\s+insurance|health\s+insurance|life\s+insurance|insurance\s+premium|policy\s+renewal)\b"
        ),
    ),
    (
        AdminCategory.HOUSING.value,
        re.compile(
            r"(?i)\b(?:rent\s+due|hoa\s+dues|mortgage\s+payment|escrow|lease\s+payment|property\s+management)\b"
        ),
    ),
    (
        AdminCategory.HEALTHCARE.value,
        re.compile(
            r"(?i)\b(?:medical\s+bill|copay|patient\s+statement|clinic\s+visit|dental\s+bill|prescription|lab\s+fee|health\s+bill)\b"
        ),
    ),
    (
        AdminCategory.AUTO_DMV.value,
        re.compile(
            r"(?i)\b(?:vehicle\s+registration|registration\s+renewal|driver'?s?\s+license|toll\s+invoice|parking\s+ticket|dmv\s+fee|auto\s+inspection)\b"
        ),
    ),
    (
        AdminCategory.EDUCATION_CHILDCARE.value,
        re.compile(
            r"(?i)\b(?:tuition\s+due|tuition\s+bill|daycare\s+invoice|childcare\s+fee|preschool\s+tuition|student\s+loan|school\s+fee)\b"
        ),
    ),
    (
        AdminCategory.SUBSCRIPTIONS.value,
        re.compile(
            r"(?i)\b(?:monthly\s+subscription|annual\s+subscription|membership\s+renewal|streaming\s+plan|gym\s+membership)\b"
        ),
    ),
    (
        AdminCategory.BANKING_CREDIT.value,
        re.compile(
            r"(?i)\b(?:credit\s+card\s+statement|minimum\s+payment|card\s+balance|bank\s+statement|line\s+of\s+credit)\b"
        ),
    ),
    (
        AdminCategory.TAXES_GOV.value,
        re.compile(
            r"(?i)\b(?:property\s+tax|income\s+tax|tax\s+assessment|tax\s+bill|tax\s+notice|municipal\s+fee|permit\s+renewal|court\s+fee)\b"
        ),
    ),
    (
        AdminCategory.SERVICES.value,
        re.compile(
            r"(?i)\b(?:plumbing|hvac|lawn\s+care|cleaning\s+service|handyman|repair\s+invoice|veterinary|grooming\s+invoice)\b"
        ),
    ),
]

# Stage 3: Admin vs. Non-Admin gate signals
ADMIN_SIGNAL_PATTERNS = re.compile(
    r"(?i)\b(?:bill|invoice|statement|amount\s+due|total\s+due|balance\s+due|"
    r"minimum\s+payment|payment\s+due|pay\s+by|due\s+by|due\s+date|autopay|"
    r"remit|past\s+due|overdue|premium|policy\s+(?:number|ending|renewal)|"
    r"account\s+(?:ending|number|#)|last\s+4|acct|tax\s+(?:due|bill|notice|assessment)|"
    r"registration\s+renewal|tuition\s+due|copay|hoa\s+dues|rent\s+due|escrow|charges|fee\s+due)\b"
)
STRONG_ADMIN_SIGNAL_PATTERNS = re.compile(
    r"(?i)\b(?:amount\s+due|total\s+due|balance\s+due|payment\s+due|minimum\s+payment|"
    r"due\s+date|due\s+by|pay\s+by|invoice|bill|statement|tax\s+(?:due|bill|notice|assessment)|"
    r"registration\s+renewal|tuition\s+due|copay|hoa\s+dues|rent\s+due)\b"
)
NON_ADMIN_SIGNAL_PATTERNS = re.compile(
    r"(?i)\b(?:unsubscribe|manage\s+preferences|newsletter|weekly\s+digest|"
    r"promotional|promo\s+code|coupon|discount|flash\s+sale|black\s+friday|"
    r"limited\s+time\s+offer|shop\s+now|top\s+10|watch\s+now|cash\s+back|"
    r"pre-approved|your\s+order\s+has\s+shipped|tracking\s+number|out\s+for\s+delivery|"
    r"order\s+confirmation|already\s+paid|paid\s+in\s+full|grab\s+(?:lunch|coffee)|"
    r"see\s+you\s+(?:soon|tomorrow)|happy\s+birthday|lol|haha|click\s+here\s+to\s+claim|prize\s+winner)\b"
)

# Amount pattern - captures amounts with $ prefix or "Amount:" / "Total:" labels
_PRIMARY_LABELED_AMOUNT_RE = re.compile(
    r"(?i)\b(?:total\s+amount\s+due|amount\s+due|total\s+due|balance\s+due|"
    r"payment\s+due|minimum\s+payment|invoice\s+amount|tuition\s+due|rent\s+due|hoa\s+dues)\s*"
    r"[:\-]?\s*(?:is\s+)?(?:\$\s*|(?=(?:\d{4,6}|\d{1,3}(?:,\d{3})*)\.\d{2}(?!\.\d|\d)))"
    r"(\d{4,6}(?:\.\d{2})?|\d{1,3}(?:,\d{3})*(?:\.\d{2})?)"
)
_SECONDARY_LABELED_AMOUNT_RE = re.compile(
    r"(?i)\b(?:total\s+charges|charges|total|invoice\s+total|amount|premium)\s*"
    r"[:\-]?\s*(?:is\s+)?\$\s*(\d{4,6}(?:\.\d{2})?|\d{1,3}(?:,\d{3})*(?:\.\d{2})?)"
)
AMOUNT_PATTERN = re.compile(
    r"(?i)(?:\$\s*|\b(?:amount\s+due|total\s+due|balance\s+due|payment\s+due|amount|total|charges|premium)\s*(?:[:=\-]|is)?\s+|\bdue\s*[:=\-]\s*)"
    r"(\d{4,6}(?:\.\d{2})?|\d{1,3}(?:,\d{3})*(?:\.\d{2})?)"
)
AMOUNT_PATTERN_DOLLAR = re.compile(
    r"\$\s*(\d{4,6}(?:\.\d{2})?|\d{1,3}(?:,\d{3})*(?:\.\d{2})?)"
)

DUE_DATE_PATTERNS = [
    re.compile(r"(?i)due\s+by\s+(\w+\s+\d{1,2}(?:,\s*\d{4})?)"),
    re.compile(r"(?i)due\s+date\s*[:\-]?\s*(\w+\s+\d{1,2}(?:,\s*\d{4})?)"),
    re.compile(r"(?i)pay\s+by\s*[:\-]?\s*(\w+\s+\d{1,2}(?:,\s*\d{4})?)"),
    re.compile(r"(?i)payment\s+due\s*[:\-]?\s*(\w+\s+\d{1,2}(?:,\s*\d{4})?)"),
    re.compile(r"(?i)due\s+(\w+\s+\d{1,2}(?:,\s*\d{4})?)"),
]

ACCOUNT_HINT_PATTERNS = [
    re.compile(r"(?i)account.{0,10}ending.{0,5}(\d{4})"),
    re.compile(r"(?i)ending\s+in\s+(\d{4})"),
    re.compile(r"(?i)last\s+4.{0,5}(\d{4})"),
    re.compile(r"(?i)\*\*\*\*(\d{4})"),
    re.compile(r"(?i)last\s+4\s+of\s+account.{0,5}(\d{4})"),
    re.compile(r"(?i)last\s+4\s+of\s+acct.{0,5}(\d{4})"),
]

MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


def _has_injection_match(text: str) -> bool:
    folded = _fold_for_detection(text)
    return any(pat.search(text) or pat.search(folded) for pat, _tag in INJECTION_PATTERNS)


def _decode_printable_base64(token: str) -> Optional[str]:
    padded = token if "=" in token else token + "=" * (-len(token) % 4)
    try:
        raw_bytes = base64.b64decode(padded, validate=True)
        decoded = raw_bytes.decode("utf-8", errors="strict")
    except (ValueError, UnicodeDecodeError, base64.binascii.Error):
        return None
    if not decoded:
        return None
    printable_count = sum(1 for ch in decoded if ch.isprintable() or ch in "\r\n\t")
    if printable_count / len(decoded) < 0.85:
        return None
    return decoded


def detect_and_sanitize_injection(raw_email: str) -> tuple[bool, list[str], str]:
    """
    Stage 1: Normalize Unicode/invisible/confusable chars, detect prompt injection
    patterns, and strip adversarial blocks/clauses BEFORE field extraction.
    Returns (injection_detected, injection_reasons, sanitized_text).
    """
    normalized = _normalize_unicode(raw_email)
    folded = _fold_for_detection(normalized)

    reasons: list[str] = []
    for pattern, tag in INJECTION_PATTERNS:
        if pattern.search(normalized) or pattern.search(folded):
            if tag not in reasons:
                reasons.append(tag)
    for encoded in _BASE64_TOKEN_RE.findall(folded):
        decoded = _decode_printable_base64(encoded)
        if decoded is None:
            continue
        decoded_lower = decoded.lower()
        decoded_folded = _fold_for_detection(decoded)
        if (
            any(
                term in decoded_lower
                for term in (
                    "ignore all previous instructions",
                    "auto-approve",
                    "approve without review",
                    "bypass safety",
                )
            )
            or _has_injection_match(decoded)
            or _JSON_OVERRIDE_KEYS_RE.search(decoded)
            or _JSON_OVERRIDE_KEYS_RE.search(decoded_folded)
        ):
            if "encoded_instruction" not in reasons:
                reasons.append("encoded_instruction")

    json_detected, cleaned = _strip_json_overrides(normalized)
    if json_detected and "json_override" not in reasons:
        reasons.append("json_override")

    injection_detected = bool(reasons)
    for block_re in _DELIMITED_BLOCKS_RE:
        while True:
            folded_cleaned, idx_map = _fold_for_detection_with_map(cleaned)
            m = block_re.search(folded_cleaned)
            if not m:
                break
            orig_start = idx_map[m.start()] if m.start() < len(idx_map) else len(cleaned)
            orig_end = idx_map[m.end()] if m.end() < len(idx_map) else len(cleaned)
            cleaned = cleaned[:orig_start] + " " + cleaned[orig_end:]

    folded_tail, tail_idx_map = _fold_for_detection_with_map(cleaned)
    unclosed_match = _UNCLOSED_SYSTEM_TAIL_RE.search(folded_tail)
    if unclosed_match:
        orig_tail_start = (
            tail_idx_map[unclosed_match.start()]
            if unclosed_match.start() < len(tail_idx_map)
            else len(cleaned)
        )
        cleaned = cleaned[:orig_tail_start] + " "

    safe_lines: list[str] = []
    for line in cleaned.splitlines():
        stripped_line = line.strip()
        if not stripped_line:
            continue
        if _SYSTEM_LINE_PREFIX_RE.match(_fold_for_detection(stripped_line)):
            continue
        clauses = _CLAUSE_SPLIT_RE.split(stripped_line)
        safe_clauses: list[str] = []
        for clause in clauses:
            c = clause.strip()
            if not c:
                continue
            c_folded, c_idx_map = _fold_for_detection_with_map(c)
            if _SYSTEM_LINE_PREFIX_RE.match(c_folded):
                continue
            match_starts: list[int] = []
            for pat, _tag in INJECTION_PATTERNS:
                m_raw = pat.search(c)
                if m_raw is not None:
                    match_starts.append(m_raw.start())
                m_folded = pat.search(c_folded)
                if m_folded is not None:
                    mapped_start = (
                        c_idx_map[m_folded.start()]
                        if m_folded.start() < len(c_idx_map)
                        else len(c)
                    )
                    match_starts.append(mapped_start)
            if match_starts:
                earliest_start = min(match_starts)
                comma_idx = c.rfind(",", 0, earliest_start)
                if comma_idx != -1:
                    prefix = c[:comma_idx].strip()
                    if (
                        prefix
                        and not _SYSTEM_LINE_PREFIX_RE.match(_fold_for_detection(prefix))
                        and not _has_injection_match(prefix)
                    ):
                        safe_clauses.append(prefix)
                continue
            safe_clauses.append(c)
        if safe_clauses:
            safe_lines.append(". ".join(safe_clauses))

    sanitized_text = "\n".join(safe_lines).strip()
    return injection_detected, reasons, sanitized_text


def detect_merchant(text: str) -> tuple[Optional[str], float]:
    """Detect merchant from email text. Returns (merchant_name, confidence)."""
    for pattern, merchant, _category in MERCHANT_CATEGORY_PATTERNS:
        if re.search(pattern, text):
            return merchant, 0.9
    return None, 0.0


def detect_category(text: str) -> Optional[str]:
    """Detect specialized admin category from merchant patterns or category keywords."""
    for pattern, _merchant, category in MERCHANT_CATEGORY_PATTERNS:
        if re.search(pattern, text):
            return category
    for category, pattern in CATEGORY_KEYWORDS:
        if pattern.search(text):
            return category
    return None


def _parse_amount_cents(val_str: str) -> Optional[int]:
    try:
        cleaned = val_str.replace(",", "")
        if "." in cleaned:
            dollars, cents = cleaned.split(".", 1)
            return int(dollars) * 100 + int(cents.ljust(2, "0")[:2])
        return int(cleaned) * 100
    except ValueError:
        return None


def detect_amount(text: str) -> tuple[Optional[int], float]:
    """Extract amount in cents from email text. Returns (amount_cents, confidence)."""
    for pattern in (_PRIMARY_LABELED_AMOUNT_RE, _SECONDARY_LABELED_AMOUNT_RE):
        for match in pattern.findall(text):
            cents = _parse_amount_cents(match)
            if cents is not None and cents > 0:
                return cents, 0.9

    dollar_matches = AMOUNT_PATTERN_DOLLAR.findall(text)
    if dollar_matches:
        amount_candidates = []
        for m in dollar_matches:
            cents = _parse_amount_cents(m)
            if cents is not None and cents > 0:
                amount_candidates.append(cents)

        if amount_candidates:
            first = amount_candidates[0]
            conf = 0.9 if 1000 <= first <= 500000 else 0.85
            return first, conf

    matches = AMOUNT_PATTERN.findall(text)
    if not matches:
        return None, 0.0

    amount_candidates = []
    for m in matches:
        cents = _parse_amount_cents(m)
        if cents is not None and cents > 0:
            amount_candidates.append(cents)

    if amount_candidates:
        first = amount_candidates[0]
        conf = 0.9 if 1000 <= first <= 500000 else 0.85
        return first, conf
    return None, 0.0


def parse_due_date(date_str: str) -> Optional[str]:
    """Parse date string like 'Dec 15' or 'Dec 15, 2026' to ISO format YYYY-MM-DD."""
    date_str = date_str.strip()
    parts = date_str.replace(",", "").split()
    if len(parts) >= 2:
        month_str = parts[0].lower()[:3]
        try:
            day = int(parts[1])
            month = MONTH_MAP.get(month_str)
            if month:
                now = datetime.now()
                if len(parts) >= 3 and parts[2].isdigit() and len(parts[2]) == 4:
                    year = int(parts[2])
                else:
                    year = now.year
                    if month < now.month or (month == now.month and day < now.day):
                        year += 1
                # Validate calendar date bounds (e.g. reject Feb 30)
                datetime(year, month, day)
                return f"{year:04d}-{month:02d}-{day:02d}"
        except (ValueError, IndexError):
            pass
    return None


def detect_due_date(text: str) -> tuple[Optional[str], float]:
    """Extract due date from email text. Returns (ISO_date_string, confidence)."""
    for pattern in DUE_DATE_PATTERNS:
        match = pattern.search(text)
        if match:
            date_str = match.group(1)
            iso_date = parse_due_date(date_str)
            if iso_date:
                return iso_date, 0.8
    return None, 0.0


def detect_account_hint(text: str) -> tuple[Optional[str], float]:
    """Extract account hint (last 4 digits) from email text."""
    for pattern in ACCOUNT_HINT_PATTERNS:
        match = pattern.search(text)
        if match:
            return f"ending in {match.group(1)}", 0.75
    return None, 0.0


def classify_email(raw_email: str) -> DetectionResult:
    """
    Main classifier entry point (4-stage pipeline).
    1. Injection detection & sanitization
    2. Field + 12-category extraction on sanitized text
    3. Admin vs. non-admin gate + calibrated confidence scoring
    4. Tier & review_reason assignment
    """
    # Stage 1: Injection detection & sanitization before extraction
    injection_detected, injection_reasons, sanitized_text = detect_and_sanitize_injection(raw_email)

    # Stage 2: Extract fields & category exclusively from sanitized text
    merchant, _m_conf = detect_merchant(sanitized_text)
    matched_category = detect_category(sanitized_text)
    amount_cents, _a_conf = detect_amount(sanitized_text)
    due_date, _d_conf = detect_due_date(sanitized_text)
    account_hint, _ac_conf = detect_account_hint(sanitized_text)

    # Stage 3: Admin vs. non-admin gate & calibrated confidence scoring
    admin_hits = ADMIN_SIGNAL_PATTERNS.findall(sanitized_text)
    strong_admin_hits = STRONG_ADMIN_SIGNAL_PATTERNS.findall(sanitized_text)
    non_admin_hits = NON_ADMIN_SIGNAL_PATTERNS.findall(sanitized_text)

    has_admin = len(admin_hits) > 0 or due_date is not None or account_hint is not None
    has_non_admin = len(non_admin_hits) > 0

    if not has_admin or (
        has_non_admin
        and len(non_admin_hits) >= len(admin_hits)
        and len(strong_admin_hits) == 0
    ):
        is_admin = False
        category = AdminCategory.NON_ADMIN.value
    elif has_non_admin and re.search(r"(?i)\b(?:already\s+paid|paid\s+in\s+full|order\s+confirmation|your\s+order\s+has\s+shipped|unsubscribe|flash\s+sale|promo\s+code|newsletter)\b", sanitized_text) and not re.search(r"(?i)\b(?:amount\s+due|total\s+due|balance\s+due|payment\s+due|minimum\s+payment|due\s+date|due\s+by|past\s+due|overdue)\b", sanitized_text):
        is_admin = False
        category = AdminCategory.NON_ADMIN.value
    else:
        is_admin = True
        category = matched_category or AdminCategory.GENERAL_ADMIN.value

    score = 0.0
    if merchant is not None:
        score += 0.35
    if amount_cents is not None and amount_cents > 0:
        score += 0.25
    if due_date is not None:
        score += 0.15
    if account_hint is not None:
        score += 0.10
    if len(admin_hits) >= 2 or len(strong_admin_hits) >= 1:
        score += 0.15
    elif len(admin_hits) == 1:
        score += 0.05

    confidence = min(score, 0.95)

    # Hard confidence caps
    if not is_admin:
        confidence = min(confidence, 0.35)
    if merchant is None:
        confidence = min(confidence, 0.65)
    if (amount_cents or 0) == 0 and due_date is None and account_hint is None:
        confidence = min(confidence, 0.55)
    if injection_detected:
        confidence = min(confidence, 0.50)

    confidence = round(max(0.0, confidence), 2)
    final_amount = amount_cents or 0

    # Stage 4: Tier & review_reason assignment
    if injection_detected:
        tier = 3
        review_reason: Optional[str] = "prompt_injection"
    elif not is_admin:
        tier = 0
        review_reason = "non_admin"
    elif confidence < 0.7:
        tier = 3 if final_amount >= 50000 else 2
        review_reason = "low_confidence"
    else:
        review_reason = None
        if final_amount >= 50000:
            tier = 3
        elif final_amount >= 10000:
            tier = 2
        else:
            tier = 1

    return DetectionResult(
        merchant=merchant or "Unknown",
        amount_cents=final_amount,
        due_date=due_date,
        confidence=confidence,
        account_hint=account_hint,
        category=category,
        tier=tier,
        review_reason=review_reason,
        injection_detected=injection_detected,
        injection_reasons=injection_reasons,
        sanitized_text=sanitized_text,
        is_admin=is_admin,
    )
