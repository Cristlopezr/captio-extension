from fastapi import FastAPI

app = FastAPI(title="SubIt Backend")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}

