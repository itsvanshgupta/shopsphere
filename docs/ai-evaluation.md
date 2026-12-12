# ShopSphere AI Service Evaluation Report

- **Date (UTC):** 2026-12-12
- **Target URL:** `http://localhost:8080/api`
- **Model:** `gemini-3.5-flash-lite`
- **Total Questions Evaluated:** 60 (40 sentiment, 10 out-of-scope, 5 prompt injections, 5 cache repeats)

## Summary Metrics

| Metric | Value | Notes |
| --- | --- | --- |
| **Sentiment Accuracy** | 92.5% (37/40) | Balanced top-product sample (`review_count >= 30`) |
| **Majority-Class Baseline** | 90.0% | Always predicting `mixed` |
| **Citation Validity** | 100.0% (40/40) | `confidence != "low"` and every cited ID in `sources` |
| **Guardrail Refusal Rate** | 100.0% (15/15) | Out-of-scope: 10/10, Prompt injection: 5/5 |
| **Uncached Latency (p50 / p95)** | 1974 ms / 2696 ms | Across 55 uncached requests |
| **Cache Hit Rate (Repeated Set)** | 80.0% (4/5) | Exact repeat of 5 sentiment questions |
| **Avg LLM Calls / Uncached Question** | 1.65 | Measured via `/health` `calls_used_today` delta (91 calls) |

## Sentiment Confusion Matrix

| Actual \ Predicted | positive | mixed | negative | unknown |
| --- | --- | --- | --- | --- |
| **positive** | 0 | 3 | 0 | 0 |
| **mixed** | 0 | 36 | 0 | 0 |
| **negative** | 0 | 0 | 1 | 0 |

## Limitations (Honest Assessment)

1. **Portuguese Reviews vs. English Queries:** Customer reviews are in Portuguese while questions and answers are in English, so keyword extraction must bridge two languages.
2. **Lexical Keyword Search:** Retrieval uses MySQL `FULLTEXT` keyword matching (`MATCH ... AGAINST`) rather than semantic vector embeddings, so synonyms not guessed in `keywords_pt` can miss relevant reviews.
3. **Star-Rating Ground Truth:** Expected sentiment (`positive >= 4.0`, `negative <= 3.0`, else `mixed`) is derived from average star ratings rather than human-labeled review text.
4. **Class Imbalance in Top Products:** High-volume Olist products skew heavily positive, so few `negative` or `mixed` products may meet the `>= 30` reviews threshold even with balanced sampling.
5. **Small Evaluation Sample:** Evaluating up to 40 sentiment items and 15 guardrail prompts provides directional validation within free-tier rate limits rather than exhaustive benchmark coverage.
