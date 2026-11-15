# Architecture: seams, rules and the checks that enforce them

Prose explains. The contract is code (`ports.py`, `stage_kinds.py`, `rules.py`) plus
conformance suites; the enforcement is `make arch`.

## Layers

```
apps/        CLI, HTTP, web          thin: parse args, call services, render
services/    use cases               composition root: registry + spec -> Pipeline;
                               owns durability of application state (jobs, keys,
                               sessions, blobs), local backends frozen (ADR-0076)
plugins/     one port each           heavy deps allowed here and nowhere else
libs/        shared code             wire formats, transports; no ports, no orchestration
packages/eval/  metrics, datasets   depends on core and libs, never on plugins
core/        types, ports, pipeline  pydantic + pyyaml + anyio, nothing else
```

Direction is one-way: `apps -> services -> core`, `plugins -> core + libs`,
`libs -> core`, `eval -> core + libs`. Nothing imports sideways: `apps` never import
each other, and a plugin never imports the runtime (pipeline, registry, spec, rules,
stage kinds), only the contract. `import ocrrag_core` must not pull a heavy dependency.
`session-jsonl` (and its Postgres mirror `session-pg`, selected by
`OCRAG_SESSIONS_BACKEND=jsonl|pg`, ADR-0073 §3) is application data on top of core:
`services` owns the chat use case, `apps` never touch the journal directly. Corpus discovery is a core use case
(`Pipeline.sources()`): the connector enumerates, the core budgets/deduplicates/sorts,
`services` ingests, `apps` render.

Identity has two levels. `index_hash` covers only what the store holds (corpus, ingest
stages, ingest options); `namespace` derives from it. `hash_spec` covers the whole spec
and is diagnostics-only. Sessions bind to the namespace, so a new answerer continues an
old dialogue instead of orphaning the index (ADR-0020).

`apps/cli` and `apps/api` are peers: both build one `PipelineService` per process, ask
through `services` and know nothing about plugins. The HTTP adapter (`apps/api`,
ADR-0018) is Litestar; ingest there is a `202` plus an in-process job, because OCR costs
seconds per page. A dialogue turn goes further: `POST /ask/stream` with a session writes a
`kind: ask` job before the first frame and streams a *follower* of it (ADR-0117), so the
answer outlives the tab and the worker that started it.

The job ledger is one table with two domains (ADR-0120). `ingest` is work over files,
`turn` is a question being answered (ADR-0117); the domain belongs to the row — the journal
document states it from version 6 and the table keeps it in a generated column (ADR-0122) —
so the file queue answers with ingests only (ADR-0121), each domain has its own window,
admission budget, claim lane and stop route, and neither is a derived view of the other.
Leases, fencing, recovery and the claim loop stay shared: two domains are not two ledgers.

Identity is not a stage (ADR-0021). `apps/api` authenticates (tokens, secrets, HTTP
status codes stay there) and produces a `Principal`; `services` authorizes: every use
case takes the principal as an explicit argument, checks a scope and owns the session
owner check. The core never sees a user, and there is no `auth` port: an `auth` stage
would land in `INDEX_PORTS` and make a login method change the index identity.

## Fitness functions

| check | tool | catches |
|---|---|---|
| layer direction | `scripts/arch_check.py` ARCH001/002/003/017/018/021/022/024/030/031/037 | core importing a plugin or an upper layer, a plugin importing another plugin or the runtime, eval importing a plugin, an app importing another app or a plugin, UI/heavy libs |
| port table | `scripts/arch_check.py` ARCH019/011/012/023/026/027 | a port with no stage, a stage with no port, a missing conformance suite, a plugin that never runs it, a broken entry point |
| config surface | `scripts/arch_check.py` ARCH020 | an `*Options` field nobody reads |
| import weight | `packages/core/tests/test_import_hygiene.py` | `torch`/`numpy`/`typer` leaking into core transitively |
| task scope | `scripts/arch_check.py --scope` ARCH013 | a change outside the active task scope |
| AST rules | `scripts/arch_check.py` | see ARCH codes below |
| web semantics | `scripts/web_boundary_check.py` WB01–WB08 (`make web-boundary`) | wire parsing, hard-coded limits, batch loops and unused lib modules |
| rule self-tests | `packages/core/tests/test_arch_rules.py` | a rule that silently stops firing, a code missing from this table |
| behaviour | `conformance/` suites | a plugin that satisfies the type but not the contract |
| typing | `pyright` strict on `packages/core/src`, basic on packages, apps, services and `scripts` | `Any` creep, wrong port signatures |

## ARCH codes

