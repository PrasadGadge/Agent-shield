from fastapi import FastAPI

from backend.app.config import Settings


def create_app() -> FastAPI:
    settings = Settings()
    app = FastAPI(title="AgentShield")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


app = create_app()
