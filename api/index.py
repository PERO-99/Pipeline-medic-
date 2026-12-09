"""Vercel serverless entrypoint delegating requests to the shared HTTP handler."""

import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parents[1])
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from server import Handler


class handler(Handler):
    """Vercel Python runtime handler subclass."""

    pass
