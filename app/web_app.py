"""Serve only the built React app and its public assets on the API origin."""
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

WEB_DIST = Path(__file__).resolve().parents[1] / "web" / "dist"


def mount_web(app: FastAPI, directory: Path = WEB_DIST) -> bool:
    # Source-only development serves React from Vite instead.
    if not (directory / "index.html").is_file() or not (directory / "assets").is_dir():
        return False

    @app.get("/", include_in_schema=False)
    def index():
        # Avoid retaining an old index that references superseded hashed assets.
        return FileResponse(directory / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/{name}.webp", include_in_schema=False)
    def public_image(name: str):
        # Vite copies the three catalogue illustrations to the dist root.
        path = directory / (name + ".webp")
        if path.resolve().parent != directory.resolve() or not path.is_file():
            raise HTTPException(404, "Image not found")
        return FileResponse(path, media_type="image/webp")

    app.mount("/assets", StaticFiles(directory=directory / "assets"), name="web-assets")
    return True
