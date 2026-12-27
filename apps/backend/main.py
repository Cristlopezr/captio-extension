from fastapi import FastAPI

app = FastAPI(title="SubSync Backend")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}

