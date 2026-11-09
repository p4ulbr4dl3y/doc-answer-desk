#!/usr/bin/env python3
"""Pin every container image in the deployment to a digest (F-16, ADR-0074 §7).

A tag is a moving pointer: `ghcr.io/ggml-org/llama-server:latest` is a different program
tomorrow, and a rebuild of the stack then reproduces nothing. A digest does not move, so
`image@sha256:...` is the only reference that says which bits a deployment ran.

    python scripts/pin_image_digests.py              # rewrite compose files and Dockerfiles
    python scripts/pin_image_digests.py --check      # exit non-zero if anything is unpinned
    python scripts/pin_image_digests.py --list       # print what is referenced where

The script talks to the registries over their public token flow and needs no docker
daemon; it keeps the readable tag next to the digest, because `pgvector/pgvector:pg17@
sha256:...` says both what was meant and what will run. Stdlib only, so it runs anywhere
CI runs.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Where deployment images are named. `apps/web/Dockerfile` builds the edge, the root one
# builds the API; compose files carry the runtime images.
TARGETS: tuple[str, ...] = (
    "docker-compose.yml",
    "compose.multi.yaml",
    "Dockerfile",
    "apps/web/Dockerfile",
)

# `image: x` / `FROM x` / `FROM x AS y`. The reference ends at whitespace, a comment or the
# end of the line; a digest is already part of the reference when it is there.
IMAGE_LINE = re.compile(
    r"^(?P<head>\s*(?:-\s+)?(?:image:|FROM)\s+)(?P<ref>\S+)(?P<tail>.*)$",
    re.IGNORECASE,
)
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")

# Images this repository builds itself (`build:` next to `image:` in the compose files).
# There is no registry to ask, so a digest is only knowable after a build and only stable
# once the image is published and referenced without `build:`. Until then the honest answer
# is "built here, from this commit", which is what the Dockerfile and the lock files give.
LOCALLY_BUILT: frozenset[str] = frozenset({"ocrrag-api:latest", "ocrrag-web:latest"})

MANIFEST_TYPES: tuple[str, ...] = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)
DEFAULT_TAG = "latest"
DOCKER_HUB = "registry-1.docker.io"
TIMEOUT_S = 30


class RegistryError(RuntimeError):
    """A registry did not answer with something usable; the reference stays unpinned."""


def references(paths: Iterable[Path]) -> list[tuple[Path, int, str]]:
    """Every image reference in the deployment files, with the place it was found."""
    found: list[tuple[Path, int, str]] = []
    for path in paths:
        if not path.exists():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            match = IMAGE_LINE.match(line)
            if match is None:
                continue
            ref = match.group("ref")
            # `FROM scratch` and build-stage aliases (`FROM builder`) are not images.
            if ref.lower() == "scratch" or ("/" not in ref and ":" not in ref):
                continue
            found.append((path, number, ref))
    return found


def is_pinned(reference: str) -> bool:
    """Whether this reference names bits rather than a moving pointer."""
    return bool(DIGEST.search(reference)) or reference in LOCALLY_BUILT


def pin(reference: str) -> str:
    """`name[:tag]` -> `name:tag@sha256:...`; a pinned reference comes back unchanged."""
    if DIGEST.search(reference):
        return reference
    registry, repository, tag = _split(reference)
    token = _token(registry, repository)
    digest = _manifest_digest(registry, repository, tag, token)
    return f"{repository if registry == DOCKER_HUB else f'{registry}/{repository}'}:{tag}@{digest}"


def _split(reference: str) -> tuple[str, str, str]:
    """Registry, repository and tag. Docker Hub is the registry nobody writes down."""
    name, _, tag = reference.rpartition(":")
    if not name or "/" in tag:  # no tag, or the colon belonged to a port
        name, tag = reference, DEFAULT_TAG
    first, slash, rest = name.partition("/")
    if not slash or ("." not in first and ":" not in first and first != "localhost"):
        return DOCKER_HUB, name, tag
    registry = first
    repository = rest
    if registry == DOCKER_HUB or "." not in registry:
        # Docker Hub namespaces look like `user/image`; everything else is a host.
        return DOCKER_HUB, name, tag
    return registry, repository, tag


def _token(registry: str, repository: str) -> str | None:
    """Bearer token from the registry's own challenge; anonymous for public images."""
    if registry == DOCKER_HUB:
        url = "https://auth.docker.io/token?" + urllib.parse.urlencode(
            {"service": "registry.docker.io", "scope": f"repository:{repository}:pull"}
        )
        try:
            with urllib.request.urlopen(url, timeout=TIMEOUT_S) as response:
                return str(json.load(response)["token"])
        except (urllib.error.URLError, KeyError, ValueError) as exc:
            raise RegistryError(f"docker hub token for {repository}: {exc}") from exc

    probe = f"https://{registry}/v2/"
    request = urllib.request.Request(probe)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S):
            return None  # no auth required
    except urllib.error.HTTPError as error:
        if error.code != 401:
            raise RegistryError(f"{registry} answered {error.code} on /v2/") from error
        challenge = error.headers.get("www-authenticate", "")
    except urllib.error.URLError as exc:
        raise RegistryError(f"{registry} is unreachable: {exc}") from exc

    realm, service, scope = _challenge(challenge, repository)
    if realm is None:
        raise RegistryError(f"{registry} asked for auth it did not describe: {challenge!r}")
    query = urllib.parse.urlencode(
        {key: value for key, value in (("service", service), ("scope", scope)) if value}
    )
    url = f"{realm}?{query}" if query else realm
    request = urllib.request.Request(url)
    username = os.environ.get("OCRAG_REGISTRY_USER", "")
    password = os.environ.get("OCRAG_REGISTRY_TOKEN", "")
    if username and password:
        credentials = base64.b64encode(f"{username}:{password}".encode()).decode()
        request.add_header("Authorization", f"Basic {credentials}")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            payload = json.load(response)
    except (urllib.error.URLError, ValueError) as exc:
        raise RegistryError(f"token from {realm}: {exc}") from exc
    return str(payload.get("token") or payload.get("access_token") or "")


