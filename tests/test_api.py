from concurrent.futures import ThreadPoolExecutor

import pytest


def xml(status, name="unstable", suite="unit", classname="TestAPI"):
    child = {
        "passed": "",
        "failed": '<failure message="synthetic failure">secret payload not retained</failure>',
        "skipped": "<skipped/>",
        "error": "<error/>",
    }[status]
    return f'<testsuite name="{suite}"><testcase classname="{classname}" name="{name}" time="0.075">{child}</testcase></testsuite>'


def post(client, project, key, timestamp, payload, content_type="application/xml"):
    return client.post(f"/v1/projects/{project}/runs", params={"run_key": key, "started_at": timestamp},
                       content=payload.encode() if isinstance(payload, str) else payload, headers={"Content-Type": content_type})


def at(day):
    return f"2026-12-{day:02d}T12:00:00Z"


def rank(client, project, **params):
    response = client.get(f"/v1/projects/{project}/flaky", params=params)
    assert response.status_code == 200
    return response.json()["items"]


def history(client, project, name="unstable", **params):
    return client.get(f"/v1/projects/{project}/history",
                      params={"suite": "unit", "classname": "TestAPI", "name": name, **params}).json()["items"]


def test_ingest_and_replay(client, project):
    result = post(client, project, "build-1", at(1), xml("passed"))
    assert result.status_code == 201
    assert result.json()["test_count"] == 1 and result.json()["created"] is True
    assert result.json()["started_at"] == "2026-12-01T12:00:00.000000Z"
    again = post(client, project, "build-1", "2026-12-01T17:30:00+05:30", xml("passed"))
    assert again.status_code == 200 and again.json()["created"] is False
    assert len(history(client, project)) == 1
    assert post(client, project, "build-1", at(1), xml("failed")).status_code == 409
    assert post(client, project, "build-1", at(2), xml("passed")).status_code == 409
    assert len(history(client, project)) == 1


def test_out_of_order_skipped_and_project_isolation(client, project):
    for day, status in [(4, "passed"), (1, "passed"), (3, "skipped"), (2, "failed")]:
        assert post(client, project, f"r-{day}", at(day), xml(status)).status_code == 201
    # Unstable is passed, failed, skipped, passed chronologically:
    # skips remain in history, but not in transition denominator.
    assert rank(client, project) == [{"suite": "unit", "classname": "TestAPI", "name": "unstable",
                                      "observations": 3, "passes": 2, "failures": 1,
                                      "switches": 2, "switch_rate": 1.0}]
    assert [r["status"] for r in history(client, project)] == ["passed", "skipped", "failed", "passed"]
    assert post(client, project + "-other", "r-1", at(1), xml("failed")).status_code == 201
    assert rank(client, project + "-other") == []
    assert rank(client, project, min_observations=4) == []


def test_consistently_failed_is_not_flaky(client, project):
    for day in range(1, 4):
        assert post(client, project, f"r-{day}", at(day), xml("error")).status_code == 201
    assert rank(client, project) == []
    assert all(r["status"] == "failed" for r in history(client, project))


def test_same_time_uses_run_key_tiebreaker(client, project):
    for key, status in [("c", "passed"), ("a", "passed"), ("b", "failed")]:
        assert post(client, project, key, at(1), xml(status)).status_code == 201
    assert rank(client, project)[0]["switches"] == 2
    assert [r["run_key"] for r in history(client, project)] == ["c", "b", "a"]


def test_rank_pagination_and_trend(client, project):
    for day in range(1, 5):
        a = "failed" if day % 2 == 0 else "passed"
        b = "failed" if day == 1 else "passed"
        child = lambda s: "<failure/>" if s == "failed" else ""
        payload = f'<testsuite name="unit"><testcase classname="C" name="alpha">{child(a)}</testcase><testcase classname="C" name="beta">{child(b)}</testcase></testsuite>'
        assert post(client, project, f"r-{day}", at(day), payload).status_code == 201
    assert rank(client, project, limit=1)[0]["name"] == "alpha"
    assert rank(client, project, limit=1, offset=1)[0]["name"] == "beta"
    daily = client.get(f"/v1/projects/{project}/trends").json()["items"]
    assert daily[0]["day"] == "2026-12-04"
    assert daily[0]["test_executions"] == 2 and daily[0]["failure_rate"] == 0.5
    assert daily[-1]["failures"] == 1


def test_skip_only_day_has_null_failure_rate(client, project):
    assert post(client, project, "skip", at(1), xml("skipped")).status_code == 201
    row = client.get(f"/v1/projects/{project}/trends").json()["items"][0]
    assert row["skipped"] == 1 and row["failure_rate"] is None


def test_invalid_reports_do_not_create_partial_runs(client, project):
    bad = '<testsuite name="unit"><testcase classname="TestAPI" name="unstable"/><testcase name="oops" time="-1"/></testsuite>'
    assert post(client, project, "run", at(1), bad).status_code == 422
    assert history(client, project) == []
    assert post(client, project, "run", at(1), xml("passed")).status_code == 201
    assert history(client, project)[0]["duration_ms"] == 75


def test_concurrent_replay(client, project):
    def submit(_):
        return post(client, project, "same", at(1), xml("passed")).status_code
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sorted(pool.map(submit, range(4))) == [200, 200, 200, 201]
    assert len(history(client, project)) == 1


def test_concurrent_conflicting_payload(client, project):
    def submit(status):
        return post(client, project, "same", at(1), xml(status)).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, ["passed", "failed"])) == [201, 409]
    assert len(history(client, project)) == 1


def test_input_validation_and_health(client, project):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert post(client, project, "x", "2026-12-01T12:00:00", xml("passed")).status_code == 422
    assert post(client, project, "x", at(1), xml("passed"), "text/plain").status_code == 415
    assert post(client, project, "x", at(1), b"x" * (2 * 1024 * 1024 + 1)).status_code == 413
    assert post(client, project, "x", at(1), "<notjunit/>").status_code == 422
    assert client.get(f"/v1/projects/{project}/flaky", params={"min_observations": 1}).status_code == 422
    assert client.get(f"/v1/projects/{project}/flaky", params={"limit": 1000}).status_code == 422
    assert client.get("/openapi.json").status_code == 200


def test_dashboard_assets(client):
    for route in ["/", "/dashboard"]:
        response = client.get(route)
        assert response.status_code == 200
        assert "Flaky Test Detective" in response.text
        assert "/assets/dashboard.js" in response.text
    assert client.get("/assets/styles.css").status_code == 200
    assert client.get("/assets/dashboard.js").status_code == 200
    assert client.get("/assets/../db.py").status_code == 404
