"""MIME types for the packaged UI.

On some Windows PCs the registry key HKCR\\.js "Content Type" is text/plain.
Python's mimetypes reads that table, so the local server labels .js as text
and the browser refuses to run the module script. Register the web types
after mimetypes.init() so a bad registry value cannot win.
"""

from __future__ import annotations

import mimetypes

_WEB_TYPES = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".wasm": "application/wasm",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".map": "application/json",
}


def ensure_web_mime_types() -> None:
    mimetypes.init()
    for ext, mime in _WEB_TYPES.items():
        mimetypes.add_type(mime, ext, strict=True)
