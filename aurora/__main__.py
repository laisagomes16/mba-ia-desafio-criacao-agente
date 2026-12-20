"""Sobe a API: uv run python -m aurora"""

import uvicorn

if __name__ == "__main__":
    uvicorn.run("aurora.api:app", host="127.0.0.1", port=8000)
