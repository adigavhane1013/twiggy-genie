"""Single-process hosted entry point; derive internal MCP URL from the host port."""
import os
from collections.abc import MutableMapping

from dotenv import load_dotenv

from .web_app import WEB_DIST


def hosting_port(env: MutableMapping[str, str]) -> int:
    try:
        port = int(env.get("PORT", "10000"))
    except ValueError:
        raise ValueError("PORT must be an integer in 1..65535") from None
    if not 1 <= port <= 65535:
        raise ValueError("PORT must be an integer in 1..65535")
    env.setdefault("TWIGGY_MCP_URL", f"http://127.0.0.1:{port}/mcp")
    return port


def main():
    load_dotenv()
    port = hosting_port(os.environ)
    if not (WEB_DIST / "index.html").is_file() or not (WEB_DIST / "assets").is_dir():
        raise RuntimeError("Build the web app before starting the hosted service")
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=port, workers=1)


if __name__ == "__main__":
    main()
