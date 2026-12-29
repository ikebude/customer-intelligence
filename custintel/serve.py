"""Start the server (the API and the web app).

    python -m custintel.serve

Listens on 0.0.0.0:8000. Set CUSTINTEL_TRUST_PROXY=1 only when the server sits behind a proxy you
run (Caddy in deploy/docker-compose.prod.yml) and its port isn't reachable any other way: then the
client address comes from the proxy's X-Forwarded-For, so rate limits apply per person and not to
the proxy as a whole. Without it, forwarded headers are ignored, so nobody can fake their address.
"""

from __future__ import annotations

import logging
import os

import uvicorn


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    trust = os.getenv("CUSTINTEL_TRUST_PROXY", "0").strip() == "1"
    uvicorn.run(
        "custintel.api:app",
        host=os.getenv("HOST", "0.0.0.0"),  # noqa: S104 (a container listens on all its interfaces)
        port=int(os.getenv("PORT", "8000")),
        proxy_headers=trust,
        forwarded_allow_ips="*" if trust else None,
        server_header=False,
        access_log=False,  # custintel.access logs one line per request without query strings
        workers=1,  # sign-in throttling and rate limits are kept in memory: one process
    )


if __name__ == "__main__":
    main()
