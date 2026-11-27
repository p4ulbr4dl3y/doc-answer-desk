"""`ocrrag doctor`: where this run looks, what it built, and what it can do.

The first thing a terminal tool is asked is "which pipeline, which index, which journal" -
so the answer is one command and it names every resolved path instead of implying them
from the working directory. `modes` is the honest capability list: a spec without an
answerer can retrieve and cannot answer, and the tool says so before you try.
"""

from __future__ import annotations

import argparse

from ..config import Context, pipeline
from ..errors import EXIT_OK
from ..options import add_common


def add_parser(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = subparsers.add_parser(
        "doctor",
        help="resolved paths, pipeline identity, available modes",
    )
    add_common(parser, suppress=True)
    parser.set_defaults(run=run, command="doctor")


async def run(ctx: Context, args: argparse.Namespace) -> int:
    settings = ctx.settings
    spec = settings.require_spec()
    async with pipeline(ctx) as service:
        info = service.describe()
        stages = {stage.port: stage.plugin for stage in info.stages}
        modes = _modes(stages, escalation=info.escalation)
        roots = [{"name": name, "path": str(path)} for name, path in settings.data_roots]
        if ctx.console.json:
            ctx.console.emit(
                {
                    "command": "doctor",
                    "spec": str(spec),
                    "spec_source": settings.spec_source,
                    "sessions_source": settings.sessions_source,
                    "roots": roots,
                    "modes": modes,
                    **info.model_dump(mode="json"),
                }
            )
            return EXIT_OK
        ctx.console.line(f"spec: {spec} ({settings.spec_source})")
        ctx.console.line(f"corpus: {info.corpus} {info.corpus_version}")
        ctx.console.line(f"namespace: {info.namespace}")
        ctx.console.line(f"index: {info.index_hash}")
        ctx.console.line(f"pipeline: {info.pipeline_hash}")
        for port, plugin in stages.items():
            ctx.console.line(f"stage {port}: {plugin}")
        ctx.console.line(f"modes: {', '.join(modes)}")
        for name, path in settings.data_roots:
            source = settings.sessions_source if name == "sessions" else "default"
            ctx.console.line(f"root {name}: {path} ({source})")
        if info.escalation:
            ctx.console.line(f"escalation: {info.escalation}")
    return EXIT_OK


def _modes(stages: dict[str, str], *, escalation: str) -> list[str]:
    """What this pipeline can do, said in the verbs the CLI uses."""
    modes = []
    if "store" in stages and "embedder" in stages:
        modes.append("search")
    if "answerer" in stages:
        modes.append("ask")
    if "connector" in stages:
        modes.append("index-corpus")
    modes.append("index-paths")
    if escalation:
        modes.append("escalate")
    return modes


__all__ = ["add_parser", "run"]
