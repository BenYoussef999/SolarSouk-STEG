"""Serves the two browser interfaces straight from Django (no extra container, no build step).

    /          user app (farmers / auditors)       frontend/user.html
    /console/  test console (demo + diagnostics)   frontend/console.html
    /ui/<file> shared css/js (allow-list only)
Pages are static; every piece of data still goes through the JWT-protected API."""
from pathlib import Path

from django.http import Http404, HttpResponse

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
TYPES = {"app.css": "text/css", "core.js": "text/javascript",
         "user.html": "text/html", "console.html": "text/html"}


def asset(request, name):
    if name not in TYPES or not (FRONTEND / name).is_file():
        raise Http404
    resp = HttpResponse((FRONTEND / name).read_bytes(), content_type=TYPES[name] + "; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    return resp


def page(name):
    return lambda request: asset(request, name)
