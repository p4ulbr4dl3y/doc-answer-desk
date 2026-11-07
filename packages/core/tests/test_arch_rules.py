"""Self-tests for `scripts/arch_check.py`: a checker that cannot fail is decoration.

File rules are pure, so most tests are synthetic snippets: one snippet, one expected
code. Repo rules are exercised against a minimal tree in `tmp_path`. The final tests
keep the rule table, the CLI and `docs/ARCHITECTURE.md` in sync.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
_SPEC = importlib.util.spec_from_file_location("arch_check", ROOT / "scripts/arch_check.py")
assert _SPEC is not None
assert _SPEC.loader is not None
arch = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = arch  # dataclasses resolve annotations through sys.modules
_SPEC.loader.exec_module(arch)

CORE = "packages/core/src/ocrrag_core/sample.py"
PLUGIN = "packages/plugin-demo/src/ocrrag_plugin_demo/sample.py"
OTHER_PLUGIN = "packages/plugin-other/src/ocrrag_plugin_other/sample.py"
LIB = "packages/lib-demo/src/ocrrag_lib_demo/sample.py"
EVAL = "packages/eval/src/ocrrag_eval/sample.py"
APP = "apps/cli/src/ocrrag_cli/sample.py"
OTHER_APP = "apps/api/src/ocrrag_api/sample.py"
SERVICE = "services/src/ocrrag_services/sample.py"


CORE_MODULES = frozenset(arch._core_module_names(ROOT))


def codes(source: str, path: str = CORE) -> list[str]:
    parsed = arch.Source.parse(ROOT / path, source, CORE_MODULES)
    return sorted(v.code for v in arch.analyze_source(parsed))


def package(
    root: Path,
    dir_name: str,
    *,
    modules: tuple[str, ...] | None = None,
    entry_points: dict[str, dict[str, str]] | None = None,
    project_name: str | None = None,
) -> arch.Package:
    return arch.Package(
        path=root / "packages" / dir_name,
        dir_name=dir_name,
        project_name=project_name or f"ocrrag-{dir_name}",
        modules=modules or (f"ocrrag_{dir_name.replace('-', '_')}",),
        entry_points=entry_points or {},
        dependencies=(),
    )


# --- file rules ------------------------------------------------------------


def test_core_cannot_import_a_plugin():
    assert codes("from ocrrag_plugin_ocr_unlimited import engine") == ["ARCH001"]


def test_core_cannot_import_heavy_or_ui_libraries():
    assert codes("import torch\nimport typer\n") == ["ARCH002", "ARCH002"]


def test_core_third_party_surface_is_an_allowlist():
    assert codes("import pydantic\nimport yaml\nimport anyio\n") == []
    # Not heavy, not UI, still not core: a new dependency is a decision.
    assert codes("import redis\n") == ["ARCH002"]
    assert (
        "limited to anyio, pydantic, yaml"
        in arch.analyze_source(arch.Source.parse(ROOT / CORE, "import redis\n", CORE_MODULES))[
            0
        ].message
    )


def test_core_cannot_read_os_environ_but_may_import_os():
    assert codes("import os\n\nprint(os.sep)\n") == ["ARCH004"]
    assert codes("import os\n\nvalue = os.environ['X']\n") == ["ARCH002"]
    assert codes("from os import environ\n\nvalue = environ['X']\n") == ["ARCH002"]


def test_plugin_cannot_import_another_plugin():
    assert codes("from ocrrag_plugin_other import engine", PLUGIN) == ["ARCH003"]


def test_plugin_may_import_itself():
    assert codes("from ocrrag_plugin_demo import helpers", PLUGIN) == []


def test_print_is_banned_in_library_code():
    assert codes("print('debug')") == ["ARCH004"]


def test_assert_is_banned_outside_tests_and_conformance():
    assert codes("assert value, 'boom'") == ["ARCH005"]
    conformance = "packages/core/src/ocrrag_core/conformance/ocr.py"
    assert codes("assert value, 'boom'", conformance) == []


def test_core_cannot_dispatch_on_a_plugin_name():
    assert codes("if plugin.name == 'giga':\n    pass\n") == ["ARCH006"]


def test_pipeline_part_is_banned_outside_tests():
    assert codes("pipeline.part('store')", PLUGIN) == ["ARCH007"]


def test_module_level_mutable_globals_are_banned():
    assert codes("REGISTRY = {}\n") == ["ARCH009"]
    # An annotation is not a defence: the mutable value is still shared state.
    assert codes("REGISTRY: dict[str, int] = {}\n") == ["ARCH009"]
    # `Final` is the explicit declaration that the value is a constant.
    assert codes("REGISTRY: Final[dict[str, int]] = {}\n") == []
    assert codes("PORTS: dict[str, type] = {}\n") == []
    # A comprehension builds the same shared container, just less visibly.
    assert codes("NAMES = [name for name in ('a',)]\n") == ["ARCH009"]
    assert codes("NAMES = {name: 1 for name in ('a',)}\n") == ["ARCH009"]
    assert codes("NAMES = {name for name in ('a',)}\n") == ["ARCH009"]
    # Derived immutable tuples are fine.
    assert codes("NAMES = tuple(name for name in ('a',))\n") == []


def test_port_signatures_must_not_be_any():
    ports = "packages/core/src/ocrrag_core/ports.py"
    assert codes("def search(query: Any) -> None: ...\n", ports) == ["ARCH010"]
    assert codes("def search(query: str) -> Any: ...\n", ports) == ["ARCH010"]
    assert codes("def setup(settings: Any, deps: Mapping[str, Any]) -> None: ...\n", ports) == [
        "ARCH010"
    ]
    assert codes("def setup(settings: BaseModel, deps: PluginDeps) -> None: ...\n", ports) == []


def test_core_cannot_use_asyncio_directly():
    assert codes("import asyncio\n") == ["ARCH014"]


def test_bare_and_silent_except_are_banned():
    assert codes("try:\n    run()\nexcept:\n    log()\n") == ["ARCH016"]
    assert codes("try:\n    run()\nexcept ValueError:\n    pass\n") == ["ARCH016"]
    assert codes("try:\n    run()\nexcept ValueError as error:\n    log(error)\n") == []


def test_plugin_cannot_import_core_runtime():
    assert codes("from ocrrag_core.pipeline import Pipeline", PLUGIN) == ["ARCH017"]
    assert codes("from ocrrag_core import registry", PLUGIN) == ["ARCH017"]
    # Default deny: a module added to the core is not plugin API until it is allowlisted.
    assert codes("from ocrrag_core.tracing import Tracer", PLUGIN) == ["ARCH017"]
    # `from ocrrag_core import x` is a submodule only when `x` really is a module.
    assert codes("from ocrrag_core import estimate_tokens", PLUGIN) == []
    assert codes("from ocrrag_core import Hit, Spec", PLUGIN) == []


def test_eval_cannot_import_a_plugin():
    assert codes("from ocrrag_plugin_ocr_unlimited import parser", EVAL) == ["ARCH018"]
    assert codes("from ocrrag_session_jsonl import log", EVAL) == ["ARCH018"]


def test_eval_may_import_core_and_libs():
    assert codes("from ocrrag_lib_uocr_format import parser", EVAL) == []
    assert codes("from ocrrag_core.eval import ndcg_at_k", EVAL) == []


def test_app_may_import_core_and_services():
    assert codes("from ocrrag_core import Answer", APP) == []
    assert codes("from ocrrag_services import PipelineService", APP) == []


def test_app_cannot_import_another_app_or_a_plugin():
    assert codes("from ocrrag_api import create_app", APP) == ["ARCH030"]
    assert codes("from ocrrag_plugin_ocr_unlimited import engine", APP) == ["ARCH030"]
    assert codes("from ocrrag_session_jsonl import log", APP) == ["ARCH030"]
    assert codes("from ocrrag_cli import main", OTHER_APP) == ["ARCH030"]


def test_services_may_import_core_and_the_session_journal():
    assert codes("from ocrrag_core import Pipeline", SERVICE) == []
    assert codes("from ocrrag_session_jsonl import SessionLog", SERVICE) == []
    assert codes("from ocrrag_session_pg import PgSessionLog", SERVICE) == []


def test_services_cannot_import_an_app_or_a_plugin():
    assert codes("from ocrrag_cli import main", SERVICE) == ["ARCH031"]
    assert codes("from ocrrag_plugin_answerer_agent import answerer", SERVICE) == ["ARCH031"]


def test_plugin_cannot_import_core_test_doubles():
    assert codes("from ocrrag_core.testing import FakeStore", PLUGIN) == ["ARCH021"]
    assert codes("from ocrrag_core.conformance import check_ocr", PLUGIN) == ["ARCH021"]
    assert codes("from ocrrag_core import testing", PLUGIN) == ["ARCH021"]


def test_lib_depends_on_core_only():
    assert codes("from ocrrag_plugin_ocr_unlimited import engine", LIB) == ["ARCH022"]
    assert codes("from ocrrag_eval.replay import replay", LIB) == ["ARCH022"]
    assert codes("from ocrrag_core.types import Block", LIB) == []
    assert codes("from ocrrag_lib_other import helper", LIB) == []


def test_core_cannot_import_upper_layers():
    assert codes("from ocrrag_eval.replay import replay", CORE) == ["ARCH024"]
    assert codes("from ocrrag_lib_uocr_format import parser", CORE) == ["ARCH024"]
    # A plugin import is ARCH001's job, not a second violation.
    assert codes("from ocrrag_plugin_ocr_unlimited import engine") == ["ARCH001"]


# --- repo rules ------------------------------------------------------------


def test_port_stage_map_rejects_orphans_and_double_duty(tmp_path):
    repo = arch.Repo(
        root=tmp_path,
        ports=frozenset({"ocr", "lexical"}),
        stage_kinds=frozenset({"ocr", "ghost"}),
        capability_ports=frozenset({"lexical", "ocr"}),
    )
    violations = arch._check_port_stage_map(repo)
    assert {v.code for v in violations} == {"ARCH019"}
    messages = sorted(v.message for v in violations)
    assert messages == [
        "port 'ocr' is both a stage and a capability - pick one",
        "stage kind 'ghost' has no port in PORTS",
    ]


def test_port_stage_map_accepts_a_consistent_table(tmp_path):
    repo = arch.Repo(
        root=tmp_path,
        ports=frozenset({"ocr", "lexical"}),
        stage_kinds=frozenset({"ocr"}),
        capability_ports=frozenset({"lexical"}),
    )
    assert arch._check_port_stage_map(repo) == []


def test_dead_options_field_is_reported(tmp_path):
    core = tmp_path / "packages/core/src/ocrrag_core"
    core.mkdir(parents=True)
    (core / "types.py").write_text("class SampleOptions:\n    live: int = 1\n", encoding="utf-8")
    plugin = tmp_path / "packages/plugin-demo/src/ocrrag_plugin_demo"
    plugin.mkdir(parents=True)
    (plugin / "engine.py").write_text("def run(opts):\n    return opts.live\n", encoding="utf-8")
    repo = arch.Repo(root=tmp_path, options_fields={"SampleOptions": ("live", "dead")})
    violations = arch._check_dead_options(repo)
    assert [v.code for v in violations] == ["ARCH020"]
    assert [v.message for v in violations] == [
        "SampleOptions.dead is never read - wire it or delete it"
    ]


def test_a_mention_is_not_a_read(tmp_path):
    """Docstrings, log strings and assignments must not hide a dead config field."""
    core = tmp_path / "packages/core/src/ocrrag_core"
    core.mkdir(parents=True)
    (core / "types.py").write_text("class SampleOptions:\n    live: int = 1\n", encoding="utf-8")
    plugin = tmp_path / "packages/plugin-demo/src/ocrrag_plugin_demo"
    plugin.mkdir(parents=True)
    (plugin / "engine.py").write_text(
        '"""SampleOptions.mentioned lives only in this docstring."""\n'
        "\n"
        "def run(opts):\n"
        "    opts.mentioned = 1\n"
        '    log("mentioned")\n'
        "    return opts.live\n",
        encoding="utf-8",
    )
    repo = arch.Repo(root=tmp_path, options_fields={"SampleOptions": ("live", "mentioned")})
    assert [v.message for v in arch._check_dead_options(repo)] == [
        "SampleOptions.mentioned is never read - wire it or delete it"
    ]


def test_dict_keys_count_as_reads(tmp_path):
    """A plugin may read `model_dump()` output by key, and that is still a read."""
    core = tmp_path / "packages/core/src/ocrrag_core"
    core.mkdir(parents=True)
    (core / "types.py").write_text("class SampleOptions:\n    live: int = 1\n", encoding="utf-8")
    plugin = tmp_path / "packages/plugin-demo/src/ocrrag_plugin_demo"
    plugin.mkdir(parents=True)
    (plugin / "engine.py").write_text(
        "def run(opts):\n"
        "    payload = opts.model_dump()\n"
        '    return payload["live"], payload.get("other")\n',
        encoding="utf-8",
    )
    repo = arch.Repo(root=tmp_path, options_fields={"SampleOptions": ("live", "other")})
    assert arch._check_dead_options(repo) == []


def test_contract_docs_must_list_exactly_the_ports(tmp_path):
    docs = tmp_path / "docs/contracts"
    docs.mkdir(parents=True)
    (docs / "ports@1.md").write_text(
        "---\nport: core\n---\n## Ports\n\nport: ocr\nport: ghost\n", encoding="utf-8"
    )
    repo = arch.Repo(root=tmp_path, ports=frozenset({"ocr", "store"}))
    violations = arch._check_contract_docs(repo)
    assert {v.code for v in violations} == {"ARCH023"}
    messages = sorted(v.message for v in violations)
    assert messages == [
        "contract documents port 'ghost' not in PORTS",
        "port 'store' is in PORTS but not in the contract",
    ]


def test_conformance_for_an_unknown_port_is_reported(tmp_path):
    conformance = tmp_path / "packages/core/src/ocrrag_core/conformance"
    conformance.mkdir(parents=True)
    (conformance / "ocr.py").write_text("async def check_ocr(plugin): ...\n", encoding="utf-8")
    (conformance / "ghost.py").write_text("async def check_ghost(plugin): ...\n", encoding="utf-8")
    repo = arch.Repo(root=tmp_path, ports=frozenset({"ocr"}))
    assert [v.message for v in arch._check_conformance(repo)] == [
        "conformance/ghost.py has no port 'ghost' in PORTS"
    ]


def test_conformance_must_export_the_check_named_after_the_port(tmp_path):
    conformance = tmp_path / "packages/core/src/ocrrag_core/conformance"
    conformance.mkdir(parents=True)
    (conformance / "ocr.py").write_text("async def check_engine(engine): ...\n", encoding="utf-8")
    repo = arch.Repo(root=tmp_path, ports=frozenset({"ocr"}))
    assert [v.message for v in arch._check_conformance(repo)] == [
        "conformance/ocr.py exports no check_ocr() function"
    ]


def test_every_port_needs_a_conformance_suite(tmp_path):
    conformance = tmp_path / "packages/core/src/ocrrag_core/conformance"
    conformance.mkdir(parents=True)
    (conformance / "ocr.py").write_text("async def check_ocr(engine): ...\n", encoding="utf-8")
    repo = arch.Repo(root=tmp_path, ports=frozenset({"ocr", "store"}))
    violations = arch._check_conformance(repo)
    assert [v.code for v in violations] == ["ARCH011"]
    assert [v.message for v in violations] == ["no conformance suite for port 'store'"]


def test_package_layout_must_agree_with_the_directory(tmp_path):
    broken = package(tmp_path, "plugin-demo", modules=("wrong_module",))
    repo = arch.Repo(root=tmp_path, packages=(broken,))
    violations = arch._check_package_layout(repo)
    assert {v.code for v in violations} == {"ARCH025"}
    assert any("wheel packages" in v.message for v in violations)
    ok = arch.Repo(root=tmp_path, packages=(package(tmp_path, "plugin-demo"),))
    assert arch._check_package_layout(ok) == []


def test_plugin_must_call_the_conformance_suite(tmp_path):
    plugin = package(
        tmp_path,
        "plugin-demo",
        entry_points={"ocrrag.ocr": {"demo": "ocrrag_plugin_demo.engine:Engine"}},
    )
    tests = plugin.path / "tests"
    tests.mkdir(parents=True)
    (tests / "test_engine.py").write_text("def test_engine():\n    pass\n", encoding="utf-8")
    repo = arch.Repo(root=tmp_path, packages=(plugin,))
    violations = arch._check_plugin_conformance(repo)
    assert [v.code for v in violations] == ["ARCH026"]
    assert [v.message for v in violations] == [
        "plugin implements 'ocr' but never calls check_ocr()"
    ]

    (tests / "test_conformance.py").write_text(
        "def test_ocr(engine):\n    check_ocr(engine)\n", encoding="utf-8"
    )
    assert arch._check_plugin_conformance(repo) == []


def test_entry_point_targets_must_resolve_inside_the_plugin(tmp_path):
    plugin = package(
        tmp_path,
        "plugin-demo",
        entry_points={"ocrrag.ocr": {"demo": "ocrrag_plugin_demo.engine:Missing"}},
    )
    engine = plugin.path / "src/ocrrag_plugin_demo/engine.py"
    engine.parent.mkdir(parents=True)
    engine.write_text("class Engine:\n    pass\n", encoding="utf-8")
    repo = arch.Repo(root=tmp_path, packages=(plugin,))
    assert [v.code for v in arch._check_entry_point_targets(repo)] == ["ARCH027"]

    good = package(
        tmp_path,
        "plugin-demo",
        entry_points={"ocrrag.ocr": {"demo": "ocrrag_plugin_demo.engine:Engine"}},
    )
    assert arch._check_entry_point_targets(arch.Repo(root=tmp_path, packages=(good,))) == []


def test_package_kind_must_be_known(tmp_path):
    known = package(tmp_path, "plugin-demo")
    assert arch._check_package_kind(arch.Repo(root=tmp_path, packages=(known,))) == []
    unknown = package(tmp_path, "misc")
    violations = arch._check_package_kind(arch.Repo(root=tmp_path, packages=(unknown,)))
    assert [v.code for v in violations] == ["ARCH029"]
    assert "unknown package kind 'misc'" in violations[0].message


def test_workspace_imports_must_be_declared_dependencies(tmp_path):
    plugin = package(
        tmp_path,
        "plugin-demo",
        entry_points={"ocrrag.ocr": {"demo": "ocrrag_plugin_demo.engine:Engine"}},
    )
    lib = package(tmp_path, "lib-demo")
    engine = plugin.path / "src/ocrrag_plugin_demo/engine.py"
    engine.parent.mkdir(parents=True)
    engine.write_text("from ocrrag_lib_demo import helper\n", encoding="utf-8")
    repo = arch.Repo(root=tmp_path, packages=(plugin, lib))
    violations = arch._check_declared_dependencies(repo)
    assert [v.code for v in violations] == ["ARCH028"]
    assert "ocrrag-lib-demo" in violations[0].message

    declared = arch.Package(
        path=plugin.path,
        dir_name="plugin-demo",
        project_name="ocrrag-plugin-demo",
        modules=("ocrrag_plugin_demo",),
        entry_points=plugin.entry_points,
        dependencies=("ocrrag-lib-demo>=0.1",),
    )
    assert (
        arch._check_declared_dependencies(arch.Repo(root=tmp_path, packages=(declared, lib))) == []
    )


def test_third_party_imports_must_be_declared_dependencies(tmp_path, monkeypatch):
    """Transitive availability is not a dependency: a wheel install must stand alone."""
    monkeypatch.setattr(arch, "_MODULE_DISTRIBUTIONS", {"httpx": frozenset({"httpx"})})
    plugin = package(tmp_path, "plugin-demo")
    engine = plugin.path / "src/ocrrag_plugin_demo/engine.py"
    engine.parent.mkdir(parents=True)
    engine.write_text("import json\nimport httpx\n", encoding="utf-8")
    repo = arch.Repo(root=tmp_path, packages=(plugin,))

    violations = arch._check_declared_dependencies(repo)
    assert [v.code for v in violations] == ["ARCH028"]
    assert "httpx" in violations[0].message
    assert violations[0].line == 2, "the stdlib import must not be reported"

    declared = arch.Package(
        path=plugin.path,
        dir_name="plugin-demo",
        project_name="ocrrag-plugin-demo",
        modules=("ocrrag_plugin_demo",),
        entry_points=plugin.entry_points,
        dependencies=("httpx>=0.27,<1",),
    )
    assert arch._check_declared_dependencies(arch.Repo(root=tmp_path, packages=(declared,))) == []


def test_an_import_offered_as_an_extra_is_declared(tmp_path, monkeypatch):
    """A heavy optional dependency is still a dependency: `[paddle]` is a promise, not a wish."""
    monkeypatch.setattr(arch, "_MODULE_DISTRIBUTIONS", {"paddleocr": frozenset({"paddleocr"})})
    plugin = package(tmp_path, "plugin-demo")
    backend = plugin.path / "src/ocrrag_plugin_demo/backend.py"
    backend.parent.mkdir(parents=True)
    backend.write_text(
        "def load():\n    try:\n        import paddleocr\n    except ImportError:\n"
        "        raise RuntimeError('no paddle')\n",
        encoding="utf-8",
    )
    optional = arch.Package(
        path=plugin.path,
        dir_name="plugin-demo",
        project_name="ocrrag-plugin-demo",
        modules=("ocrrag_plugin_demo",),
        entry_points=plugin.entry_points,
        dependencies=(),
        extras={"paddle": ("paddleocr>=3.7,<4",)},
    )
    assert arch._check_declared_dependencies(arch.Repo(root=tmp_path, packages=(optional,))) == []

    # and the rule still bites when the import is in no extra at all
    required = arch.Package(
        path=plugin.path,
        dir_name="plugin-demo",
        project_name="ocrrag-plugin-demo",
        modules=("ocrrag_plugin_demo",),
        entry_points=plugin.entry_points,
        dependencies=(),
        extras={"paddle": ("paddlepaddle>=3.2,<3.3",)},
    )
    violations = arch._check_declared_dependencies(arch.Repo(root=tmp_path, packages=(required,)))
    assert [v.code for v in violations] == ["ARCH028"]
    assert "paddleocr" in violations[0].message


def test_plugin_without_ocrrag_entry_points_is_reported(tmp_path):
    plugin = package(tmp_path, "plugin-demo", entry_points={"console_scripts": {"demo": "x:y"}})
    repo = arch.Repo(root=tmp_path, packages=(plugin,), ports=frozenset({"ocr"}))
    violations = arch._check_entry_points(repo)
    assert [v.code for v in violations] == ["ARCH012"]
    assert [v.message for v in violations] == ["plugin declares no 'ocrrag.<port>' entry point"]


def test_entry_point_group_must_name_a_known_port(tmp_path):
    plugin = package(
        tmp_path,
        "plugin-demo",
        entry_points={"ocrrag.drawing": {"demo": "ocrrag_plugin_demo.engine:Engine"}},
    )
    repo = arch.Repo(root=tmp_path, packages=(plugin,), ports=frozenset({"ocr"}))
    violations = arch._check_entry_points(repo)
    assert [v.code for v in violations] == ["ARCH012"]
    assert [v.message for v in violations] == [
        "entry point group 'ocrrag.drawing' names unknown port 'drawing'"
    ]


# --- scope, formatting and the table stay honest ---------------------------


def test_scopes_come_only_from_active_tasks():
    doing = "---\nstatus: doing\nscope:\n  - packages/core/**\n  - docs/**\n---\n"
    assert arch._is_active(doing)
    assert arch._scopes_in(doing) == ["packages/core/**", "docs/**"]
    done = "---\nstatus: done\nscope:\n  - packages/core/**\n---\n"
    assert not arch._is_active(done)
    review = "---\nstatus: review\nscope:\n  - packages/core/**\n---\n"
    assert arch._is_active(review)


def test_closing_a_task_keeps_its_scope(tmp_path, monkeypatch):
    tasks = tmp_path / "docs/tasks"
    tasks.mkdir(parents=True)
    (tasks / "done.md").write_text(
        "---\nstatus: done\nscope:\n  - packages/core/**\n---\n", encoding="utf-8"
    )
    monkeypatch.setattr(arch, "ROOT", tmp_path)
    assert arch._closing_task_scopes(["docs/tasks/done.md"]) == ["packages/core/**"]
    assert arch._closing_task_scopes(["packages/core/src/x.py"]) == []


def test_body_bullets_are_not_scopes():
    text = (
        "---\nstatus: doing\nscope:\n  - packages/core/**\n---\n\n"
        "## Не входит\n- Разделение `contract`/`runtime` как модулей\n"
    )
    assert arch._scopes_in(text) == ["packages/core/**"]


def test_scope_globs_match_paths():
    assert arch._glob_matches("packages/core/src/x.py", ["packages/core/**"])
    assert arch._glob_matches("docs/tasks/x.md", ["docs/"])
    assert arch._glob_matches("Makefile", ["Makefile"])
    assert not arch._glob_matches("packages/eval/x.py", ["packages/core/**"])
    # A file name is not a prefix: `Makefile.bak` is not covered by `Makefile`.
    assert not arch._glob_matches("Makefile.bak", ["Makefile"])


def test_violation_formats_are_stable():
    violation = arch.Violation(ROOT / "packages/core/src/x.py", 7, "ARCH001", "boom")
    assert violation.as_text() == "packages/core/src/x.py:7: ARCH001 boom"
    assert violation.as_github() == "::error file=packages/core/src/x.py,line=7,title=ARCH001::boom"
    assert violation.as_json() == {
        "path": "packages/core/src/x.py",
        "line": 7,
        "code": "ARCH001",
        "message": "boom",
    }


# --- the table, the CLI and the docs stay in sync --------------------------


def test_core_returns_codes_not_words():
    assert codes('RAISED = "ничего не распознано"\n') == ["ARCH033"]
    assert codes('"""Docstrings may stay in Russian: they are for developers."""\n') == []
    # A one-character range bound is not prose; a message is.
    assert codes('SPAN = ("\\u0400", "\\u04ff")\n') == []


def test_plugin_deps_and_injects_must_agree(tmp_path):
    repo = arch.Repo(
        root=tmp_path,
        plugin_deps_fields=frozenset({"search", "store", "dead"}),
        stage_injects={"answerer": ("search",), "retriever": ("store", "ghost")},
    )
    violations = arch._check_plugin_deps(repo)
    assert {v.code for v in violations} == {"ARCH032"}
    assert sorted(v.message for v in violations) == [
        "PluginDeps.dead is never injected - wire it in stage_kinds or delete it",
        "stage injects 'ghost' but PluginDeps has no such field",
    ]
    consistent = arch.Repo(
        root=tmp_path,
        plugin_deps_fields=frozenset({"search", "store"}),
        stage_injects={"answerer": ("search",), "retriever": ("store",)},
    )
    assert arch._check_plugin_deps(consistent) == []


def test_services_must_not_read_the_spec(tmp_path):
    src = tmp_path / "services/src/ocrrag_services"
    src.mkdir(parents=True)
    (src / "service.py").write_text(
        "def root(pipeline):\n    return pipeline.spec.stage('connector')\n", encoding="utf-8"
    )
    repo = arch.Repo(root=tmp_path)
    assert [v.code for v in arch._check_service_spec_access(repo)] == ["ARCH034"]


def test_services_import_the_public_core_surface(tmp_path):
    src = tmp_path / "services/src/ocrrag_services"
    src.mkdir(parents=True)
    (src / "service.py").write_text(
        "from ocrrag_core.review import doubts_of\nfrom ocrrag_core import Page\n",
        encoding="utf-8",
    )
    repo = arch.Repo(root=tmp_path)
    violations = arch._check_service_core_imports(repo)
    assert {v.code for v in violations} == {"ARCH035"}
    assert [v.message for v in violations] == [
        "services import 'ocrrag_core.review' - use the ocrrag_core root"
    ]


def test_use_cases_import_the_facade_only_for_types():
    runtime = "from ..service import MAX_SEARCH_K\n"
    assert codes(runtime, "services/src/ocrrag_services/use_cases/sample.py") == ["ARCH036"]
    typed = (
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from ..service import PipelineService\n"
    )
    assert codes(typed, "services/src/ocrrag_services/use_cases/sample.py") == []



def test_apps_import_the_services_facade_not_its_insides():
    assert codes("from ocrrag_services.jobs.store import FileLedger", APP) == ["ARCH037"]
    assert codes("import ocrrag_services.keys.pg_schema", APP) == ["ARCH037"]
    assert codes("from ocrrag_services.jobs import JobRegistry", APP) == []
    assert codes("from ocrrag_services import open_keys_store", APP) == []
    assert codes("from ocrrag_services.jobs.store import FileLedger", SERVICE) == []


def test_the_newest_core_contract_wins_over_a_single_port_page(tmp_path):
    docs = tmp_path / "docs/contracts"
    docs.mkdir(parents=True)
    (docs / "ports@2.md").write_text(
        "---\nport: core\n---\n## Ports\n\nport: ocr\n", encoding="utf-8"
    )
    (docs / "ports@7.md").write_text(
        "---\nport: store\n---\n## Ports\n\nport: store\n", encoding="utf-8"
    )
    repo = arch.Repo(root=tmp_path, ports=frozenset({"ocr"}))
    assert arch._check_contract_docs(repo) == []


def test_every_rule_is_exercised_by_a_test():
    text = Path(__file__).read_text(encoding="utf-8")
    missing = [code for code in arch._all_codes() if f'"{code}"' not in text]
    assert missing == [], f"no test mentions {missing}"


def test_rule_codes_are_unique():
    rule_codes = [rule.code for rule in (*arch.RULES, *arch.REPO_RULES, arch.SCOPE_RULE)]
    assert len(rule_codes) == len(set(rule_codes))


def test_every_rule_code_is_documented():
    table = (ROOT / "docs/ARCHITECTURE.md").read_text(encoding="utf-8")
    documented = {
        line.split("|")[1].strip()
        for line in table.splitlines()
        if line.startswith("| ARCH") and line.split("|")[1].strip()
    }
    assert documented == set(arch._all_codes()), sorted(set(arch._all_codes()) - documented)


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts/arch_check.py"), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_list_prints_each_code_once():
    listed = [line.split()[0] for line in _run("--list").stdout.splitlines()]
    assert listed == sorted(set(listed))
    assert set(listed) == set(arch._all_codes())


def test_select_and_ignore_filter_rules():
    assert _run("--select", "ARCH001").returncode == 0
    assert _run("--select", "ARCH999").returncode != 0
    assert _run("--ignore", "ARCH001,ARCH002").returncode == 0


def test_selecting_the_scope_rule_runs_it():
    result = _run("--select", "ARCH013", "--base", "HEAD")
    assert result.returncode == 0
    assert result.stdout == ""


def test_missing_base_ref_fails_loudly():
    assert arch._resolve_ref("HEAD") == "HEAD"
    assert arch._resolve_ref("main") in {"main", "origin/main"}
    with pytest.raises(SystemExit):
        arch._resolve_ref("no-such-ref")


def test_base_implies_scope():
    # `--base` alone must not be a silent no-op.
    assert _run("--base", "HEAD").returncode == 0
    assert _run("--base", "HEAD", "--format", "json").stdout.strip() == "[]"


def test_json_format_is_machine_readable():
    result = _run("--format", "json")
    assert result.returncode == 0
    assert json.loads(result.stdout) == []


def test_github_format_annotates_files():
    result = _run("--format", "github", "--select", "ARCH013", "--base", "HEAD")
    assert result.returncode == 0
    assert result.stdout == ""
