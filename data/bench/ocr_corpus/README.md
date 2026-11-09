# Generated OCR evaluation corpus

Do not hand-edit these files. Regenerate them:

```bash
cd apps/ml
uv run python ../../scripts/make_ocr_eval_docs.py --out ../../eval/ocr_corpus
```

`ground_truth.jsonl` is written by the same command that draws the pages, so the
transcript cannot drift from the pixels. Every line is recorded as it is drawn, and
each fixture is checked against its own PDF text layer before it is written.
Regeneration is byte-deterministic: the trailer id, the dates and the embedded font
subset are all pinned, so a rebuild shows up as a real diff or not at all.

The corpus is read by `eval/ocr_eval.py`; see `eval/OCR_QUALITY_EVAL.md` for what
each document is there to break and for the numbers measured against it.
