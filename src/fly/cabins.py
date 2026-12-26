"""Travel classes and party size, in one place: how each service spells them and what counts as good enough."""

ORDER = ["economy", "premium", "business", "first"]
LABEL = {"economy": "Economy", "premium": "Premium economy", "business": "Business", "first": "First"}
IGNAV = {"economy": "economy", "premium": "premium_economy", "business": "business", "first": "first"}
GOOGLE = {"economy": "1", "premium": "2", "business": "3", "first": "4"}
SEATS = {"economy": "Y", "premium": "W", "business": "J", "first": "F"}
WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]


def clean(value, default="business") -> str:
    v = str(value or default).strip().lower()
    return v if v in ORDER else default


def rank(stated) -> int | None:
    """How good a stated cabin is ("Business Class" → 2), or None when nothing usable is stated."""
    t = str(stated or "").strip().lower().removesuffix(" class")
    return {"economy": 0, "premium economy": 1, "premium": 1, "business": 2, "first": 3}.get(t)


def name(cabin: str) -> str:
    return LABEL[cabin].lower()


def party(n: int) -> str:
    return WORDS[n] if 0 < n < 10 else str(n)


def travellers(adults: int, children: int = 0) -> str:
    out = f"{adults} adult{'s' if adults != 1 else ''}"
    return out + (f", {children} child{'ren' if children != 1 else ''}" if children else "")
