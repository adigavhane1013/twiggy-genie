"""Start a local PostgreSQL database and either serve the API or run tests."""
import argparse
import os
import secrets
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
BIN = Path(find_spec("pgserver").origin).parent / "pginstall" / "bin"


def postgres(command, *args):
    exe = command + (".exe" if os.name == "nt" else "")
    subprocess.run([str(BIN / exe), *args], check=True)


def run(home: Path, test: bool):
    home.mkdir(mode=0o700, exist_ok=True)
    data = home / "postgres"
    password = home / "db-password"
    if not (data / "PG_VERSION").exists():
        password.write_text(secrets.token_hex(32), encoding="ascii")
        postgres("initdb", "-D", data, "-U", "twiggy", "-E", "UTF8", "--no-locale",
                 "--auth=scram-sha-256", f"--pwfile={password}")
        with (data / "postgresql.conf").open("a", encoding="ascii") as config:
            config.write("\nunix_socket_directories = ''\n")

    port = 55433 if test else 55432
    postgres("pg_ctl", "-D", data, "-l", home / "postgres.log", "-w",
             "-o", f"-h 127.0.0.1 -p {port}", "start")
    try:
        os.environ["DATABASE_URL"] = (
            f"postgresql://twiggy:{password.read_text().strip()}@127.0.0.1:{port}/postgres"
        )
        os.environ["JWT_SECRET"] = secrets.token_hex(32)
        os.environ["TWIGGY_ENV"] = "local"
        subprocess.run([sys.executable, "-m", "app.seed"], cwd=ROOT, check=True)
        if test:
            return subprocess.call([sys.executable, "-m", "pytest", "-q"], cwd=ROOT,
                                   env={**os.environ, "TWIGGY_RATE_LIMITS": "off"})
        import uvicorn
        uvicorn.run("app.main:app", host="127.0.0.1", port=8000)
    finally:
        postgres("pg_ctl", "-D", data, "-m", "fast", "-w", "stop")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true", help="Use a temporary database")
    args = parser.parse_args()
    if args.test:
        with TemporaryDirectory() as temp:
            sys.exit(run(Path(temp), True))
    else:
        run(ROOT / ".local", False)
