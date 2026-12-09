from __future__ import annotations

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
import uvicorn
from fastapi.middleware.cors import CORSMiddleware

from sql_database_agent.app.routes import auth, databases, llm_settings, conversations
from sql_database_agent.config.settings import settings
from sql_database_agent.database.session import engine


@asynccontextmanager
async def lifespan(app: FastAPI):
    # One shared HTTP client (email, LLM test pings) for the whole process.
    async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
        app.state.http_client = client
        yield
    await engine.dispose()


app = FastAPI(title="SQL Database Agent", lifespan=lifespan)

if settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.include_router(auth.router)
app.include_router(llm_settings.router)
app.include_router(databases.router)
app.include_router(conversations.router)

@app.get("/", tags=["meta"])
async def root():
    return {"message":"SQL Database Agent is up and running"}

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    host = "0.0.0.0"
    port = 8000
    uvicorn.run(
        "sql_database_agent.app.server:app",
        host=host,
        port=port,
        reload=False,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )