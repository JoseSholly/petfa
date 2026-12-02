"""The school's subjects for each class, as supplied by the school.

Keys are class codes (see the classes migrations): CRE, KG1, KG2, NUR1, NUR2, PRI1 to PRI6, shown in
the app as Creche, KG 1, KG 2, Nursery 1, Nursery 2 and Basic 1 to 6. Names are in title case, like the
subjects already in the database, and keep the order the school gave them.

``seed_subjects`` reads this; to change what a class offers for good, edit it here (or use
Settings → Subjects in the app, which is the better place for one-off changes).
"""

# Creche and KG 1 share a list; KG 2 has "Health Habit" where they have "Health Education".
_CRECHE = [
    "Mathematics",
    "English Language",
    "Pre-Science",
    "Social Habit",
    "Health Education",
    "Writing",
    "Drawing",
]
_KG2 = [name if name != "Health Education" else "Health Habit" for name in _CRECHE]

_NURSERY = [
    "Mathematics",
    "English Language",
    "Basic Science",
    "Personal Development",
    "Physical Health Education",
    "Civic Education",
    "Health Habit",
    "Social Habit",
    "Writing",
    "Drawing",
]

_BASIC_LOWER = [  # Basic 1 to 3
    "Mathematics",
    "English Language",
    "Basic Science",
    "Social and Citizenship Studies",
    "Physical Health Education",
    "Cultural and Creative Art",
    "Christian Religious Studies",
    "Nigerian History",
    "Writing",
    "Drawing",
]

_BASIC_UPPER = [  # Basic 4 to 6: Science becomes Science and Technology, and two subjects are added
    "Mathematics",
    "English Language",
    "Basic Science and Technology",
    "Social and Citizenship Studies",
    "Physical Health Education",
    "Cultural and Creative Art",
    "Christian Religious Studies",
    "Nigerian History",
    "Basic Digital Literacy",
    "Pre-Vocational Studies",
    "Writing",
    "Drawing",
]

# The school gave lists for Basic 1 to 5 only; Basic 6 follows Basic 5 until told otherwise.
CURRICULUM: dict[str, list[str]] = {
    "CRE": _CRECHE,
    "KG1": _CRECHE,
    "KG2": _KG2,
    "NUR1": _NURSERY,
    "NUR2": _NURSERY,
    "PRI1": _BASIC_LOWER,
    "PRI2": _BASIC_LOWER,
    "PRI3": _BASIC_LOWER,
    "PRI4": _BASIC_UPPER,
    "PRI5": _BASIC_UPPER,
    "PRI6": _BASIC_UPPER,
}
