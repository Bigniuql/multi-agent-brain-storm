"""启动入口：uv run python run.py 或 python run.py"""

import os

import uvicorn

from brainstorm.server import create_app

app = create_app()

if __name__ == "__main__":
    uvicorn.run(
        app,
        host=os.environ.get("BRAINSTORM_HOST", "127.0.0.1"),
        port=int(os.environ.get("BRAINSTORM_PORT", "8765")),
        log_level="info",
    )
