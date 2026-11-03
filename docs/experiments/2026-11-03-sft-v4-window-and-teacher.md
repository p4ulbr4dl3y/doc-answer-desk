# v4: the served window, the fact gate, and a teacher that is one slow core

- **date**: 2026-11-03
- **task**: `s2-sft-v4`
- **status**: collecting the top-up; nothing trained yet

v3 proved the recipe works and lost on exactly one category: tables, number recall 0.750
against deepseek's 0.882. v4 changes one factor - the data - and this note records what was
measured before spending a single training hour, including one idea that looked obviously
right and did not survive its own measurement.

## The window had to be fixed first

`plain.yaml` served 6000 chars, picked on latency alone (`labs/lfm3_window.py`: 6k -> 5.2 s,
12k -> 9.7 s). The sweep that only looks at seconds picks 6k. The sweep that looks at whether
the answer could possibly be there does not:

| window | chars per hit | gold chunk survives | reference text present |
|---|---|---|---|
| 4000 | 3200 | 67.7% | - |
| 6000 | 1500 | 66.8% (tables) | **70.0%** |
| 8000 | 3200 | 83.0% | - |
| 10000 | 3200 | 87.0% | - |
| **12000** | **3200** | **87.6%** | **90.1%** |
| 16000 | 3200 | 89.0% | - |
| 24000 | 3200 | 90.2% | 91.2% (what v3 trained on) |

Above 12k the curve is flat and the latency is not. 12k it is, in `plain.yaml` and in
`labs/sft_spec.tmpl.yaml`. Training was 91.2% and serving is now 90.1%: the last 1.1 points
cost 12k chars per answer and do not buy a category.

## The paid rows were re-cut, not re-asked

`labs/sft_repack.py` re-windows the 1356 rows bought for v1 to the served shape without a new
teacher call: `1200 repacked, 140 need a new answer, 16 have no recorded window`. A row that
loses a citation keeps its target and is marked `usable: false` plus `needs_repair`. Cost of
the window change: zero.

## The fact gate was wrong, and it was rejecting right answers

The v4-B test-bucket run reported `fact recovered 11/17` while the teacher was right. The
gate asked "is the reference a substring of the answer", and a table reference is a cell -
`38,7 — Образование` - which is never a substring of a sentence. Nine of seventeen positives
were thrown away by a test that could not pass.

The gate now requires **the number and the label**: `_tighten` folds `106 350` into `106350`,
`_numbers_agree` demands the first number behind a digit boundary and only long-enough
siblings (a section number `9.6` or a bare `1` must not be required), and `_words_agree` asks
that half the label words travel with the number, matched on five-letter stems so Russian
inflection passes. A boilerplate set keeps self-referential words (`строка`, `столбец`,
`значение`) and **all month names** out of the label: `август` agrees in every row of a
column and once let `-24,9 — Фармацевтика` pass an answer about металлургия.

Measured on the same run: **17/17**, from 11/17. Measured on the old dataset: 885 positives,
**83 fail** the new gate, down from 132 under the substring rule. Fifteen cases pinned in
`tests/test_sft_fact_gate.py`; six of them are answers that must pass, every one of them was
rejected by the old gate.

The same single spelling of the gate now guards the export (`labs/lfm3_export.py
--keep-unverified`), so a paid row cannot slip into training by being written by a stale
builder.

## A teacher that refuses for the right reason

`positive-refused` is a new label: the window contained the fact and the teacher refused
anyway. Under the fixed gate there are 74 of those in the old data - the fact is there, the
model still says `ОТКАЗ` - and they are the most instructive rows we own, so they are kept
with `usable: false` rather than deleted.

## Batching: measured, rejected

The teacher host is one vCPU with 925 MB of RAM:

```
nproc            -> 1
load average     -> 10.85    (six or eight concurrent agy processes)
Mem 925 MB       -> 871 used
```

Eight concurrent calls took the per-call time from 28 s to 66 s and did not raise throughput
(about 3 calls a minute at concurrency 4, still about 3 at 6). The obvious answer is fewer,
bigger requests - K windows in one call. Measured on 12 table chunks whose truth is known:

