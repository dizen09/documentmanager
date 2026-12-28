"""Local development entry point: python -m backend.main

Proxy header handling lives in the application (DOCUMENT_MANAGER_TRUSTED_PROXIES
and DOCUMENT_MANAGER_PUBLIC_ORIGIN), so Uvicorn's own proxy-header middleware
is disabled here: otherwise Uvicorn would trust forwarded headers from
127.0.0.1 by default and rewrite the client address/scheme before the app.
When starting Uvicorn manually, pass --no-proxy-headers for the same reason.
"""

import uvicorn

from .api import app


def main() -> None:
    # Localhost only: authentication is enabled, but TLS is still needed for remote use.
    uvicorn.run(
        app, host="127.0.0.1", port=8000, reload=False, proxy_headers=False
    )


if __name__ == "__main__":
    main()
