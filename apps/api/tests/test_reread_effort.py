"""«Перечитать точно» over HTTP: offered by `/info`, carried by the job, refused when absent."""

from __future__ import annotations

import json
from pathlib import Path

from test_api import _client, _RereadingScan, _upload_scan, _wait_for_job


class _TwoReadings(_RereadingScan):
    """A scan reader with a thorough reading, which says which one it gave."""

    capabilities = _RereadingScan.capabilities.model_copy(update={"thorough": True})

    def __init__(self) -> None:
        super().__init__()
        self.efforts: list[str] = []

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        self.efforts.append(raw.effort)
        document = await super().to_document(raw)
        attrs = {"hybrid.route": "fast", "hybrid.status": "accepted"}
        if raw.effort == "thorough":
            attrs = {**attrs, "hybrid.route": "vlm", "hybrid.reasons": "requested"}
        return document.model_copy(update={"attrs": attrs})


def test_info_offers_the_thorough_reading_only_when_the_engine_has_one(tmp_path: Path) -> None:
    for name in ("plain", "two"):
        (tmp_path / name).mkdir()
    with _client(tmp_path / "plain", ocr=_RereadingScan()) as client:
        plain = client.get("/info").json()
    with _client(tmp_path / "two", ocr=_TwoReadings()) as client:
        two = client.get("/info").json()

    assert plain["ocr_thorough"] is False
    assert two["ocr_thorough"] is True


def test_the_pages_say_how_each_one_was_read_and_a_thorough_reread_changes_it(
    tmp_path: Path,
) -> None:
    ocr = _TwoReadings()
    with _client(tmp_path, ocr=ocr) as client:
        document_id = _upload_scan(client)
        before = client.get(f"/documents/{document_id}/pages").json()

        response = client.post(
            f"/documents/{document_id}/pages/0/reread", params={"effort": "thorough"}
        )

        assert response.status_code == 200, response.text
        after = client.get(f"/documents/{document_id}/pages").json()

    assert before["readings"] == [{"index": 0, "route": "fast", "reasons": []}]
    assert ocr.efforts[-1] == "thorough"
    assert after["readings"] == [{"index": 0, "route": "vlm", "reasons": ["requested"]}]


def test_the_engine_s_diagnostics_stay_off_the_wire_except_the_reading(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_TwoReadings()) as client:
        document_id = _upload_scan(client)
        listed = client.get("/documents").text
        pages = client.get(f"/documents/{document_id}/pages").text

    assert "hybrid." not in listed
    assert "hybrid." not in pages


def test_a_thorough_document_reread_is_a_job_that_remembers_what_was_asked(tmp_path: Path) -> None:
    ocr = _TwoReadings()
    jobs_root = tmp_path / "jobs"
    with _client(tmp_path, ocr=ocr, jobs_root=jobs_root) as client:
        document_id = _upload_scan(client)

        accepted = client.post(f"/documents/{document_id}/reread", params={"effort": "thorough"})

        assert accepted.status_code == 202, accepted.text
        status = _wait_for_job(client, accepted.json()["job_id"])
        after = client.get(f"/documents/{document_id}/pages").json()

    journal = json.loads((jobs_root / f"{accepted.json()['job_id']}.json").read_text("utf-8"))
    assert status["state"] == "done", status["error"]
    assert ocr.efforts[-1] == "thorough"
    # A restart replays the journal: the request has to be in it, or the job would come
    # back as an ordinary re-read under the same name.
    assert journal["reread_thorough"] is True
    assert after["readings"][0]["route"] == "vlm"
    # The card can say which re-read it was, and how the document came out of it.
    assert status["reread_thorough"] is True
    assert status["documents"][0]["read"] == {"digital": 0, "fast": 0, "vlm": 1}


def test_an_ordinary_reread_is_not_thorough(tmp_path: Path) -> None:
    ocr = _TwoReadings()
    jobs_root = tmp_path / "jobs"
    with _client(tmp_path, ocr=ocr, jobs_root=jobs_root) as client:
        document_id = _upload_scan(client)
        accepted = client.post(f"/documents/{document_id}/reread")
        status = _wait_for_job(client, accepted.json()["job_id"])

    journal = json.loads((jobs_root / f"{accepted.json()['job_id']}.json").read_text("utf-8"))
    assert journal["reread_thorough"] is False
    assert status["reread_thorough"] is False
    assert status["documents"][0]["read"] == {"digital": 0, "fast": 1, "vlm": 0}
    assert set(ocr.efforts) == {"auto"}


def test_a_pipeline_without_a_thorough_reading_refuses_both_requests(tmp_path: Path) -> None:
    with _client(tmp_path, ocr=_RereadingScan()) as client:
        document_id = _upload_scan(client)
        before = client.get(f"/documents/{document_id}/pages").json()

        page = client.post(
            f"/documents/{document_id}/pages/0/reread", params={"effort": "thorough"}
        )
        document = client.post(f"/documents/{document_id}/reread", params={"effort": "thorough"})
        unknown = client.post(f"/documents/{document_id}/reread", params={"effort": "fastest"})
        jobs = client.get("/jobs").json()["jobs"]
        after = client.get(f"/documents/{document_id}/pages").json()

    assert page.status_code == 400, page.text
    assert document.status_code == 400, document.text
    assert unknown.status_code == 400, unknown.text
    assert not [job for job in jobs if job["kind"] == "reread"], "nothing was queued"
    assert after == before
