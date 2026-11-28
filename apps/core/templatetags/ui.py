from decimal import Decimal

from django import template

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


@register.simple_tag(takes_context=True)
def nav_active(context, section: str) -> str:
    request = context.get("request")
    match = getattr(request, "resolver_match", None)
    if not match:
        return ""
    name = match.url_name
    if name == "results_index":
        return 'aria-current="page"' if section == "results" else ""
    app, names = NAV_SECTIONS[section]
    namespace = match.namespace or "core"
    if namespace == app and (names is None or name in names):
        return 'aria-current="page"'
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
