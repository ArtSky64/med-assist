from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError, SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from medassist.catalog_embedding_sql import INDICATOR_INPUT, RULE_INPUT, vector_distance
from medassist.config import Settings
from medassist.embeddings import embed_text, embedding_profile
from medassist.schemas import CatalogSearchItem, CatalogSearchResponse
from medassist.security import RateLimiter

_INDICATOR_TEXT = """
    (i.indicator_code ILIKE :pattern ESCAPE '!'
     OR i.ru_name ILIKE :pattern ESCAPE '!'
     OR i.en_name ILIKE :pattern ESCAPE '!'
     OR COALESCE(i.short_name, '') ILIKE :pattern ESCAPE '!'
     OR EXISTS (SELECT 1 FROM unnest(i.synonyms) AS s(value)
                WHERE s.value ILIKE :pattern ESCAPE '!'))
"""
_RULE_TEXT = f"""
    ({_INDICATOR_TEXT}
     OR r.possible_deficiency ILIKE :pattern ESCAPE '!'
     OR r.explanation ILIKE :pattern ESCAPE '!')
"""
_INDICATOR_EXACT = """
    (lower(i.indicator_code) = lower(:query)
     OR lower(i.ru_name) = lower(:query)
     OR lower(i.en_name) = lower(:query)
     OR lower(COALESCE(i.short_name, '')) = lower(:query)
     OR EXISTS (SELECT 1 FROM unnest(i.synonyms) AS s(value)
                WHERE lower(s.value) = lower(:query)))
"""


def _catalog_query(*, vector: bool):
    # Interpolate only fixed SQL fragments. All request values are bound parameters.
    indicator_distance = vector_distance("i", INDICATOR_INPUT) if vector else "NULL::float8"
    rule_distance = vector_distance("r", RULE_INPUT) if vector else "NULL::float8"
    return text(f"""
        WITH catalog AS (
            SELECT i.id, 'indicator' AS kind, i.indicator_code, i.ru_name AS name,
                   i.default_unit AS unit, COALESCE(i.simple_explanation, i.description) AS explanation,
                   {_INDICATOR_EXACT} AS exact_match, {_INDICATOR_TEXT} AS text_match,
                   {indicator_distance} AS distance
            FROM public.indicator_dict i WHERE i.is_active
            UNION ALL
            SELECT r.id, 'rule', r.indicator_code, r.possible_deficiency, r.unit, r.explanation,
                   {_INDICATOR_EXACT}, {_RULE_TEXT}, {rule_distance}
            FROM public.deficiency_rules r
            JOIN public.indicator_dict i USING (indicator_code)
            WHERE r.is_active AND i.is_active
        ), matched AS (
            SELECT * FROM catalog
            WHERE text_match OR distance < 1
        ), page AS (
            SELECT * FROM matched
            ORDER BY exact_match DESC NULLS LAST, text_match DESC NULLS LAST,
                     distance ASC NULLS LAST, kind, indicator_code, id
            LIMIT :limit OFFSET :offset
        )
        SELECT stats.total, stats.has_vectors, page.*
        FROM (SELECT (SELECT count(*) FROM matched) AS total,
                     COALESCE(bool_or(distance < 'Infinity'::float8), false) AS has_vectors
              FROM catalog) stats
        LEFT JOIN page ON true
        ORDER BY page.exact_match DESC NULLS LAST, page.text_match DESC NULLS LAST,
                 page.distance ASC NULLS LAST,
                 page.kind, page.indicator_code, page.id
    """)


_LEXICAL_QUERY = _catalog_query(vector=False)
_VECTOR_QUERY = _catalog_query(vector=True)


class CatalogSearch:
    def __init__(self, session_factory: sessionmaker, settings: Settings):
        self._session_factory = session_factory
        self._settings = settings

    def search(
        self, query: str, *, limit: int, offset: int, external_ai_consent: bool = False,
    ) -> CatalogSearchResponse:
        pattern = query.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        params = {"query": query, "pattern": f"%{pattern}%", "limit": limit, "offset": offset}
        embedding = embed_text(query, self._settings) if external_ai_consent else None
        if embedding is None:
            rows = self._fetch(_LEXICAL_QUERY, params)
        else:
            try:
                rows = self._fetch(_VECTOR_QUERY, {
                    **params, "embedding": str(embedding),
                    "embedding_profile": embedding_profile(self._settings),
                })
            except ProgrammingError as exc:
                if getattr(exc.orig, "sqlstate", None) not in {"42703", "42704", "42883"}:
                    raise
                rows = self._fetch(_LEXICAL_QUERY, params)

        return CatalogSearchResponse(
            items=[CatalogSearchItem.model_validate(row) for row in rows if row["id"] is not None],
            total=rows[0]["total"],
            limit=limit,
            offset=offset,
            used_fallback=not rows[0]["has_vectors"],
        )

    def _fetch(self, statement, params: dict):
        with self._session_factory() as session:
            return session.execute(statement, params).mappings().all()


def create_search_router(
    *,
    get_owner: Callable[..., str],
    catalog_search: CatalogSearch,
    settings: Settings,
) -> APIRouter:
    router = APIRouter(tags=["catalog"])
    limiter = RateLimiter(settings.search_limit, settings.rate_window_seconds)

    @router.get("/search", response_model=CatalogSearchResponse)
    def search_catalog(
        owner_id: Annotated[str, Depends(get_owner)],
        q: Annotated[str, Query(min_length=1, max_length=200)],
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
        ai_consent: Annotated[bool, Header(alias="X-External-AI-Consent")] = False,
    ) -> CatalogSearchResponse:
        if not owner_id:
            raise HTTPException(401, "Требуется аутентификация")
        query = q.strip()
        if not query or "\x00" in query:
            raise HTTPException(422, "Некорректный поисковый запрос")
        if not limiter.allow(owner_id):
            raise HTTPException(429, "Превышен лимит поисковых запросов")
        try:
            return catalog_search.search(
                query, limit=limit, offset=offset, external_ai_consent=ai_consent,
            )
        except SQLAlchemyError as exc:
            raise HTTPException(503, "Справочник недоступен") from exc

    return router
