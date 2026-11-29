from fastapi import FastAPI

app = FastAPI(
    title="MessageMind AI",
    description="A personal AI-powered email triage assistant.",
    version="0.1.0",
)


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "application": "MessageMind AI",
    }