"""4-step RAG pipeline: Understand -> Retrieve -> Answer -> Validate (+ Cache & Degrade)."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import os
import re
import time

from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session

from database import engine
import llm_client
from llm_client import LLMInvalidJsonError, LLMUnavailableError
from models import AnswerCache, Review, UsageDaily
from prompts import build_answer_prompt, build_understand_prompt
from schemas import AskRequest, AskResponse, RetrievalStats, ReviewSource

logger = logging.getLogger("ai-service.rag")

CACHE_TTL_HOURS = 24
DEFAULT_DAILY_BUDGET = 200
DEGRADED_ANSWER = (
    "The AI summary is temporarily unavailable. Here are the most relevant reviews."
)


class BudgetExceededError(Exception):
    """Raised when daily LLM call count reaches AI_DAILY_BUDGET."""


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _make_cache_key(request: AskRequest) -> str:
    normalized_q = " ".join(request.question.lower().split())
    raw = f"{normalized_q}|{request.product_id or ''}|{request.category or ''}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _consume_daily_budget(db: Session) -> None:
    """Increment today's LLM call counter, raising BudgetExceededError if at limit."""
    budget = int(os.getenv("AI_DAILY_BUDGET", str(DEFAULT_DAILY_BUDGET)))
    today = datetime.now(timezone.utc).date()

    usage = db.get(UsageDaily, today)
    if usage is None:
        usage = UsageDaily(day=today, llm_calls=0)
        db.add(usage)
        db.flush()

    if usage.llm_calls >= budget:
        raise BudgetExceededError(
            f"Daily LLM budget reached ({usage.llm_calls}/{budget})"
        )

    usage.llm_calls += 1
    db.commit()


def _call_llm_with_json_retry(db: Session, system_prompt: str, user_prompt: str) -> dict:
    """Call LLM and retry once if the response is invalid JSON."""
    for attempt in range(2):
        _consume_daily_budget(db)
        try:
            return llm_client.generate_json(system_prompt, user_prompt)
        except LLMInvalidJsonError:
            if attempt == 0:
                logger.warning("LLM returned invalid JSON; retrying once")
                continue
            raise
    raise LLMInvalidJsonError("LLM returned invalid JSON twice")


def _fallback_keywords(question: str) -> list[str]:
    """Extract simple alphanumeric keywords when LLM understanding is unavailable."""
    tokens = re.findall(r"[a-zA-ZÀ-ÿ0-9]{3,}", question.lower())
    stopwords = {
        "the", "and", "for", "with", "this", "that", "what", "are", "about",
        "how", "does", "have", "any", "good", "bad", "customers", "reviews",
        "say", "people", "think", "product", "products",
    }
    keywords = [tok for tok in tokens if tok not in stopwords]
    return keywords[:6]


def _select_balanced_reviews(candidates: list[Review], limit: int = 8) -> list[Review]:
    """Pick up to 8 reviews: ~half positive (>=4) and ~half negative (<=2) when available."""
    if len(candidates) <= limit:
        return candidates

    half = limit // 2
    positives = [r for r in candidates if r.score >= 4]
    negatives = [r for r in candidates if r.score <= 2]

    chosen: list[Review] = []
    chosen_ids: set[int] = set()

    for r in positives[:half]:
        chosen.append(r)
        chosen_ids.add(r.id)

    for r in negatives[:half]:
        if r.id not in chosen_ids:
            chosen.append(r)
            chosen_ids.add(r.id)

    # Fill any remaining slots up to `limit` by relevance order.
    for r in candidates:
        if len(chosen) >= limit:
            break
        if r.id not in chosen_ids:
            chosen.append(r)
            chosen_ids.add(r.id)

    return chosen


