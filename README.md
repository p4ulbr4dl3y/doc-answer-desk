# ocrrag

OCR-RAG с плагинной архитектурой: ядро не знает про OCR-движки, векторные БД и UI.

```
packages/core/     IR, порты, registry, pipeline, conformance   (владелец: S1)
packages/plugin-*/ реализации портов
apps/{cli,api}/    адаптеры поверх services
configs/pipeline/  пайплайн как данные (yaml)
docs/              CONVENTIONS, contracts, adr, tasks
```

Начало работы: `AGENTS.md` -> `docs/CONVENTIONS.md` -> `docs/contracts/ports@2.md`.

```
make check     # lint + arch + size + types + unit + conformance + docs-check
make test-all  # + integration + e2e
make bench     # optional bench tests; timings are not a PR gate
```
