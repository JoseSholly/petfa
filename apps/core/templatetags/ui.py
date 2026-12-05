import os
from decimal import Decimal

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.utils.safestring import mark_safe

register = template.Library()

GRADE_CLASSES = {
    "A": "grade-good",
    "B": "grade-good",
    "C": "grade-mid",
    "D": "grade-mid",
    "E": "grade-low",
    "F": "grade-low",
}

NAV_SECTIONS = {
    "dashboard": ("core", {"dashboard"}),
    "analytics": ("core", {"analytics"}),
    "students": ("students", {"list", "create", "detail", "edit"}),
    "promotion": ("students", {"promotion", "promotion_class"}),
    "classes": ("academics", {"class_list", "class_detail"}),
    "subjects": ("academics", {"subject_list", "subject_create", "subject_edit", "assign", "unassign"}),
    "assessments": ("assessments", {"list", "create", "edit", "scores", "enter_scores"}),
    "results": ("assessments", {"results", "results_index"}),
    "settings": ("core", {"settings", "permissions", "audit_log"}),
    "staff": (
        "core",
        {"staff_list", "staff_create", "staff_detail", "staff_edit", "staff_credentials", "staff_assignments"},
    ),
    "account": ("core", {"my_account", "account_password"}),
    "reports": ("reports", None),
    "payments": ("payments", {"overview", "students", "log", "statement", "receipt", "record"}),
}


@register.filter
def grade_class(grade) -> str:
    letter = getattr(grade, "grade", grade)
    return GRADE_CLASSES.get(letter, "grade-none")


@register.filter
def score(value) -> str:
    """8.00 -> '8', 7.50 -> '7.5', None -> '—'."""
    if value is None or value == "":
        return "—"
    value = Decimal(value)
    text = f"{value.quantize(Decimal('0.01')):f}".rstrip("0").rstrip(".")
    return text or "0"


@register.filter
def naira(value, places=None) -> str:
    """12500 -> '₦12,500', 1500.5 -> '₦1,500.50', None -> '—'. Pass 0 to round to whole naira."""
    if value is None or value == "":
        return "—"
    value = Decimal(value)
    if places == 0 or value == value.to_integral_value():
        return f"₦{value:,.0f}"
    return f"₦{value:,.2f}"


@register.filter
def naira_short(value) -> str:
    """Compact amounts for chart labels: 12500 -> '₦12.5k', 2400000 -> '₦2.4m'."""
    if value is None:
        return "—"
    value = Decimal(value)
    for size, suffix in ((Decimal(1_000_000), "m"), (Decimal(1_000), "k")):
        if abs(value) >= size:
            text = f"{value / size:.1f}".removesuffix(".0")
            return f"₦{text}{suffix}"
    return f"₦{value:,.0f}"


# A fixed attribute string; marked safe so autoescaping doesn't turn the quotes into &quot;.
CURRENT = mark_safe('aria-current="page"')


@register.simple_tag(takes_context=True)
def nav_active(context, section: str) -> str:
    request = context.get("request")
    match = getattr(request, "resolver_match", None)
    if not match:
        return ""
    name = match.url_name
    if name == "results_index":
        return CURRENT if section == "results" else ""
    app, names = NAV_SECTIONS[section]
    namespace = match.namespace or "core"
    if namespace == app and (names is None or name in names):
        return CURRENT
    return ""


@register.filter
def get_item(mapping, key):
    return (mapping or {}).get(key)


@register.filter
def ordinal(value) -> str:
    """1 -> '1st', 2 -> '2nd', 11 -> '11th', 22 -> '22nd'. Blank for None."""
    if value in (None, ""):
        return ""
    n = int(value)
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _detail_value(value) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, dict):
        if "class" in value and set(value) == {"class"}:  # e.g. a removal: just the class
            return str(value["class"])
        if "class" in value:  # a teaching assignment row
            subjects = ", ".join(value.get("subjects") or [])
            role = "class teacher" if value.get("class_teacher") else subjects or "no subjects"
            return f"{value['class']} ({role})"
        return ", ".join(f"{k.replace('_', ' ')} {_detail_value(v)}" for k, v in value.items())
    if isinstance(value, list | tuple):
        sep = "; " if any(isinstance(v, dict) for v in value) else ", "
        return sep.join(_detail_value(v) for v in value) or "none"
    if isinstance(value, str) and value.isidentifier() and "_" in value:  # a field name like first_name
        return value.replace("_", " ")
    return str(value)


@register.filter
def audit_detail(detail) -> str:
    """An audit event's detail dict as one readable line: "Session: 2026/2027 · Classes: Basic 4 (Maths)"."""
    if not isinstance(detail, dict):
        return ""
    return " · ".join(f"{key.replace('_', ' ').capitalize()}: {_detail_value(value)}" for key, value in detail.items())


@register.simple_tag
def static_v(path: str) -> str:
    """A static file's URL with its modified time, so a rebuilt stylesheet is never served from a stale cache."""
    url = static(path)
    found = finders.find(path)
    try:
        return f"{url}?v={int(os.stat(found).st_mtime)}" if found else url
    except OSError:
        return url
