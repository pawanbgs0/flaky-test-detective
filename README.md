# Flaky Test Detective

A backend service that turns JUnit XML test reports into an instability ranking and failure history. An always-failing test is a persistent defect; a test which changes its observed result from one run to another is a candidate for flaky-test investigation. The service distinguishes them using SQL window functions rather than treating all failures as flaky.

Developed with AI assistance in December 2026.

## Interface preview

![Analytics dashboard with report ingestion, trends, ranking and history.](docs/interface.png)

Actual local browser capture using synthetic demonstration data.

## Features

- Idempotent, transactional ingestion of JUnit XML from CI jobs, with project and external run IDs.
- PostgreSQL-backed ranking by observed pass/fail transitions using `LAG`, with deterministic event-time ordering.
- Test-result history and daily failure trends; skipped tests excluded from transition and failure-rate denominators.
- Strict request limits and XML validation, no storage of raw logs or stack traces.
- Interactive, responsive stability dashboard: filter project data, import JUnit reports, load synthetic reports, inspect ranked candidates, daily trends and run history.
- FastAPI-generated Swagger UI, Docker Compose with PostgreSQL, a synthetic runnable demo, and pytest tests.

## Architecture

```mermaid
flowchart LR
  CI[CI job: JUnit XML] -->|POST with project, run key, timestamp| API[FastAPI]
  API --> P[Bounded XML parser]
  P --> T[Atomic run/results insert]
  T --> DB[(PostgreSQL)]
  UI[Swagger / CI consumer] -->|GET ranking, history, trends| API
  API -->|Parameterized SQL and LAG window| DB
```

**Data model:** `runs` is keyed by `(project, run_key)` and records canonical UTC event time, SHA-256 of the exact XML bytes and test count. `results` uses a compound primary key `(project, run_key, suite, classname, name)` and a foreign key to the corresponding run. Indexed project/time and test identity columns support common reads.

### Ranking algorithm

For each test identity in a project:

1. Filter observed outcomes to passed/failed only.
2. Order them by normalized UTC start time, then external run key for ties. Uploads may arrive out of order.
3. Use `LAG(status) OVER (PARTITION BY suite, classname, name ORDER BY started_at, run_key)` to retrieve the previous observed result.
4. Count transitions with conditional aggregation; calculate `switch_rate = switches / (observations - 1)`.
5. Filter to a minimum sample count (default 3), require at least one switch, then order by rate (descending), observations (descending), then the test identity.

Example: `pass → fail → skipped → pass → pass` has 4 comparable observations, 2 switches and a switch rate of 2/3. `fail → fail → fail` has no switches and is not ranked as flaky. The metric measures outcome volatility, not the statistical probability of a true flaky defect: product fixes, environmental changes and differing code revisions can also cause switches.

### Ingestion and consistency

An identical replay (same project, run key, normalized timestamp, XML bytes) returns HTTP 200 without duplicate rows. Reusing the key for different data returns 409. An insert uses `ON CONFLICT ... DO NOTHING` and a subsequent existing-row comparison inside a transaction; concurrent identical submissions converge on the same run. The results and run commit atomically.

JUnit reports must be UTF-8 XML with a testsuite/testsuites root. DTDs and custom entities are rejected. The service limits request bytes to 2 MiB, test count to 10,000, XML depth to 32 and test identity components to 512 UTF-8 bytes; it rejects malformed XML, non-finite/invalid durations and duplicated test identities in a run. Failure and error are both classified as failed. No failure message, stack trace or raw XML is persisted.

## Quick start

### PostgreSQL + Docker Compose (recommended)

Requires Docker with the Compose plugin.

```sh
docker compose up --build -d
docker compose ps
curl -fsS http://127.0.0.1:8000/healthz
python3 demo.py
```

