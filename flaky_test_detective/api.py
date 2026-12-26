"""HTTP API with bounded requests, typed inputs, and generated OpenAPI."""
import hashlib
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path as FilesystemPath
from typing import Annotated

from fastapi import FastAPI, HTTPException, Path, Query, Request, Response
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .db import Database, RunConflict
from .junit import MAX_REPORT_BYTES, InvalidReport, parse_report

Project = Annotated[str, Path(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]
RunKey = Annotated[str, Query(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]
Name = Annotated[str, Query(min_length=1, max_length=512)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100_000)]
Minimum = Annotated[int, Query(ge=2, le=10_000)]


def utc_timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise HTTPException(422, "started_at must contain a timezone")
    try:
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (OverflowError, ValueError):
        raise HTTPException(422, "started_at is outside supported UTC range") from None


def create_app(database_url: str | None = None) -> FastAPI:
    db = Database(database_url or os.environ.get("DATABASE_URL", "sqlite:///./flaky-demo.db"))

    @asynccontextmanager
    async def lifespan(app):
        await run_in_threadpool(db.initialize)
        yield

    app = FastAPI(title="Flaky Test Detective", version="1.0.0",
                  description="Ingest JUnit XML and rank unstable tests by outcome changes.",
                  lifespan=lifespan)

    web = FilesystemPath(__file__).with_name("web")
    app.mount("/assets", StaticFiles(directory=web), name="assets")

    @app.get("/", include_in_schema=False)
    @app.get("/dashboard", include_in_schema=False)
    def dashboard():
        return FileResponse(web / "index.html")

    @app.get("/healthz")
    def healthz():
        try:
            db.healthy()
        except Exception:
            raise HTTPException(503, "database unavailable") from None
        return {"status": "ok"}

    @app.post("/v1/projects/{project}/runs", status_code=201,
              responses={200: {"description": "Identical replay"}, 409: {"description": "Conflicting run key"},
                         413: {"description": "Report too large"}, 415: {"description": "Unsupported content type"}},
              openapi_extra={"requestBody": {"required": True, "content": {
                  "application/xml": {"schema": {"type": "string", "example": '<testsuite name="unit"><testcase classname="Test" name="test_one"/></testsuite>'}}
              }}})
    async def ingest(project: Project, run_key: RunKey, started_at: datetime, request: Request, response: Response):
        timestamp = utc_timestamp(started_at)
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() not in {"application/xml", "text/xml"}:
            raise HTTPException(415, "send JUnit XML as application/xml")
        declared_length = request.headers.get("content-length")
        if declared_length:
            try:
                if not 0 <= int(declared_length) <= MAX_REPORT_BYTES:
                    raise HTTPException(413, "report exceeds 2 MiB")
            except ValueError:
                raise HTTPException(400, "invalid Content-Length") from None
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_REPORT_BYTES:
                raise HTTPException(413, "report exceeds 2 MiB")
            data.extend(chunk)
        payload = bytes(data)
        try:
            results = await run_in_threadpool(parse_report, payload)
        except InvalidReport as exc:
            raise HTTPException(422, str(exc)) from None
        digest = hashlib.sha256(payload).hexdigest()
        try:
            created, count = await run_in_threadpool(db.ingest, project, run_key, timestamp, digest, results)
        except RunConflict:
            raise HTTPException(409, "run key already used with different XML or timestamp") from None
        if not created:
            response.status_code = 200
        return {"project": project, "run_key": run_key, "started_at": timestamp,
                "created": created, "test_count": count}

    @app.get("/v1/projects/{project}/flaky")
    def flaky(project: Project, min_observations: Minimum = 3, limit: Limit = 20, offset: Offset = 0):
        return {"items": db.ranks(project, min_observations, limit, offset), "limit": limit, "offset": offset}

    @app.get("/v1/projects/{project}/history")
    def history(project: Project, suite: Name, classname: Name, name: Name, limit: Limit = 50, offset: Offset = 0):
        return {"items": db.history(project, suite, classname, name, limit, offset), "limit": limit, "offset": offset}

    @app.get("/v1/projects/{project}/trends")
    def trends(project: Project, limit: Limit = 30, offset: Offset = 0):
        return {"items": db.trends(project, limit, offset), "limit": limit, "offset": offset}

    return app


app = create_app()
