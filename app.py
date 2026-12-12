"""ClaimDesk backend — FastAPI application factory.

Three-process architecture (docs/architecture.md): this is the :8000 process and
the ONLY writer to the SQLite database. Both frontends talk to it through the
Vite /api proxy; the judges' harness talks to it directly.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import db
import seed as seeding
from engine.errors import ApiError
from routers import admin, claims, meta

UPLOAD_DIR = Path(__file__).resolve().parent / "uploads"


@asynccontextmanager
async def lifespan(app: FastAPI):
    UPLOAD_DIR.mkdir(exist_ok=True)
    conn = db.connect()
    db.init_schema(conn)
    seeding.initialise_if_empty(conn)
    conn.close()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="ClaimDesk API", version="1.0.0", lifespan=lifespan)

    # In dev the Vite proxy means no CORS; in production (Vercel → Render) the
    # browsers hit this API cross-origin, so allow the configured frontend origins.
    allowed = os.environ.get("ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:3001").split(",")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in allowed if o.strip()],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    app.include_router(admin.router)
    app.include_router(claims.router)
    app.include_router(meta.router)

    @app.get("/api/health")
    def health():
        conn = db.connect()
        try:
            n = db.query_one(conn, "SELECT COUNT(*) AS n FROM claims")["n"]
        finally:
            conn.close()
        return {"ok": True, "claims": n}

    # Uniform error envelope: {"error": "<human-readable>"} — no stack traces leak.
    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        return JSONResponse(status_code=exc.status_code, content={"error": exc.message})

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        # Full detail in the server log only — clients get a generic envelope.
        print(f"[error] {request.method} {request.url.path}: {exc!r}")
        return JSONResponse(status_code=500, content={"error": "Something went wrong on our side. Please try again."})

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn
    # Single worker is deliberate: exactly one writer process and one SLA scheduler.
    uvicorn.run(app, host="0.0.0.0", port=8000, workers=1)
