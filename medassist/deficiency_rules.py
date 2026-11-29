from uuid import NAMESPACE_URL, uuid5

# The lower bound and any unspecified unit come from the same result.
REFERENCE_RULES = {
    code: {
        "id": uuid5(NAMESPACE_URL, f"medassist/deficiency-rule/{code}/lower-reference"),
        "indicator_code": code,
        "condition_operator": "lt",
        "threshold_source": "ref_min",
        "unit": unit,
        "possible_deficiency": deficiency,
        "attention_level": "attention",
        "explanation": f"{name} ({code}) ниже нижней границы сохранённого референса.",
        "doctor_question": f"Что может объяснить значение показателя «{name}» ниже референса?",
    }
    for code, name, unit, deficiency in (
        ("HGB", "Гемоглобин", "г/л", "Возможный дефицит железа"),
        ("FERRITIN", "Ферритин", None, "Возможный дефицит железа"),
        ("B12", "Витамин B12", None, "Возможный дефицит витамина B12"),
        ("VITAMIN_D", "Витамин D", None, "Возможный дефицит витамина D"),
    )
}
