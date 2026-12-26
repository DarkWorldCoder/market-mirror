# One objection → one real experiment

Replace the fictional Fitloop terms with facts about your own product.

## Observation
- Source and date:
- Actual customer evidence or AI-simulated response:
- Exact objection and surrounding context:
- What remains unknown:

## Hypothesis
- The uncertainty we want to investigate:
- The single change we think might help:

## Truthful comparison
- Product and intended audience:
- Facts both versions must preserve:
- Control:
- Variant:
- Everything else held constant:

## Locked prediction (before the real test)
- Simulated winner or decision (record "none" if no clear winner):
- Expected rate, metric and unit (record "not predicted" if absent):
- Forecast SHA-256 from `forecast lock`:
- Lock date and time:
- Saved run directory:

From the repository root, with the CLI set up, use `./mm cli forecast lock --run-dir PATH_TO_RUN` before looking at any real outcomes. Copy the prediction, `sha256` and `locked_at` from the returned entry or `forecast_lock.json`; the lock records the simulation, not actual customer evidence.

## Measurement plan
- Primary outcome and exact numerator/denominator:
- Guardrail and how it will be measured:
- How people will be assigned to versions:
- Planned sample/end condition and analysis:
- Decision rule agreed before looking at results:

## After the real test
Run `./mm cli forecast score --run-dir PATH_TO_RUN --actual @real.json` with the measured values as JSON (use the same metric and rate units as the locked forecast).

- Counts and uncertainty for each version:
- Missing data, changes or other limitations:
- What the actual outcome supports:
- What to test next:

AI-generated buyer reactions are hypotheses. Record real experiment outcomes separately.
Prepared by the MarketMirror maintainer with Codex assistance.
