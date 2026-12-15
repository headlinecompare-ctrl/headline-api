"""Lambda entry point: API Gateway (HTTP API, payload v2) events -> the ASGI app.

The app, its settings and its database connection are created once per container (at
import) and reused by every request that container serves.
"""

from __future__ import annotations

import logging

from mangum import Mangum

from headline_api.app import app

logging.getLogger().setLevel(logging.INFO)

handler = Mangum(app, lifespan="off")
