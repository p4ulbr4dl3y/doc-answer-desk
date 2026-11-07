"""The optional local llama-server profile is keyed and isolated from other containers."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
PIPELINE = yaml.safe_load(
    (ROOT / "configs/pipeline/production.yaml.example").read_text(encoding="utf-8")
)


MODEL_SERVICES = ("embed", "rerank", "answerer", "ocr")
MODEL_PORTS = {"embed": "embedder", "rerank": "reranker", "answerer": "answerer", "ocr": "ocr"}


def test_every_local_model_server_requires_the_configured_key() -> None:
    services = COMPOSE["services"]
    for name in MODEL_SERVICES:
        service = services[name]
        command = service["command"]
        assert "--api-key" in command
        key_index = command.index("--api-key")
        assert command[key_index + 1] == "${OCRAG_MODELS_API_KEY:-}"
        assert "ports" not in service
        assert service["networks"] == ["model-backend"]

    assert services["api"]["networks"] == ["default", "model-backend"]
    assert COMPOSE["networks"]["model-backend"]["internal"] is True
    edge_network = COMPOSE["networks"]["edge-backend"]
    assert edge_network["internal"] is True
    assert edge_network["ipam"]["config"][0]["subnet"] == "172.31.240.0/24"
    assert services["edge"]["networks"] == ["default", "edge-backend"]
    assert services["web"]["networks"]["edge-backend"]["aliases"] == ["web-edge"]


def test_pipeline_model_keys_match_the_env_template() -> None:
    env = (ROOT / ".env.example").read_text(encoding="utf-8")
    match = re.search(r"^OCRAG_MODELS_API_KEY=(.+)$", env, re.M)
    assert match, "the model-server key must be configured in the env template"
    expected = match.group(1)
    stages = {stage["port"]: stage["config"] for stage in PIPELINE["stages"]}
    for port in MODEL_PORTS.values():
        assert stages[port]["api_key"] == expected


def test_https_edge_is_opt_in_and_owns_hsts() -> None:
    edge = COMPOSE["services"]["edge"]
    assert edge["profiles"] == ["tls"]
    assert "caddy" in edge["image"]
    caddyfile = (ROOT / "deploy/Caddyfile").read_text(encoding="utf-8")
    assert "Strict-Transport-Security" in caddyfile
    assert "reverse_proxy web-edge:80" in caddyfile
