"""One file of a job over HTTP: take it back, name it, read it again (ADR-0092)."""

from __future__ import annotations

from pathlib import Path

from test_api import DOCS, _BrokenOcr, _client, _SlowOcr, _wait_for_job, _wait_for_state

THREE = {name: DOCS["act.txt"] for name in ("a.txt", "b.txt", "c.txt")}
FILES = sorted(THREE)


def test_a_job_lists_its_files_with_their_state_and_name(tmp_path: Path) -> None:
    with _client(tmp_path, docs=THREE) as client:
        accepted = client.post(
            "/ingest", json={"sources": FILES[:2], "titles": {FILES[1]: "Договор"}}
        ).json()
        final = _wait_for_job(client, accepted["job_id"])

    assert [(unit["index"], unit["label"], unit["title"]) for unit in final["units"]] == [
        (0, FILES[0], ""),
        (1, FILES[1], "Договор"),
    ]
    assert {unit["state"] for unit in final["units"]} == {"done"}
    assert all(unit["document_id"] for unit in final["units"])


def test_taking_a_waiting_file_back_leaves_the_rest_of_the_job(tmp_path: Path) -> None:
    with _client(tmp_path, docs=THREE, ocr=_SlowOcr()) as client:
        job_id = client.post("/ingest", json={"sources": FILES[:3]}).json()["job_id"]
        _wait_for_state(client, job_id, "running", current=FILES[0])
        taken = client.delete(f"/jobs/{job_id}/units/2")
        again = client.delete(f"/jobs/{job_id}/units/2")
        missing = client.delete(f"/jobs/{job_id}/units/7")
        unknown = client.delete("/jobs/nope/units/0")
        client.post(f"/jobs/{job_id}/cancel")
        final = _wait_for_job(client, job_id)

    assert taken.status_code == 202
    body = taken.json()
    assert [unit["state"] for unit in body["units"]] == ["running", "pending", "skipped"]
    assert body["total"] == 2, "a file taken back leaves the count"
    assert again.status_code == 202
    assert missing.status_code == 404
    assert unknown.status_code == 404
    assert [unit["state"] for unit in final["units"]] == ["pending", "pending", "skipped"]


def test_the_file_being_read_can_be_taken_back(tmp_path: Path) -> None:
    with _client(tmp_path, docs=THREE, ocr=_SlowOcr()) as client:
        job_id = client.post("/ingest", json={"sources": FILES[:1]}).json()["job_id"]
        _wait_for_state(client, job_id, "running", current=FILES[0])
        taken = client.delete(f"/jobs/{job_id}/units/0")
        final = _wait_for_job(client, job_id)
        late = client.delete(f"/jobs/{job_id}/units/0")
        refused = client.patch(f"/jobs/{job_id}/units/0", json={"title": "Поздно"})

    assert taken.status_code == 202
    assert final["state"] == "cancelled", "nothing was left to read"
    assert final["units"][0]["state"] == "skipped"
    assert late.status_code == 202, "asking again is not an error"
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "JobConflict"


def test_a_waiting_file_is_renamed_and_a_cancelled_job_is_retried_with_the_name(
    tmp_path: Path,
) -> None:
    slow = _SlowOcr()
    with _client(tmp_path, docs=THREE, ocr=slow) as client:
        job_id = client.post("/ingest", json={"sources": FILES[:2]}).json()["job_id"]
        _wait_for_state(client, job_id, "running", current=FILES[0])
        renamed = client.patch(f"/jobs/{job_id}/units/1", json={"title": " Акт сверки "})
        running = client.patch(f"/jobs/{job_id}/units/0", json={"title": "Поздно"})
        too_long = client.patch(f"/jobs/{job_id}/units/1", json={"title": "x" * 5000})
        client.post(f"/jobs/{job_id}/cancel")
        cancelled = _wait_for_job(client, job_id)
        retried = client.post(f"/jobs/{job_id}/retry")
        child = retried.json()
        client.post(f"/jobs/{child['job_id']}/cancel")

    assert renamed.status_code == 200
    assert renamed.json()["units"][1]["title"] == "Акт сверки"
    assert running.status_code == 409
    assert too_long.status_code in {400, 422}
    assert cancelled["state"] == "cancelled"
    assert retried.status_code == 202
    assert child["retry_of"] == job_id
    assert [(unit["label"], unit["title"]) for unit in child["units"]] == [
        (FILES[0], ""),
        (FILES[1], "Акт сверки"),
    ]


def test_one_failed_file_is_retried_as_a_job_of_one(tmp_path: Path) -> None:
    docs = {"bad.txt": b"corrupt", "act.txt": DOCS["act.txt"]}
    with _client(tmp_path, docs=docs, ocr=_BrokenOcr()) as client:
        parent = client.post("/ingest", json={"sources": ["bad.txt", "act.txt"]}).json()
        failed = _wait_for_job(client, parent["job_id"])
        read = client.post(f"/jobs/{parent['job_id']}/units/1/retry")
        accepted = client.post(f"/jobs/{parent['job_id']}/units/0/retry")
        child = _wait_for_job(client, accepted.json()["job_id"])

    assert [unit["state"] for unit in failed["units"]] == ["failed", "done"]
    assert "scan is corrupt" in failed["units"][0]["error"]
    assert read.status_code == 409, "a read file has nothing to retry"
    assert accepted.status_code == 202
    assert [unit["label"] for unit in child["units"]] == ["bad.txt"]
