"""The deployment names bits, not moving pointers (F-16, ADR-0074 §7).

The marker is the ratchet. Today the images are referenced by tag, so the test is expected
to fail and the suite stays green while saying so out loud. The moment somebody runs
`scripts/pin_image_digests.py` the expectation is wrong, `strict` turns that into a
failure, and the marker comes off: the debt cannot be paid silently and it cannot be
forgotten either.
"""

from __future__ import annotations

import pytest
from scripts.pin_image_digests import DIGEST, LOCALLY_BUILT, ROOT, TARGETS, references


@pytest.mark.xfail(
    reason=(
        "images are still referenced by tag: run `python scripts/pin_image_digests.py` on a "
        "host that can reach the registries, then delete this marker"
    ),
    strict=True,
)
def test_every_image_reference_is_pinned_to_a_digest() -> None:
    found = references([ROOT / target for target in TARGETS])
    external = [item for item in found if item[2] not in LOCALLY_BUILT]

    assert external, "the deployment files name no images at all: the check moved, not the world"
    unpinned = [
        f"{path.relative_to(ROOT)}:{number}: {ref}"
        for path, number, ref in external
        if not DIGEST.search(ref)
    ]
    assert not unpinned, "unpinned images:\n" + "\n".join(unpinned)


def test_the_deployment_files_the_check_reads_exist() -> None:
    """A ratchet on files that moved is a ratchet on nothing."""
    missing = [target for target in TARGETS if not (ROOT / target).exists()]
    assert not missing, f"deployment files disappeared: {missing}"