| code | rule | why |
|---|---|---|
| ARCH001 | core must not import a plugin | would make the core depend on a choice |
| ARCH002 | core imports only its allowlist (pydantic, pyyaml, anyio), the stdlib, and never `os.environ` | keeps core importable everywhere; a new dependency is a decision |
| ARCH003 | a plugin must not import another plugin | plugins compose via ports, not imports |
| ARCH004 | no `print()` in library code | output belongs to the app layer |
| ARCH005 | no `assert` outside tests/conformance | stripped by `-O` |
| ARCH006 | core must not compare a plugin `name` | that is behaviour in the wrong layer |
| ARCH007 | no `Pipeline.part()` outside tests/labs | escape hatch must not become an API |
| ARCH009 | no module-level mutable globals unless annotated `Final` | shared state across pipelines |
| ARCH010 | port signatures and return types must be typed, not `Any` | ports are the contract |
| ARCH011 | every port has a `check_<port>` conformance suite, and no suite is orphaned | docs-driven becomes test-driven |
| ARCH012 | every plugin package declares `ocrrag.<port>` entry points | discovery is packaging, not imports |
| ARCH013 | staged files and branch commits are inside an active task scope, or a task this branch closes | one task = one branch = one worktree |
| ARCH014 | core uses anyio, not asyncio/threading | one async backend, cancellable budgets |
| ARCH016 | no bare `except:` / `except: pass` | silent failure is a bug factory |
| ARCH017 | a plugin may import only the core contract: the package root, `.ports`, `.types`, `.errors` | plugins see the contract, never the machinery; a new core module is denied by default |
| ARCH018 | eval may import only the core, libs and itself | eval reads recorded artifacts; shared code lives in a lib, never in a plugin |
| ARCH019 | ports, stage kinds and capability ports agree | a port nobody composes and a stage with no port are both dead |
| ARCH020 | every `*Options` field is read somewhere, as an attribute load, a subscript key or `get`/`pop` | a config knob nobody reads is a promise the core does not keep; a mention is not a read |
| ARCH021 | plugin code must not import `ocrrag_core.testing`/`conformance` | doubles stay in tests, conformance runs from tests |
| ARCH022 | a lib may import only the core, other libs and itself | libs are shared, never composed |
| ARCH023 | the newest `docs/contracts/ports@N.md` (`port: core`) lists exactly the ports in `PORTS` | the contract page cannot drift from the code |
| ARCH024 | core must not import eval, libs, sessions or apps | the dependency arrow points inward |
| ARCH025 | package directory, project name and wheel module agree | a package that does not import under its own name is a trap |
| ARCH026 | every plugin calls `check_<port>()` in its tests | a plugin that skips conformance is only type-compatible |
| ARCH027 | entry point `module:attr` resolves inside the plugin | packaging typos fail before a pipeline is built |
| ARCH028 | every import, workspace or third-party, is a declared `dependencies` entry | one shared `uv` environment hides missing deps until a wheel install |
| ARCH029 | every `packages/*` directory is a known kind | a new layer or package type is a decision, not an accident |
| ARCH030 | an app may import only the core, services, libs and itself | apps are adapters; one app never builds on another |
| ARCH031 | services may import only the core, libs, sessions and itself | the use-case layer must not know an adapter or an engine |
| ARCH032 | every `PluginDeps` field is injected, and every `injects` name is a field | least privilege is structural, not a convention |
| ARCH033 | core carries no non-ASCII user-facing text outside docstrings | return a code, let the adapter word it |
| ARCH034 | services never read `.spec` or a plugin's `.config` | ask the pipeline or the port for data |
| ARCH035 | services import the `ocrrag_core` root, never a submodule | the public core surface is the contract |
| ARCH036 | use cases import the service facade only under `TYPE_CHECKING` | shared values live in `policy.py`; import order is not a dependency |
| ARCH037 | an app imports the facade package of a services subsystem, never its submodules | internal modules may move; the facade is the contract (ADR-0076) |

Codes are stable identifiers: never renumbered, never reused. Gaps in the table are
retired codes. `python scripts/arch_check.py --list` is the authoritative list.

`scripts/size_check.py` is the other fitness function: a source file over 500 lines may
not grow, and a new one may not appear, unless `scripts/size_baseline.json` records the
decision (ADR-0057). It catches a class that quietly becomes several modules' worth of
reasons to change, which import rules cannot see.

`RUF100` (unused noqa) and `ERA001` (commented-out code) cover the rest.

## Adding a stage

1. Add the `Protocol` to `ports.py`, register it in `PORTS`.
2. Add a `StageKind` entry in `stage_kinds.py` (ordering, ingest/query requirement,
   index membership, injected deps). `INGEST_PORTS`, `QUERY_PORTS` and `INDEX_PORTS`
   are derived from that table, never written by hand. A port that is a capability of
   another stage, not a stage itself, goes into `CAPABILITY_PORTS` instead (`lexical`
   is the only one today).
3. Add `conformance/<port>.py` with a `check_<port>` function.
4. Document the port in the newest `docs/contracts/ports@N.md` under `## Ports`.
5. Add a rule to `RULES` only if a composition is invalid (e.g. dim mismatch).
6. No edits to `pipeline.py`, `spec.py` or any `if stage.port == ...`.

`make arch` fails if 1-4 is skipped: ARCH019 catches a port with no stage and a stage
with no port, ARCH011 a missing conformance suite, ARCH023 a contract page that lags.

## Adding a plugin

```toml
[project.entry-points."ocrrag.ocr"]
my_engine = "my_pkg.engine:Engine"
```

The pipeline gets `settings_model` from the plugin and validates the stage `config`
against it at build time. `protocol_version` must be `"<port>@<major>"`; a major
mismatch fails before any document is touched. `make arch` checks the packaging:
ARCH012 the entry point group names a known port, ARCH025 the directory, project name
and wheel module agree, ARCH026 every declared port has a `check_<port>()` call in the
plugin's tests, ARCH027 the `module:attr` target actually resolves.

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
make arch-scope    # ARCH013: staged files + commits since BASE (main locally, PR base in CI)
make lint          # ruff format --check + ruff check
make check         # lint + arch + arch-scope + typecheck + tests + docs-check
make test          # unit + conformance, no e2e/integration/bench
make e2e           # walking skeletons: corpus -> answer with citation, CLI and HTTP
```

`arch_check.py` is a registry: `--list` prints every rule, `--select ARCH017,ARCH020`
runs a subset, `--ignore` skips codes, `--format github` emits CI annotations and
`--format json` is machine-readable. File rules are pure (`analyze_source`), so
`packages/core/tests/test_arch_rules.py` proves each one fires on a synthetic snippet and
stays silent on the legal form. Add a rule by registering it and adding both tests.

## What is deliberately *not* checked

Style preferences, naming, commit message quality beyond `scripts/commit_lint.py`,
plugin performance, prompt quality. Those need review or a benchmark, not a linter.
