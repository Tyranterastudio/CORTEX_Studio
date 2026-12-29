"""The page at /docs, for development only.

Its script comes from another site. On this origin it could do anything that the person signed in
may do, so production does without the page. The document it shows, /openapi.json, needs no script
and is always there.
"""

import base64
import hashlib

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

# One fixed release. The browser refuses files that differ from these hashes, which were taken from
# the npm package swagger-ui-dist. A new version needs new ones:
# openssl dgst -sha384 -binary <file> | base64
_FILES = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.36.0"
_SCRIPT = f"{_FILES}/swagger-ui-bundle.js"
_SCRIPT_HASH = "sha384-fUpRgC19yPykTqzdrUbdAg8NTiu16NEKf9U12J+IJWCg8/1mEI8f2+PEIz60Wyd+"
_STYLE = f"{_FILES}/swagger-ui.css"
_STYLE_HASH = "sha384-z/AtSaOHGn5MJ5auAHXUypohywlIWLBZo1jeGmhdpVIbCnFhxAH92cwdV41oyINc"

_START = 'SwaggerUIBundle({url: "/openapi.json", dom_id: "#page", deepLinking: true})'
_START_HASH = f"sha256-{base64.b64encode(hashlib.sha256(_START.encode()).digest()).decode()}"

_PAGE = f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>Tyrantera API</title>
<link rel="icon" href="data:,">
<link rel="stylesheet" href="{_STYLE}" integrity="{_STYLE_HASH}" crossorigin="anonymous">
<div id="page">This page needs cdn.jsdelivr.net. <a href="/openapi.json">The document itself</a>
does not.</div>
<script src="{_SCRIPT}" integrity="{_SCRIPT_HASH}" crossorigin="anonymous"></script>
<script>{_START}</script>
</html>
"""

# Swagger UI sets styles at runtime, hence 'unsafe-inline' for styles only.
_CSP = (
    f"default-src 'none'; script-src {_SCRIPT} '{_START_HASH}'; "
    f"style-src {_STYLE} 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


def install(app: FastAPI) -> None:
    @app.get("/docs", include_in_schema=False)
    async def docs() -> HTMLResponse:
        return HTMLResponse(_PAGE, headers={"Content-Security-Policy": _CSP})
