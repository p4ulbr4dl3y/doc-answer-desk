"""Agentic answerer: a tool-calling loop over the core retrieval facade."""

from .answerer import AgentAnswerer
from .settings import AgentSettings

__all__ = ["AgentAnswerer", "AgentSettings"]
