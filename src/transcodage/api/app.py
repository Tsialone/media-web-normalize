from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi_pagination import add_pagination

from transcodage.api.auth import AuthController
from transcodage.api.common import WorkerFactory, build_container, register_exception_handlers
from transcodage.api.files import FilesController
from transcodage.api.statuses import StatusesController
from transcodage.api.system import SystemController
from transcodage.config.settings import PipelineConfig
from transcodage.infrastructure.media import CommandRunner


def create_app(
    config: PipelineConfig | None = None,
    *,
    runner: CommandRunner | None = None,
    worker_factory: WorkerFactory | None = None,
) -> FastAPI:
    """Assemble l'application FastAPI à partir du conteneur et des contrôleurs métier."""
    resolved_config = config or PipelineConfig.from_env()
    container = build_container(
        resolved_config,
        runner=runner,
        worker_factory=worker_factory,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        container.db.run_migrations()
        container.worker.start()
        try:
            yield
        finally:
            container.worker.stop()
            container.db.dispose()

    app = FastAPI(
        title="Transcodage MP4 Web API",
        version="0.3.0",
        description="API asynchrone de normalisation vidéo vers MP4 Web universel.",
        lifespan=lifespan,
    )
    app.state.container = container
    if resolved_config.cors_allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(resolved_config.cors_allowed_origins),
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )
    register_exception_handlers(app)

    for controller in (
        SystemController(),
        AuthController(),
        FilesController(),
        StatusesController(),
    ):
        app.include_router(controller.router)

    add_pagination(app)

    return app