def _retrieve_reviews(
    db: Session,
    product_id: int | None,
    category: str | None,
    keywords: list[str],
) -> tuple[list[Review], RetrievalStats]:
    """Compute scope stats and retrieve up to 8 balanced relevant reviews."""
    base_query = db.query(Review)
    if product_id is not None:
        base_query = base_query.filter(Review.product_id == product_id)
    elif category:
        base_query = base_query.filter(Review.category == category)

    review_count = base_query.count()
    if review_count == 0:
        return [], RetrievalStats(
            review_count=0,
            avg_score=0.0,
            low_star_share=0.0,
            matched_count=0,
        )

    avg_score_val = base_query.with_entities(func.avg(Review.score)).scalar() or 0.0
    low_count = base_query.filter(Review.score <= 2).count()
    low_star_share = round(low_count / review_count, 3)

    cleaned_keywords = [kw.strip() for kw in keywords if kw and kw.strip()]
    candidates: list[Review] = []
    matched_count = 0

    if engine.dialect.name == "mysql" and cleaned_keywords:
        search_expr = " ".join(cleaned_keywords)
        scope_clauses = []
        params: dict[str, object] = {"kw": search_expr}
        if product_id is not None:
            scope_clauses.append("product_id = :product_id")
            params["product_id"] = product_id
        elif category:
            scope_clauses.append("category = :category")
            params["category"] = category

        where_sql = " AND ".join(
            ["MATCH(title, comment) AGAINST (:kw IN NATURAL LANGUAGE MODE)"] + scope_clauses
        )
        matched_count = (
            db.execute(text(f"SELECT COUNT(*) FROM reviews WHERE {where_sql}"), params).scalar()
            or 0
        )
        id_rows = db.execute(
            text(
                f"SELECT id FROM reviews WHERE {where_sql} "
                "ORDER BY MATCH(title, comment) AGAINST (:kw IN NATURAL LANGUAGE MODE) DESC "
                "LIMIT 40"
            ),
            params,
        ).fetchall()
        matched_ids = [row[0] for row in id_rows]
        if matched_ids:
            by_id = {
                r.id: r
                for r in db.query(Review).filter(Review.id.in_(matched_ids)).all()
            }
            candidates = [by_id[rid] for rid in matched_ids if rid in by_id]
    elif cleaned_keywords:
        like_clauses = []
        for kw in cleaned_keywords:
            like_clauses.append(Review.comment.ilike(f"%{kw}%"))
            like_clauses.append(Review.title.ilike(f"%{kw}%"))
        matched_query = base_query.filter(or_(*like_clauses))
        matched_count = matched_query.count()
        candidates = matched_query.order_by(Review.id.desc()).limit(40).all()

    if not candidates:
        candidates = base_query.order_by(Review.id.desc()).limit(40).all()

    selected = _select_balanced_reviews(candidates, limit=8)
    stats = RetrievalStats(
        review_count=int(review_count),
        avg_score=round(float(avg_score_val), 2),
        low_star_share=low_star_share,
        matched_count=int(matched_count),
    )
    return selected, stats


def _lower_confidence(confidence: str) -> str:
    if confidence == "high":
        return "medium"
    return "low"


def _validate_answer_payload(
    raw: dict, retrieved_reviews: list[Review]
) -> tuple[str, str, list[str], str]:
    """Validate LLM answer JSON, strip invalid citations, and adjust confidence."""
    answer = str(raw.get("answer") or "").strip()
    if not answer:
        answer = "The provided reviews do not contain enough information to answer."

    sentiment = str(raw.get("sentiment") or "unknown").lower()
    if sentiment not in {"positive", "mixed", "negative", "unknown"}:
        sentiment = "unknown"

    confidence = str(raw.get("confidence") or "low").lower()
    if confidence not in {"high", "medium", "low"}:
        confidence = "low"

    valid_ids = {f"R{r.id}" for r in retrieved_reviews}
    raw_citations = raw.get("citations") or []
    if not isinstance(raw_citations, list):
        raw_citations = []

    valid_citations: list[str] = []
    removed_invalid = False

    for item in raw_citations:
        token = str(item).strip().upper()
        if token.isdigit():
            token = f"R{token}"
        if token in valid_ids:
            if token not in valid_citations:
                valid_citations.append(token)
        else:
            removed_invalid = True

    # Also remove any invalid [R123] tags cited inline inside the answer text.
    def _filter_inline_citation(match: re.Match) -> str:
        nonlocal removed_invalid
        cit = f"R{match.group(1)}"
        if cit in valid_ids:
            if cit not in valid_citations:
                valid_citations.append(cit)
            return f"[{cit}]"
        removed_invalid = True
        return ""

    answer = re.sub(r"\[[Rr](\d+)\]", _filter_inline_citation, answer).strip()
    answer = re.sub(r"\s{2,}", " ", answer)

    if removed_invalid:
        confidence = _lower_confidence(confidence)
    if not valid_citations:
        confidence = "low"

    return answer, sentiment, valid_citations, confidence


