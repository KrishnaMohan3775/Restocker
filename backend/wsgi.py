"""Production WSGI entry point (no Flask debug server, no reloader, no debugger).

Render start command (see render.yaml / DEPLOYMENT.md):
    waitress-serve --host=0.0.0.0 --port=$PORT --threads=8 --url-scheme=https wsgi:app

waitress serves the app from ONE multi-threaded process, which the in-memory login rate limiter relies on.
"""
import logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

from app import app  # noqa: E402,F401  (startup checks in create_app refuse unsafe deployments)
