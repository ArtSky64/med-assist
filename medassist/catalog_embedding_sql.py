# Catalog fields only. In particular, rule question templates are excluded.
INDICATOR_INPUT = """
    concat_ws(chr(10), i.indicator_code, i.ru_name, i.en_name, i.short_name,
              array_to_string(i.synonyms, ', '), i.default_unit, i.description, i.simple_explanation)
"""
RULE_INPUT = """
    concat_ws(chr(10), r.indicator_code, r.possible_deficiency, r.unit, r.explanation)
"""


def fingerprint(source: str) -> str:
    return f"""
        encode(sha256(convert_to(
            concat_ws(chr(10), CAST(:embedding_profile AS text), {source}), 'UTF8'
        )), 'hex')
    """


def vector_distance(alias: str, source: str) -> str:
    return f"""
        CASE WHEN {alias}.embedding_fingerprint = {fingerprint(source)}
             THEN {alias}.embedding <=> CAST(:embedding AS vector)
        END
    """