def ask_question(db: Session, request: AskRequest) -> AskResponse:
    """Run the full 4-step RAG pipeline with caching and degraded fallback."""
    start = time.perf_counter()
    _, model_name, _ = llm_client.get_llm_config()
    cache_key = _make_cache_key(request)

    # 1. Cache lookup (24-hour TTL)
    cached_row = db.query(AnswerCache).filter(AnswerCache.cache_key == cache_key).first()
    if cached_row is not None:
        if _utc_now_naive() - cached_row.created_at < timedelta(hours=CACHE_TTL_HOURS):
            payload = json.loads(cached_row.answer_json)
            payload["cached"] = True
            payload["latency_ms"] = max(1, int((time.perf_counter() - start) * 1000))
            return AskResponse(**payload)
        db.delete(cached_row)
        db.commit()

    # 2. UNDERSTAND (LLM call 1)
    categories = [
        row[0]
        for row in db.query(Review.category).distinct().order_by(Review.category).all()
    ]
    degraded = False
    keywords_pt: list[str] = []
    effective_category = request.category

    try:
        understand_sys, understand_usr = build_understand_prompt(
            request.question, categories
        )
        understood = _call_llm_with_json_retry(db, understand_sys, understand_usr)
        if understood.get("in_scope") is False:
            elapsed_ms = max(1, int((time.perf_counter() - start) * 1000))
            return AskResponse(
                answer="I can only answer questions about ShopSphere products and customer reviews.",
                sentiment="unknown",
                confidence="low",
                citations=[],
                sources=[],
                stats=RetrievalStats(
                    review_count=0,
                    avg_score=0.0,
                    low_star_share=0.0,
                    matched_count=0,
                ),
                model=model_name,
                latency_ms=elapsed_ms,
                cached=False,
                degraded=False,
            )

        raw_keywords = understood.get("keywords_pt") or []
        if isinstance(raw_keywords, list):
            keywords_pt = [str(k).strip() for k in raw_keywords if str(k).strip()]

        if effective_category is None:
            suggested_cat = understood.get("category")
            if isinstance(suggested_cat, str) and suggested_cat in categories:
                effective_category = suggested_cat
    except (BudgetExceededError, LLMUnavailableError, LLMInvalidJsonError) as exc:
        logger.warning("Entering degraded mode during UNDERSTAND: %s", exc)
        degraded = True
        keywords_pt = _fallback_keywords(request.question)

    # 3. RETRIEVE
    retrieved, stats = _retrieve_reviews(
        db=db,
        product_id=request.product_id,
        category=effective_category,
        keywords=keywords_pt,
    )

    sources = [
        ReviewSource(
            review_id=f"R{r.id}",
            product_id=r.product_id,
            score=r.score,
            text=r.comment[:200],
        )
        for r in retrieved
    ]

    # 4. ANSWER (LLM call 2) + VALIDATE
    citations: list[str] = []
    if degraded:
        answer = DEGRADED_ANSWER
        sentiment = "unknown"
        confidence = "low"
    elif not retrieved:
        answer = "There are no customer reviews matching that scope yet."
        sentiment = "unknown"
        confidence = "low"
    else:
        review_dicts = [
            {
                "id": r.id,
                "title": r.title,
                "comment": r.comment,
                "score": r.score,
            }
            for r in retrieved
        ]
        try:
            ans_sys, ans_usr = build_answer_prompt(request.question, review_dicts)
            raw_answer = _call_llm_with_json_retry(db, ans_sys, ans_usr)
            answer, sentiment, citations, confidence = _validate_answer_payload(
                raw_answer, retrieved
            )
        except (BudgetExceededError, LLMUnavailableError, LLMInvalidJsonError) as exc:
            logger.warning("Entering degraded mode during ANSWER: %s", exc)
            degraded = True
            answer = DEGRADED_ANSWER
            sentiment = "unknown"
            confidence = "low"
            citations = []

    elapsed_ms = max(1, int((time.perf_counter() - start) * 1000))
    response = AskResponse(
        answer=answer,
        sentiment=sentiment,
        confidence=confidence,
        citations=citations,
        sources=sources,
        stats=stats,
        model=model_name,
        latency_ms=elapsed_ms,
        cached=False,
        degraded=degraded,
    )

    # Save healthy non-empty answers to cache (never cache degraded fallbacks).
    if not degraded and retrieved:
        db.add(
            AnswerCache(
                cache_key=cache_key,
                answer_json=response.model_dump_json(),
            )
        )
        db.commit()

    return response
