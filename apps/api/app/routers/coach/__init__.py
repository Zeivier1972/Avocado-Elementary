"""Coach section router, assembled from focused submodules.

The endpoints live in sibling modules (planning, assessments, di, review,
imports, scheduling); importing them here registers their routes on the
shared `router` defined in `_common`. Public surface is unchanged:
`from app.routers import coach; coach.router`.
"""
from app.routers.coach._common import *  # noqa: F401,F403
from app.routers.coach._common import router  # explicit: the app needs it

# Import for side effect: each module registers its routes on `router`.
from app.routers.coach import (  # noqa: E402,F401
    planning,
    assessments,
    di,
    review,
    imports,
    scheduling,
)

__all__ = ["router"]
