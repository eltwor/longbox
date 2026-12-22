"""Waiting for a deep fetch that now runs off the request (D43).

Every deep-fetch route used to answer only when its pass was finished, so a test could
POST and read the database on the next line. Since D43 the POST answers with the plan
and the pass runs on its own thread: the rows appear a moment later, and every test
that used to assert them immediately has to wait for the job to close first.

`wait_for_fetch` is that wait, over the same `GET /fetches/status` the pages poll. The
job that closed is identified by comparing with the `last` job from before the POST —
not by a count, and not by a timestamp this side of the wire, so the helper cannot
mistake the previous test's job for this one.
"""

from __future__ import annotations

import time

import httpx

#: How long a recorded pass may take. Generous: a live pass is minutes, a replayed
#: one is milliseconds, and a wedged job should fail the test rather than hang it.
TIMEOUT = 120.0


def fetch_status(client: httpx.Client) -> dict:
    """The registry's answer, exactly as the page reads it."""
    response = client.get("/fetches/status")
    assert response.status_code == 200, response.text
    return response.json()


def wait_for_fetch(
    client: httpx.Client, *, previous: dict | None = None, timeout: float = TIMEOUT
) -> dict:
    """Poll until the pass this test started has closed; return its final state.

    `previous` is the `last` job from before the POST. The helper returns when
    `last` has moved on from it and nothing is running, so a job that finished
    between the POST and the first poll is still found.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        payload = fetch_status(client)
        current, last = payload["current"], payload["last"]
        if current is None and last is not None and last != previous:
            return last
        time.sleep(0.02)
    raise AssertionError(f"the fetch did not finish within {timeout} s")


def post_and_wait(
    client: httpx.Client,
    path: str,
    *,
    body: dict | None = None,
    timeout: float = TIMEOUT,
) -> tuple[dict, dict | None]:
    """POST a deep-fetch route, wait for its pass, and return (plan, job).

    A refusal (`queued: false`) starts no job, so the job is None: the caller's
    assertion is about the reason, and there is nothing to wait for.

    `body` is D88's picker selection. Left out, the request carries no body at all,
    which is the statement that has always meant "everything the queue holds".
    """
    previous = fetch_status(client)["last"]
    response = client.post(path, **({} if body is None else {"json": body}))
    assert response.status_code == 202, response.text
    plan = response.json()
    if not plan["queued"]:
        return plan, None
    return plan, wait_for_fetch(client, previous=previous, timeout=timeout)
