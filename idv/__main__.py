"""Command line: ``python -m idv serve`` and ``python -m idv fetch-models``."""

from __future__ import annotations

import argparse
import logging
import os

from idv import face
from idv.config import load_settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m idv")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the API, capture app and admin portal")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    commands.add_parser("fetch-models", help="download the face models (about 39 MB)")
    args = parser.parse_args()

    if args.command == "fetch-models":
        for path in face.fetch_models():
            print(f"ok {path}")
        return

    import uvicorn

    from idv.app import create_app

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    os.environ.setdefault("IDV_BASE_URL", f"http://localhost:{args.port}")
    settings = load_settings()
    print(f"IDV data directory: {settings.data_dir}")
    print(f"Demo:   {settings.base_url}/demo")
    print(f"Admin:  {settings.base_url}/admin")
    if settings.generated:
        print(f"Generated secrets were saved to {settings.data_dir / 'secrets.json'} "
              "(API key, admin password, webhook secret).")
    if not face.models_available():
        print("Face models are missing. Run: python -m idv fetch-models")
    uvicorn.run(create_app(settings), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
