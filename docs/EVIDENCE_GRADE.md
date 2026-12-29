# Understanding the evidence grade

The A–D grade is a heuristic based on what a run recorded, not a probability of correctness, confidence interval, or guarantee that a simulated result will generalize to real customers.

## Points

| Evidence from the run | Points | Why |
|---|---:|---|
| At least 200 people answered | +2 | More simulated responses give more observations. |
| 50–199 people answered | +1 | Some evidence, but fewer observations. |
| 1–49 people answered | 0 | A small sample is only a sketch. |
| No people answered | 0 | No sample-size credit. |
| At least 3 seeds and at least 80% winner agreement | +2 | Checks repeatability across seeds. |
| Otherwise, at least 2 seeds and at least 60% winner agreement | +1 | Some repeatability. |
| One seed or insufficient agreement | 0 | No evidence of repeatability. |
| Semantic similarity rating (SSR) used | +1 | Ratings come from the simulated people's own words. |
| Retest agreement at least 70% | +1 | Checks consistency over a simulated week. |
| Retest agreement below 50% | −1 | Low consistency weakens the result. |
| Retest agreement 50–69% (or no retest) | 0 | No bonus or penalty. |
| A real-answer check recorded (overlap, PPI or a nonzero real sample) | +2 | Compares simulation with human answers. |
| Real check says simulated answers are too alike or too spread out | −1 | The simulated spread does not match the real spread. |
| At least two model providers recorded calls | +1 | Reduces reliance on a single provider. |
| Uniform feelings, caricature or positive skew flagged | −1 per flag, maximum −2 | Warns about unrealistic emotion patterns. |

Sample size comes from survey responses with answers, or, if none, distinct feed-session agent IDs. Missing optional evidence earns no points.

## Letter and adjustments

| Grade | Initial points | How to use it |
|---|---:|---|
| A | 7 or more | Firm enough to act on, within stated margins. |
| B | 5–6 | A solid direction; confirm with a small real test. |
| C | 3–4 | A direction only; test with real people before spending. |
| D | Below 3 | A sketch; do not act on it without real data. |

Without a real-answer check, A is capped at B. Then, also without a real-answer check, the grade drops one letter (never below D) when at least half of the country-labelled profiles are in less-covered markets, using the rounded percentage. Missing country labels are excluded from the coverage calculation. The points themselves never change during these letter adjustments.

The coverage heuristic treats the US, UK, Canada, Australia, New Zealand and Ireland as well-covered markets. It is a rough split, not a measured ranking of countries. See the sources cited in the implementation: [arXiv 2605.16193](https://arxiv.org/abs/2605.16193) and [arXiv 2502.16534](https://arxiv.org/abs/2502.16534). Grounding profiles in local records can help, but does not replace a real-answer check.

The [implementation](../backend/app/services/evidence.py) is the source of truth for the scoring rules, thresholds and coverage aliases. The dashboard records the points and reasons so readers can inspect what actually applied.
