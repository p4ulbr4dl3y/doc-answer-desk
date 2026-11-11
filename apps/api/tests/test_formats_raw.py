"""Raw endpoint exposes raster bytes but never active or office documents."""

from pathlib import Path

import pytest
from test_api import _client, _ScanOcr, _wait_for_job

FORMATS = Path(__file__).resolve().parents[3] / "data/golden/formats"


@pytest.mark.parametrize(
    ("filename", "media_type", "status"),
    [
        ("animated_doc.gif", "image/gif", 200),
        ("operator_guide.html", "text/html", 415),
        (
            "procurement_policy.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            415,
        ),
        (
            "architecture_deck.pptx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            415,
        ),
    ],
)
def test_raw_format_allowlist(tmp_path: Path, filename: str, media_type: str, status: int) -> None:
    data = (FORMATS / filename).read_bytes()
    with _client(tmp_path, ocr=_ScanOcr()) as client:
        accepted = client.post("/documents", files={"file": (filename, data, media_type)})
        assert accepted.status_code == 202, accepted.text
        job = _wait_for_job(client, accepted.json()["job_id"])
        assert job["state"] == "done", job["error"]
        response = client.get(f"/documents/{job['documents'][0]['document_id']}/raw")
    assert response.status_code == status
    if status == 200:
        assert response.content == data
        assert response.headers["content-type"] == media_type
        assert response.headers["x-content-type-options"] == "nosniff"
    else:
        assert response.json()["error"]["code"] == "UnsupportedMediaType"
