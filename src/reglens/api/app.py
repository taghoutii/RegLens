"""FastAPI app: POST /api/v1/ask (server-sent events) and GET /api/v1/health.

Run (repository root, virtual environment active, `docker compose up -d`):
    uvicorn reglens.api.app:app --port 8000
The models (bge-m3, the reranker and the spaCy models of the PII masker) are loaded once
at startup; the server answers once they are loaded (GET /api/v1/health then returns 200;
a first run also downloads them). Questions are traced, masked, when the Langfuse keys are
set and API_TRACING is not false.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from reglens.api.schemas import AskRequest, HealthResponse, sse
from reglens.api.service import AskService, build_service
from reglens.config import get_settings

API = "/api/v1"


def create_app(
    service: AskService | None = None, allowed_origins: list[str] | None = None
) -> FastAPI:
    """The app; `service` replaces the real pipeline and `allowed_origins` the setting
    (tests)."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        svc = service if service is not None else \
            await asyncio.to_thread(build_service, get_settings())  # fmt: skip
        app.state.service = svc
        try:
            yield
        finally:
            await svc.aclose()

    app = FastAPI(title="RegLens", lifespan=lifespan)
    origins = get_settings().api_allowed_origins if allowed_origins is None else allowed_origins
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"],
                       allow_headers=["Content-Type"])  # fmt: skip

    @app.post(f"{API}/ask", response_class=StreamingResponse)
    async def ask(body: AskRequest, request: Request) -> StreamingResponse:
        svc: AskService = request.app.state.service
        events = (sse(e) async for e in svc.ask(body))
        return StreamingResponse(events, media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})  # fmt: skip

    @app.get(f"{API}/health", response_model=HealthResponse)
    async def health(request: Request) -> JSONResponse:
        svc: AskService | None = getattr(request.app.state, "service", None)
        status = HealthResponse(qdrant=svc is not None and await svc.qdrant_reachable(),
                                models=svc is not None,
                                cache=svc is not None and await svc.cache_reachable())  # fmt: skip
        code = 200 if status.qdrant and status.models else 503
        return JSONResponse(status.model_dump(), status_code=code)

    return app


app = create_app()
