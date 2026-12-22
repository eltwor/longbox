"""R7: Web Push — store a phone's subscription, remove it, serve the VAPID key.

All three routes sit behind the same session gate as every other route (the
middleware in `app.py`; none of these paths is in `OPEN_PATHS`). No ComicVine
call, and no push is sent from here: sending happens only in the
`store_issues` dispatch hook, after a notification event commits.
"""

from __future__ import annotations

from fastapi import (
    APIRouter,
    HTTPException,
)

from longbox.api.deps import Connection
from longbox.push import (
    PushSubscription,
    SubscriptionWrite,
    UnsubscribeResult,
    UnsubscribeWrite,
    VapidPublicKey,
    configured_public_key,
    subscribe,
    unsubscribe,
)

router = APIRouter()


@router.post("/push/subscribe", response_model=PushSubscription)
def subscribe_push(conn: Connection, body: SubscriptionWrite) -> PushSubscription:
    """Store the phone's push subscription; a re-subscribe updates its keys.

    The endpoint is the row's identity, so subscribing twice leaves one row.
    """
    return subscribe(conn, body)


@router.post("/push/unsubscribe", response_model=UnsubscribeResult)
def unsubscribe_push(conn: Connection, body: UnsubscribeWrite) -> UnsubscribeResult:
    """Delete exactly this endpoint's row; idempotent when it is already gone."""
    return UnsubscribeResult(unsubscribed=unsubscribe(conn, body.endpoint))


@router.get("/push/vapid-public-key", response_model=VapidPublicKey)
def get_vapid_public_key() -> VapidPublicKey:
    """The VAPID public key the frontend passes to `pushManager.subscribe`.

    Authenticated like every other route: the key is public by design, but the
    endpoint that hands it out is part of the app's surface.
    """
    key = configured_public_key()
    if key is None:
        raise HTTPException(status_code=503, detail="push is not configured")
    return VapidPublicKey(public_key=key)
