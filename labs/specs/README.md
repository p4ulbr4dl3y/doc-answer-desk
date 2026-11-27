# labs/specs

Спеки, которые требуют вендоренного кода из `labs/`, а не воркспейса. Сейчас это
`plugin: agent` (`ocrrag_plugin_answerer_agent`, см. `docs/adr/0115`).

Запускать с `PYTHONPATH=labs`, иначе стадия `answerer` не найдётся в реестре:

```bash
PYTHONPATH=labs uv run ocrrag-api --spec labs/specs/agent.yaml --port 8000
```

`packages/core/tests/test_configs.py` обходит только `configs/**`, поэтому эти спеки в
гейт не попадают: они описывают исследовательский трек, а не прод.
