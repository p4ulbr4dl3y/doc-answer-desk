# experiments

Тематический [указатель отчётов](../EXPERIMENTS_INDEX.md) помогает найти исследования;
текущие инструкции и настройки ищите через [карту документации](../README.md).

Append-only log of measurements. One file per experiment: `YYYY-MM-DD-<slug>.md`.

Every report answers four things, in this order:

1. **Hypothesis** — what was expected to change, one sentence.
2. **Setup** — command that produced the numbers (verbatim), corpus slice, model + engine flags,
   commit hash. If the flags are not in the file, the numbers are not reproducible.
3. **Numbers** — table plus the raw `--dump` JSON next to it.
4. **Verdict** — accepted / rejected / needs more data, and what changed because of it
   (default in code, spec file, or nothing).

Rules: no experiment without a metric; a metric without a baseline is not a result; the previous
report is the baseline. A regression over 2 percentage points blocks the change until explained.