Open the [Stability Lab dashboard](http://127.0.0.1:8000/) in your browser. The API listens on `127.0.0.1:8000`; [Swagger UI](http://127.0.0.1:8000/docs) exposes the API contract. The database is on the internal Compose network. The named Docker volume preserves reports across restarts. `docker compose down` stops services without erasing the volume. The Compose credentials are intentionally local demo values, not production secrets.

### Python-only local trial (SQLite)

Requires Python 3.12+.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m uvicorn flaky_test_detective.api:app --host 127.0.0.1 --port 8000
# In a second terminal:
python demo.py
```

Without a `DATABASE_URL`, the API uses a local `flaky-demo.db`. Use `DATABASE_URL=postgresql://user:password@host:5432/database` for an external PostgreSQL database. The versioned schema is not managed by migrations at this stage; startup creates the tables and indexes if missing.

## Dashboard

The light-themed Stability Lab is served at `/` or `/dashboard`. It uses the same-origin FastAPI endpoints and no hosted frontend libraries or CDN assets.

- **Load sample data** imports eight synthetic JUnit reports to the separate `dashboard-demo` project; repeated imports are idempotent.
- **Project** loads an existing project or a new empty project. **Import JUnit report** takes a UTF-8 XML file, run ID and local start time; the UI converts the timestamp to UTC before submitting.
- **Recent dates** controls how many actual reported UTC dates are shown in the summary and stacked trend (missing dates are not invented).
- **Minimum runs** changes the SQL ranking threshold; the search field filters the returned candidates by test, class and suite. Select a ranked test to see chronological outcomes and the latest 30 history records.
- Summary values are computed from actual API responses. Ranking counts are for all history and bounded to the first 200 candidates; date-window counts reflect the latest selected reporting dates.

The dashboard is intended for a local workspace only: project selection is not authentication or authorization.

## API

| Method | Path (under `/v1/projects/{project}`) | Purpose |
| --- | --- | --- |
| POST | `/runs?run_key=build-42&started_at=2026-12-01T10:00:00Z` | Submit raw XML |
| GET | `/flaky?min_observations=3&limit=20&offset=0` | Rank unstable tests |
| GET | `/history?suite=unit&classname=DemoAPI&name=alternating` | Per-test result history |
| GET | `/trends?limit=30&offset=0` | Daily failure counts and rates |
| GET | `/healthz` (root path) | Database readiness |

```sh
curl -X POST 'http://127.0.0.1:8000/v1/projects/my-app/runs?run_key=build-42&started_at=2026-12-01T10:00:00Z' \
  -H 'Content-Type: application/xml' \
  --data-binary @examples/junit-example.xml
curl -s 'http://127.0.0.1:8000/v1/projects/synthetic-demo/flaky'
curl -s 'http://127.0.0.1:8000/v1/projects/synthetic-demo/history?suite=unit&classname=DemoAPI&name=alternating'
curl -s 'http://127.0.0.1:8000/v1/projects/synthetic-demo/trends'
```

The `demo.py` script sends four synthetic reports in non-chronological arrival order and queries each read endpoint. Expect `alternating` and `skip_then_flip` at switch rate 1.0, `recovered` at 1/3, and `consistently_broken` absent from the flaky ranking. Re-running the demo with the same project should return 200 for all ingests without increasing the counts. Daily failure rates divide failures by the passed+failed count; an all-skipped day returns null. Missing days are not manufactured.

## Testing

```sh
python -m pytest -q
# Also exercise PostgreSQL against an explicitly disposable test database:
TEST_DATABASE_URL=postgresql://user:password@localhost:5432/detective_test python -m pytest -q
```

API integration tests are parameterized for SQLite and PostgreSQL, covering idempotence, conflicting duplicates, concurrent submissions, project isolation, out-of-order arrival, ties, skipped results, validation, and pagination. Parser tests cover nested suites, namespace handling, unsafe XML, invalid durations, bounds and report ambiguity. GitHub Actions is configured to run all tests using a PostgreSQL 16 service. If `TEST_DATABASE_URL` is unset, PostgreSQL tests are explicitly skipped; use a disposable database because tests leave isolated project rows.

### Verified local results

- `pytest`: **37 passed** (SQLite API tests, PostgreSQL 16.2 API tests, parser tests, and dashboard asset checks).
- HTTP smoke test: launched Uvicorn against PostgreSQL 16.2, submitted all four synthetic JUnit reports; all returned HTTP 201. Replayed the same four reports; all returned HTTP 200 and history remained at four entries. Ranking matched the expected scores (1.0, 1.0, 0.3333).
- Browser UI verified with local headless Chromium against live FastAPI/PostgreSQL: synthetic report import and replay, date range, search, rank selection, threshold filter, project switch, XML file upload/replay, and desktop/mobile responsive view (no JavaScript errors).
- Docker and GitHub Actions were not executed in this environment. Their configuration is provided but not claimed as a passing run.

## Design trade-offs and next steps

- The identity `suite/classname/name` assumes names are stable across builds. Duplicate identities within one run are rejected rather than guessing which retry is authoritative.
- UTC timestamps are stored as canonical fixed-width strings so ordering and day grouping match across PostgreSQL and SQLite. A PostgreSQL-only production version would use native `timestamptz`.
- SQL window aggregation recalculates on read. For very large histories, inspect query plans, limit time windows and consider a materialized view or incrementally maintained aggregates.
- Offset pagination is simple but may drift if new runs arrive between requests. Snapshot or cursor pagination is a future improvement.
- No authentication, tenancy enforcement, upload queue, retention policy, or external exposure. Project names partition data but do not authorize access. Keep the server on localhost; production use needs authenticated CI tokens, RBAC, rate limiting, TLS, and data-retention controls.
- This service detects volatility; it does not prove nondeterminism. Compare repeated runs of the same revision/environment and investigate correlation with CI changes before declaring a genuine flaky test.

## Engineering walkthrough

Start with `flaky_test_detective/api.py` for the API contract and limits; then `junit.py` for identity and outcome normalization, and `db.py` for transaction rules and SQL. Try changing the demo sequence, then predict the switch counts before running it. Discuss why `LAG` must run after skip filtering and why an ingest timestamp is not a substitute for event time. As an extension, design a revision/build-environment dimension and compare only identical revisions to improve the signal.
