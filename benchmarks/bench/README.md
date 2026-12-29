# MarketMirror-Bench

Scores MarketMirror's simulated answers against what real people did, next to simpler comparators, on open human data. The goal is an honest public record, misses included. A method that does not beat the comparators is reported as such.

| Suite | Human data | Task | Methods |
|---|---|---|---|
| `upworthy` | [Upworthy Research Archive](https://upworthy.natematias.com) (Matias et al. 2021, CC BY 4.0): real headline A/B tests with clicks | Pick the headline that got the most clicks | `chance`, `generic_reader` (no persona), `persona_panel` (people from a prepared run vote) |
| `twin2k` | [Twin-2K-500](https://huggingface.co/datasets/LLM-Digital-Twin/Twin-2K-500) (Toubia et al. 2025, CC BY 4.0) | Predict each person's wave-4 answers from waves 1-3. The default slice is the 40 "would you buy this product at this price" questions | `majority` (leave-one-out), `no_persona`, `demographics_only` (the person's 14 demographic answers, no summary call), `twin` |
| `mind` | [MIND](https://msnews.github.io/) (Wu et al. ACL 2020, Microsoft Research License Terms — non-commercial research use) | Rank candidate news headlines given a user's recent click history (titles only) | `chance`, `popularity` (leave-one-out CTR), `no_persona`, `history_reader` |

The three suites report these metrics:

- **Upworthy:** top-choice accuracy and the Spearman correlation with the real click rates.
- **Twin-2K-500:**
  - accuracy;
  - accuracy normalised by each person's own test-retest agreement (the same questions in waves 1-3 against wave 4);
  - Brier score on buy / don't buy;
  - predicted against real purchase share;
  - rank correlation: per question, the Spearman correlation across people between predicted and real answers, averaged over the questions where both vary. It says how well a method tells people apart, which accuracy hides;
  - SD ratio: per question, the spread of the predicted answers across people divided by the spread of the real ones, averaged over the questions where the real answers vary. Below 1 means the simulated people are more alike than real people;
  - persona ladder: what each richer persona adds over the next simpler one that ran (no persona, then demographics only, then the full twin), as the accuracy gain on the same people with a paired 95% interval, plus the change in rank correlation and SD ratio. In 19 pre-registered studies, twins built from 500+ answers beat demographics-only twins on correlation with real answers (0.197 against 0.145) but not on individual accuracy (0.748 against 0.746) ([arXiv 2509.19088](https://arxiv.org/abs/2509.19088)), so the ladder reports both rather than assuming a richer persona helps.
- **MIND:** AUC and top-1 accuracy with 95% bootstrap intervals.
- **All:** calls and tokens per method.

## Run

A dry run is the default. It prints the number of calls and a cost estimate and spends nothing.

```bash
python backend/claude_cli/mirofish.py bench --suite upworthy --data upworthy-archive-confirmatory-packages.csv --n 50
python backend/claude_cli/mirofish.py bench --suite twin2k --fetch --n 20
python backend/claude_cli/mirofish.py bench --suite mind --data <mind-dir> --n 50
```

Add `--approve-spend` to call the configured model (`LLM_MODEL_NAME`); no backend server is needed. `persona_panel` needs `--run-dir` of a prepared run, whose people vote. Download the Upworthy packages CSV from [OSF](https://osf.io/jd64p/). `--fetch` downloads Twin-2K-500 rows from Hugging Face into `benchmarks/bench/cache/`, which is gitignored.

The sample is fixed: ids are hashed with a salt. The same command picks the same tests and people, so runs are reproducible without committing the data. Results are written to `benchmarks/bench/results/bench_<suite>.json` and `.md`.

## Record a paid run

The bench writes `bench_<suite>.json` and `bench_<suite>.md` under `results/`. Copy both into `results/YYYY-MM-DD/` (use a distinct subdirectory for multiple runs on the same date) before running another benchmark. Preserve the original output; do not commit API keys, downloaded datasets or private inputs.

Append an entry to [RESULTS.md](RESULTS.md), including misses and failed or incomplete methods. Use the following template; replace each bracketed field with the actual run's recorded information. Do not infer missing metrics.

```markdown
## YYYY-MM-DD: [suite and run name]

- Model: [exact model identifier]
- Access: [provider/API or local gateway]
- Sample: [dataset/version, number of tests or people and questions, salt/selection]
- Run: [command, relevant settings, panel/run directory if applicable]
- Raw outputs: [relative links to the saved JSON and Markdown]

| Method | Primary metric | 95% interval (if reported) | Other suite metrics | Calls/tokens |
|---|---|---|---|---|
| [first method, including baseline] | | | | |
| [repeat for every method attempted] | | | | |

### Caveats

- [Sample limitations and potential data memorisation]
- [Persona fit, skipped methods, failures, missing metrics or other deviations]
```

Use the suite-specific metrics listed above, including every comparator and the results that did not improve on the baseline. If a value was not reported, mark it as unavailable, not zero.

## Caveats

- Both datasets predate current models' training data, so memorisation is possible. In particular, Upworthy headlines were public, so a model may recall which headline won.
- A good score here is evidence for these tasks only, not for a particular market.
- Results of every paid run are in [RESULTS.md](RESULTS.md), misses included. The first run (1 November 2026) found a plain no-persona prompt beat the persona panel at picking Upworthy winners (64% vs 44%).
