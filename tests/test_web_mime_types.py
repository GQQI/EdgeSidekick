"""Windows registry must not make the UI serve .js as text/plain."""

import mimetypes

from metateam.api.mime_types import ensure_web_mime_types


def test_js_mime_survives_registry_text_plain() -> None:
    mimetypes.init()
    mimetypes.add_type("text/plain", ".js")
    mimetypes.add_type("text/plain", ".css")
    ensure_web_mime_types()
    assert mimetypes.guess_type("assets/index-abc.js")[0] == "text/javascript"
    assert mimetypes.guess_type("assets/index-abc.mjs")[0] == "text/javascript"
    assert mimetypes.guess_type("assets/index-abc.css")[0] == "text/css"
