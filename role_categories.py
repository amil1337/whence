import re

ROLE_CATEGORIES = (
    ("software", "Software & IT"),
    ("ai_data", "AI & Data"),
    ("hardware", "Hardware & Engineering"),
    ("design", "Architecture & Design"),
    ("business", "Business & Product"),
    ("marketing", "Marketing & Social Media"),
    ("finance", "Finance & Accounting"),
    ("other", "HR, Legal & Other"),
)
ROLE_CATEGORY_IDS = frozenset(category_id for category_id, _ in ROLE_CATEGORIES)

_CATEGORY_ALIASES = {
    "software": "software",
    "software & it": "software",
    "software_it": "software",
    "it": "software",
    "swe": "software",
    "web": "software",
    "frontend": "software",
    "backend": "software",
    "fullstack": "software",
    "full_stack": "software",
    "devops": "software",
    "cloud": "software",
    "cybersecurity": "software",
    "security": "software",
    "qa": "software",
    "mobile": "software",
    "ai_data": "ai_data",
    "ai & data": "ai_data",
    "ai": "ai_data",
    "ml": "ai_data",
    "data": "ai_data",
    "data_science": "ai_data",
    "machine_learning": "ai_data",
    "hardware": "hardware",
    "hardware & engineering": "hardware",
    "engineering": "hardware",
    "electrical": "hardware",
    "mechanical": "hardware",
    "embedded": "hardware",
    "robotics": "hardware",
    "design": "design",
    "architecture & design": "design",
    "architecture": "design",
    "ux": "design",
    "ui": "design",
    "ui_ux": "design",
    "creative": "design",
    "business": "business",
    "business & product": "business",
    "product": "business",
    "consulting": "business",
    "operations": "business",
    "sales": "business",
    "management": "business",
    "marketing": "marketing",
    "marketing & social media": "marketing",
    "social_media": "marketing",
    "social media": "marketing",
    "smm": "marketing",
    "pr": "marketing",
    "communications": "marketing",
    "content": "marketing",
    "finance": "finance",
    "finance & accounting": "finance",
    "accounting": "finance",
    "banking": "finance",
    "audit": "finance",
    "risk": "finance",
    "other": "other",
    "hr": "other",
    "legal": "other",
    "hr_legal_other": "other",
}

