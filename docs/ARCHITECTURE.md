# Architecture: seams, rules and the checks that enforce them

Prose explains. The contract is code (`ports.py`, `stage_kinds.py`, `rules.py`) plus
conformance suites; the enforcement is `make arch`.

## Layers

```
apps/        CLI, HTTP, web          thin: parse args, call services, render
services/    use cases               composition root: registry + spec -> Pipeline
plugins/     one port each           heavy deps allowed here and nowhere else
libs/        shared code             wire formats, transports; no ports, no orchestration
packages/eval/  metrics, datasets   depends on core and libs, never on plugins
core/        types, ports, pipeline  pydantic + pyyaml + anyio, nothing else
```

Direction is one-way: `apps -> services -> core`, `plugins -> core + libs`,
`libs -> core`, `eval -> core + libs`. Nothing imports sideways. A plugin never
imports the runtime (pipeline, registry, spec, rules, stage kinds), only the contract.
`import ocrrag_core` must not pull a heavy dependency.

## Fitness functions

| check | tool | catches |
|---|---|---|
| layer direction | `scripts/arch_check.py` ARCH001/002/003 | core importing a plugin, a plugin importing a plugin, UI/heavy libs |
| import weight | `tests/test_import_hygiene.py` | `torch`/`numpy`/`typer` leaking into core transitively |
| task scope | `scripts/arch_check.py --scope` ARCH013 | a change outside the active task scope |
| AST rules | `scripts/arch_check.py` | see ARCH codes below |
| behaviour | `conformance/` suites | a plugin that satisfies the type but not the contract |
| typing | `pyright` strict on `packages/core/src`, basic elsewhere | `Any` creep, wrong port signatures |

## ARCH codes

| code | rule | why |
|---|---|---|
| ARCH001 | core must not import a plugin | would make the core depend on a choice |
| ARCH002 | core must not import UI/heavy libs, `os.environ` | keeps core importable everywhere |
| ARCH003 | a plugin must not import another plugin | plugins compose via ports, not imports |
| ARCH004 | no `print()` in library code | output belongs to the app layer |
| ARCH005 | no `assert` outside tests/conformance | stripped by `-O` |
| ARCH006 | core must not compare a plugin `name` | that is behaviour in the wrong layer |
| ARCH007 | no `Pipeline.part()` outside tests/labs | escape hatch must not become an API |
| ARCH009 | no module-level mutable globals | shared state across pipelines |
| ARCH010 | port signatures must be typed, not `Any` | ports are the contract |
| ARCH011 | every port has a conformance suite | docs-driven becomes test-driven |
| ARCH012 | every plugin package declares `ocrrag.<port>` entry points | discovery is packaging, not imports |
| ARCH013 | staged files are inside an active task scope | one task = one branch = one worktree |
| ARCH014 | core uses anyio, not asyncio/threading | one async backend, cancellable budgets |
| ARCH016 | no bare `except:` / `except: pass` | silent failure is a bug factory |

`RUF100` (unused noqa) and `ERA001` (commented-out code) cover the rest.

## Adding a stage

1. Add the `Protocol` to `ports.py`, register it in `PORTS`.
2. Add a `StageKind` entry in `stage_kinds.py` (ordering, ingest/query, injected deps).
3. Add `conformance/<port>.py` with a `check_<port>` function.
4. Add a rule to `RULES` only if a composition is invalid (e.g. dim mismatch).
5. No edits to `pipeline.py`, `spec.py` or any `if stage.port == ...`.

`make arch` fails if 1-4 is skipped.

## Adding a plugin

```toml
[project.entry-points."ocrrag.ocr"]
my_engine = "my_pkg.engine:Engine"
```

The pipeline gets `settings_model` from the plugin and validates the stage `config`
against it at build time. `protocol_version` must be `"<port>@<major>"`; a major
mismatch fails before any document is touched.

## Rules that are soft on purpose

`RULES` (`rules.py`) run at build in two phases. `before_setup` checks declarations and
fails before any expensive work: missing stages, hybrid retrieval without a lexical index,
OCR options the engine does not support, answer context window. `after_setup` runs once all
plugins are initialised and checks values that only exist after `setup()` - currently the
embedder/store dim match, because a store learns its `dim` from its settings. Cost is
milliseconds either way; a failed `after_setup` rule closes the plugins it just built.

## Commands

```
make arch          # scripts/arch_check.py (fast, part of `make check`)
make arch-scope    # ARCH013 against staged files; BASE=origin/main in CI
make lint          # ruff format --check + ruff check
make check         # lint + arch + arch-scope + typecheck + tests + docs-check
```

## What is deliberately *not* checked

Style preferences, naming, commit message quality beyond `scripts/commit_lint.py`,
plugin performance, prompt quality. Those need review or a benchmark, not a linter.
