# ShopSphere AI Service (RAG over Olist Reviews)

Answers customer questions about products and shipping using real Olist Portuguese customer reviews stored in MySQL (`aidb`) and lightweight REST calls (`httpx`) to Gemini or Groq.

## 4-Step RAG Architecture

```mermaid
flowchart LR
    Q["1. Question + Scope\n(Cache Check 24h)"] --> U["2. UNDERSTAND (LLM #1)\nin_scope, category,\nkeywords_pt"]
    U -->|"out of scope"| Refusal["Polite Refusal\n(no DB search)"]
    U -->|"in scope / degraded"| R["3. RETRIEVE (MySQL FULLTEXT)\nTop 40 -> Balanced 8\n(~half >=4*, ~half <=2*)"]
    R --> A["4. ANSWER & VALIDATE (LLM #2)\nCited [R123] summary\nin English (<=120 words)"]
```

## Data-Quality Choice

- Olist reviews are linked to an `order_id`, not an individual line item.
- `scripts/load_reviews.py` imports reviews **only for single-product orders** (`COUNT(DISTINCT product_id) = 1`) with non-empty comment messages, preventing mixed-item review noise.

## Safety Measures

- **Prompt Injection Defense:** Reviews are wrapped inside explicit `--- BEGIN REVIEW [R123] ---` delimiters, and the system prompt treats reviews strictly as untrusted data, ignoring any instructions inside them.
- **Citation Validation:** Every cited `[R123]` ID is checked against the retrieved reviews; invalid IDs are stripped and `confidence` is lowered (`"low"` if none remain).
- **Daily LLM Budget (`usage_daily`):** Increments `llm_calls` before each LLM call and refuses further LLM calls once `AI_DAILY_BUDGET` is reached.
- **Per-User Rate Limit + Gateway Limit:** Enforces `AI_USER_PER_MINUTE` per JWT user (`429`) in addition to Nginx's `1 req/s` (`burst=5`) IP limit on `/api/ai`.
- **Degraded Mode:** When the LLM circuit breaker is `OPEN`, budget is exhausted, or the LLM times out/returns invalid JSON twice, `POST /ai/ask` still returns HTTP `200` (`degraded: true`) with fallback keyword search results and review statistics.

## Known Limits

- Imported Olist reviews are written in **Portuguese**, so step 1 translates intent into Portuguese search keywords before querying MySQL `FULLTEXT`.
- Retrieval relies on lexical keyword matching (`MATCH ... AGAINST`) rather than vector embeddings so the service runs comfortably within a 2 GB RAM server without `torch` or `sentence-transformers`.

## Endpoints

- `GET /health` — Shows `model`, `circuit_state`, `calls_used_today`, and `reviews_count`.
- `POST /ai/ask` — Answers a question (JWT required, 3–500 chars, per-user rate limit).
- `GET /ai/categories` — Public category review counts and average scores.
- `GET /ai/products/top?limit=10` — Public top-reviewed products.
