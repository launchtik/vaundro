"""API and MCP requests per minute on hosted plans (decided 16 December 2026: 60, 120 and 300 a minute for
Starter, Team and Business, 120 in the free trial). Off unless billing is on (HOSTED=true, not the demo).

Counted per API token, per clock minute, in Postgres (api_rate_counts), so every process that serves the
API or MCP shares one count. A token gets the highest limit among the plans of the workspaces its owner is
a member of; with no plan at all, Starter's. Signed-in browser pages aren't counted.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import auth, billing
from app.models import User, Workspace

# Below the lowest limit no plan needs to be looked up.
LOWEST = min([p.api_per_minute for p in billing.PLANS.values()] + [billing.TRIAL.api_per_minute])
_CACHE_S = 60
_limits: dict[uuid.UUID, tuple[float, int]] = {}


@dataclass
class Exceeded:
    limit: int
    retry_after: int

    @property
    def message(self) -> str:
        return (f"too many requests: this account's plan allows {self.limit} API and MCP requests a minute. "
                f"Try again in {self.retry_after} seconds")


def per_minute(db: Session, user: User) -> int:
    """The highest requests-a-minute among the plans of the user's workspaces (Starter's if none)."""
    hit = _limits.get(user.id)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    best = billing.PLANS["starter"].api_per_minute
    for ws_id in auth.workspace_ids_for(db, user):
        ws = db.get(Workspace, ws_id)
        st = billing.state(db, ws)
        if st.plan is not None and st.status not in ("lapsed", "none", "over_workspaces"):
            best = max(best, st.plan.api_per_minute)
    _limits[user.id] = (time.monotonic() + _CACHE_S, best)
    return best


def forget(user_id: uuid.UUID | None = None) -> None:
    """Drop cached limits (all, or one user's), e.g. after a plan change in tests."""
    if user_id is None:
        _limits.clear()
    else:
        _limits.pop(user_id, None)


def hit(db: Session, token_id: uuid.UUID, user: User) -> Exceeded | None:
    """Count one request by this token. Returns Exceeded if it is over the limit (the caller refuses it)."""
    if not billing.enabled():
        return None
    n, left = db.execute(text("""
        INSERT INTO api_rate_counts (token_id, minute, n) VALUES (:t, date_trunc('minute', now()), 1)
        ON CONFLICT (token_id, minute) DO UPDATE SET n = api_rate_counts.n + 1
        RETURNING n, extract(epoch FROM date_trunc('minute', now()) + interval '1 minute' - now())"""),
        {"t": token_id}).one()
    if n == 1:  # a new minute for this token: clear out old ones
        db.execute(text("DELETE FROM api_rate_counts WHERE minute < now() - interval '5 minutes'"))
    db.commit()
    if n <= LOWEST:
        return None
    limit = per_minute(db, user)
    if n <= limit:
        return None
    return Exceeded(limit, max(1, int(left) + 1))