| arm | seconds per sample | fact correct | notes |
|---|---|---|---|
| K=1, medium | **30.6** | **12/12** | baseline |
| K=4, strict schema | - | - | **502 on 3/3 groups**: `additionalProperties: false` inside `items` makes `agy` return SUCCESS with an empty `structured_output` |
| K=4, loose schema (by hand on the VPS) | 34.0 | 4/4 | works, all four citations from their own window |
| K=1, `gemini-3.8-flash-low` | 27.2 | **12/12** | 0 thinking tokens, often nested JSON, not faster |

Batching does not help, and the reason is the interesting part: `thinking_tokens: 18495` for
K=4, about 4.6k per task - the teacher thinks once per window no matter how they are packed.
Four samples cost 136 s batched against 122 s served one at a time. Thinking is per sample;
the ~7k tokens of CLI overhead that batching amortises was never the cost.

Effort does not help either. `flash-low` produces zero thinking tokens and still takes 27 s a
sample, because the wait is a single CPU core running Node, ssh and TLS, not the model. On an
idle VPS the same call was measured at 3.5 s, which is how the ceiling was found.

Consequence: the top-up is sized to the wall clock, not to an invention. 500 chunks (350
table, 150 plain) with `--negatives-share 0.3` is about 1000 teacher calls at ~5 a minute,
3.5 h, run as a soak.

## Why a table chunk is asked only half the time

`windows.jsonl` records where the source chunk sat, so a failure of retrieval can be told
apart from a failure of packing:

| where the source chunk ended up | share of 83 table-heavy windows |
|---|---|
| inside the packed window | **48** |
| retrieved but packed out by the character budget | **25** |
| never retrieved at all | 10 |

Retrieval is not the problem: the median source rank is 0 and the 80th percentile is 2. The
12 000-character budget is. Eight hits at up to 3200 characters are 25 600 characters of
candidate context against a 12 000 budget, so about four hits fit and anything at rank 5 or
below is dropped after being found. That is the served behaviour too - `plain.yaml` has the
same three numbers - so the top-up does not paper over it: the row is kept as `window-miss`,
no answer call is spent on a question production could never answer, and the refusal row is
generated from the same window, which makes those refusals honest near-misses rather than
synthetic "not in the documents" claims. Raising the budget to 16 000 buys 1.4 points of gold
survival overall and costs 30% more prefill per answer; that is a serving decision to take on
its own measurement, not a quiet fix inside a dataset build.

## What the builder does with a row it does not believe

Nothing is deleted, everything is labelled:

| label | meaning |
|---|---|
| `window-miss` | retrieval never showed the fragment: no answer call is made, the row is kept, the refusal row is still generated from the same window |
| `positive` + `usable: false` | refused with the fact in the window, or the fact is not in the answer |
| `positive-refused` | refused although the fact was there |
| `rejected-question` | the question names the table instead of the cell, or answers itself from one number |
| `ambiguous` / `duplicate` | does not carry the fact / says the same thing twice |

The refusal share is held at 30-35% by `--negatives-share`, bucketed by `chunk_id` so a
resumed run skips exactly the same refusals.

## Numbers so far

| run | chunks | records | positives | fact correct | window-miss | cost |
|---|---|---|---|---|---|---|
| pilot (30) | 30 | 60 | 30 | 21/30 (old gate) | - | flat |
| v4-B test bucket | 28 | 55 | 17 | 17/17 (new gate) | 9 | flat |
| top-up | 500 | - | - | - | - | flat |

`cost_usd` is `null` on every row the teacher answered: `agy` reports no price and the
subscription is flat, so `0` would be a lie and `sft_build.meter()` returns `None` instead.

## Next

Merge into `plain-v2`, export to TRL, train v4 from scratch with the v3 recipe, evaluate on
the same split with `labs/stand_eval.py --by-category`. The number that has to move is
`table-cell` recall: 0.750 is the whole gap.