# Ordered from most specific to broader fallback patterns (EN / AZ / TR).
_TITLE_PATTERNS = (
    (
        "ai_data",
        re.compile(
            r"\b(?:ai|ml|llm|nlp|deep[\s-]?learning|machine[\s-]?learning|computer[\s-]?vision|"
            r"generative[\s-]?ai|data[\s-]?(?:scien\w*|analy\w*|engin\w*|platform|mining|ops)|"
            r"business[\s-]?intelligence|bi\b|analytics|applied[\s-]?scientist|research[\s-]?scientist|"
            r"süni[\s-]?intellekt|yapay[\s-]?zeka|veri[\s-]?(?:bilim\w*|analis\w*|mühendis\w*)|"
            r"məlumat[\s-]?analit\w*)",
            re.IGNORECASE,
        ),
    ),
    (
        "software",
        re.compile(
            r"\b(?:software|swe|developer|programmer|front[\s-]?end|back[\s-]?end|full[\s-]?stack|"
            r"web[\s-]?dev\w*|mobile|ios|android|flutter|react|angular|vue|node\.?js|python|java\b|"
            r"golang|c\+\+|rust\b|\.net|dev[\s-]?ops|sre|site[\s-]?reliability|platform[\s-]?engin\w*|"
            r"cloud[\s-]?(?:engin\w*|architect|ops|infra)|infrastructure|kubernetes|docker|"
            r"cyber[\s-]?security|infosec|security[\s-]?engin\w*|penetration|soc[\s-]?analyst|"
            r"qa\b|quality[\s-]?assurance|test[\s-]?(?:engin\w*|automation)|sdet|it[\s-]?(?:support|helpdesk|specialist|intern|staj)|"
            r"proqram\w*|yazılım|kiber\w*|siber[\s-]?güvenlik|informasiya[\s-]?texnologiya\w*|sistem[\s-]?admin\w*)",
            re.IGNORECASE,
        ),
    ),
    (
        "design",
        re.compile(
            r"\b(?:architect(?:ure|ural)?|interior[\s-]?design|urban[\s-]?plan\w*|landscape[\s-]?architect|"
            r"bim\b|autocad|revit|ui/ux|ux/ui|ux[\s-]?design\w*|ui[\s-]?design\w*|product[\s-]?design\w*|"
            r"graphic[\s-]?design\w*|visual[\s-]?design\w*|motion[\s-]?design\w*|3d[\s-]?artist|"
            r"brand[\s-]?design\w*|creative[\s-]?design\w*|dizayn\w*|memar\w*|mimar\w*|tasarım\w*)",
            re.IGNORECASE,
        ),
    ),
    (
        "marketing",
        re.compile(
            r"\b(?:marketing|social[\s-]?media|smm\b|seo\b|sem\b|digital[\s-]?media|content[\s-]?(?:creat\w*|writ\w*|market\w*|strat\w*)|"
            r"copywrit\w*|brand[\s-]?(?:manag\w*|market\w*)|public[\s-]?relations|pr\b|communications?|"
            r"growth[\s-]?market\w*|performance[\s-]?market\w*|influencer|community[\s-]?manag\w*|"
            r"marketinq|pazarlama|sosial[\s-]?media|sosyal[\s-]?medya|reklam\w*|məzmun)",
            re.IGNORECASE,
        ),
    ),
    (
        "finance",
        re.compile(
            r"\b(?:financ\w*|account\w*|audit\w*|tax\b|treasury|investment|banking|bank\b|"
            r"credit[\s-]?(?:risk|analy\w*)|risk[\s-]?(?:manag\w*|analy\w*)|actuar\w*|econom\w*|"
            r"payroll|fp&a|m&a|equity|trading|portfolio|underwrit\w*|"
            r"maliyyə|mühasib\w*|muhasebe|finans\w*|kredit|bankçılıq|vergi)",
            re.IGNORECASE,
        ),
    ),
    (
        "hardware",
        re.compile(
            r"\b(?:hardware|asic|rtl\b|vlsi|fpga|silicon|chip|semiconductor|soc[\s-]?design|"
            r"verification[\s-]?engin\w*|physical[\s-]?design|firmware|embedded|pcb\b|rf\b|"
            r"electrical[\s-]?engin\w*|electronics?[\s-]?engin\w*|mechanical[\s-]?engin\w*|"
            r"mechatron\w*|robotics?|autonomous[\s-]?vehicle|thermal|power[\s-]?engin\w*|"
            r"civil[\s-]?engin\w*|structural[\s-]?engin\w*|chemical[\s-]?engin\w*|industrial[\s-]?engin\w*|"
            r"petroleum|aerospace|manufacturing|telecom\w*|network[\s-]?engin\w*|"
            r"elektron\w*|mexanik\w*|inşaat[\s-]?mühəndis\w*|elektrik[\s-]?mühəndis\w*|donanım|gömülü)",
            re.IGNORECASE,
        ),
    ),
    (
        "business",
        re.compile(
            r"\b(?:business[\s-]?(?:analy\w*|dev\w*|ops|operations|strat\w*)|product[\s-]?(?:manag\w*|owner|ops)|"
            r"project[\s-]?manag\w*|program[\s-]?manag\w*|scrum|agile|consult\w*|strategy|operations|"
            r"supply[\s-]?chain|logistics|procurement|sales\b|account[\s-]?exec\w*|customer[\s-]?success|"
            r"commercial|partnership|venture|biznes|satış|məhsul[\s-]?menecer\w*|layihə[\s-]?idarə\w*|əməliyyat\w*|iş[\s-]?geliştirme)",
            re.IGNORECASE,
        ),
    ),
)


def infer_role_category(title):
    text = " ".join(str(title or "").split())
    if not text:
        return "other"
    for category_id, pattern in _TITLE_PATTERNS:
        if pattern.search(text):
            return category_id
    return "other"


def normalize_category(value, title=""):
    cleaned = " ".join(str(value or "").strip().lower().split())
    if cleaned in ROLE_CATEGORY_IDS:
        return cleaned
    if cleaned in _CATEGORY_ALIASES:
        return _CATEGORY_ALIASES[cleaned]
    return infer_role_category(title)


_CATEGORY_LABELS = {label.lower(): category_id for category_id, label in ROLE_CATEGORIES}


def normalize_target_fields(values):
    if not values:
        return []
    result = []
    seen = set()
    for raw in values:
        text = " ".join(str(raw or "").strip().split())
        if not text:
            continue
        lowered = text.lower()
        resolved = lowered if lowered in ROLE_CATEGORY_IDS else _CATEGORY_LABELS.get(lowered)
        item = resolved if resolved else text[:50]
        key = item.lower()
        if key not in seen:
            seen.add(key)
            result.append(item)
        if len(result) >= 15:
            break
    return result
