# Agent / searcher answerer (vendored)

Это бывший `packages/plugin-answerer-agent`. Он вынут из воркспейса и из гейта, потому что
ни одна прод-спека его не включает: в `configs/pipeline/production.yaml` ответчик — `plain`
с `escalate_to: rewrite`. Здесь он остаётся ради `labs/`-трека обучения сеарчера
(`searcher_stop_traces.py`, `deep_v2_rows.py`, `deep_search_rft.py`, `deep_rollout_eval.py`
и т.д.): эти скрипты импортируют модуль по старому имени `ocrrag_plugin_answerer_agent`,
поэтому пакет лежит в `labs/ocrrag_plugin_answerer_agent/` и находится через
`sys.path.insert(<labs>)` в самих скриптах (и `conftest.py` рядом).

Что это значит на практике:

- `make check` его не видит: ни тесты, ни conformance, ни arch-правила.
- Тесты пакета не пережили переезд: они писались под старые `lib-answer` API и удалены
  вместе со старым поведением (`refusal` по тексту, см. ADR-0113). История — в git.
- Прод-контракт `answerer` его не описывает: если когда-нибудь понадобится вернуть его в
  прод, нужен `port@N+1` и ADR, а не «вернуть папку».

См. `docs/adr/0114-*.md`.