def _challenge(header: str, repository: str) -> tuple[str | None, str | None, str | None]:
    realm = service = None
    for part in header.split(","):
        key, _, value = part.strip().partition("=")
        value = value.strip('"')
        if key.lower() == "bearer realm":
            realm = value
        elif key.lower() == "service":
            service = value
    scope = f"repository:{repository}:pull"
    return realm, service, scope


def _manifest_digest(registry: str, repository: str, tag: str, token: str | None) -> str:
    url = f"https://{registry}/v2/{repository}/manifests/{tag}"
    request = urllib.request.Request(url, headers={"Accept": ", ".join(MANIFEST_TYPES)})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            digest = response.headers.get("docker-content-digest", "")
    except urllib.error.HTTPError as error:
        raise RegistryError(f"{repository}:{tag} -> HTTP {error.code}") from error
    except urllib.error.URLError as exc:
        raise RegistryError(f"{repository}:{tag} unreachable: {exc}") from exc
    if not DIGEST.search(digest):
        raise RegistryError(f"{repository}:{tag} came back without a digest")
    return digest


def rewrite(paths: Iterable[Path], *, dry_run: bool) -> int:
    """Pin what is unpinned; return the number of references that changed."""
    changed = 0
    for path in paths:
        if not path.exists():
            continue
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        edited = False
        for index, line in enumerate(lines):
            match = IMAGE_LINE.match(line.rstrip("\n"))
            if match is None or is_pinned(match.group("ref")):
                continue
            try:
                pinned = pin(match.group("ref"))
            except RegistryError as exc:
                print(f"skip {match.group('ref')}: {exc}", file=sys.stderr)
                continue
            if pinned == match.group("ref"):
                continue
            newline = "\n" if line.endswith("\n") else ""
            lines[index] = f"{match.group('head')}{pinned}{match.group('tail')}".rstrip() + newline
            print(f"{path}:{index + 1} {match.group('ref')} -> {pinned}")
            changed += 1
            edited = True
        if edited and not dry_run:
            path.write_text("".join(lines), encoding="utf-8")
    return changed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("--check", action="store_true", help="exit 1 when anything is unpinned")
    parser.add_argument("--list", action="store_true", help="print the references and stop")
    parser.add_argument("--dry-run", action="store_true", help="resolve and print, do not write")
    args = parser.parse_args(argv)

    paths = [ROOT / target for target in TARGETS]
    found = references(paths)
    if args.list:
        for path, number, ref in found:
            if DIGEST.search(ref):
                state = "pinned"
            elif ref in LOCALLY_BUILT:
                state = "built here"
            else:
                state = "UNPINNED"
            print(f"{path.relative_to(ROOT)}:{number}\t{state}\t{ref}")
        return 0

    unpinned = [item for item in found if not is_pinned(item[2])]
    if args.check:
        for path, number, ref in unpinned:
            print(f"{path.relative_to(ROOT)}:{number}: image is not pinned to a digest: {ref}")
        if unpinned:
            print("run: python scripts/pin_image_digests.py", file=sys.stderr)
            return 1
        print(f"all {len(found)} image references are pinned")
        return 0

    changed = rewrite(paths, dry_run=args.dry_run)
    print(f"pinned {changed} of {len(unpinned)} unpinned references")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
