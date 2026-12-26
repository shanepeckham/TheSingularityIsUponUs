"""One-shot PyGithub client for one deadline-bound docs-pilot write.

The parent kills this process at the runtime deadline, so no write (or retry)
can start after the run stops. If the deadline passes before the request is
sent, it exits with ``NOT_SENT`` so the parent knows nothing reached GitHub.
The worker prints ``SENDING`` immediately before the request; output without
that line proves the parent stopped the worker before anything was sent.
"""

import json
import sqlite3
import sys
import time
from collections.abc import Callable
from contextlib import closing

from github import Auth, Github
from github.Requester import (
    HTTPRequestsConnectionClass,
    HTTPSRequestsConnectionClass,
    Requester,
)

NOT_SENT = 3
SENDING = "release-flow-sending"
PATHS = frozenset({"/git/blobs", "/git/trees", "/git/commits", "/git/refs", "/pulls"})


class WriteRedirected(RuntimeError):
    """A write was redirected; following it would resend past the pause/deadline gates."""


def _one_shot(base: type, before_send: Callable[[], None]) -> type:
    # PyGithub reissues a POST on a same-host 301 even with retry=None. This
    # worker sends at most one request, so refuse any follow-up.
    class OneShot(base):  # type: ignore[valid-type, misc]
        def __init__(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            super().__init__(*args, **kwargs)
            send = self.adapter.send

            # PyGithub's request() only stores arguments. Requests prepares the
            # POST in getresponse(), before dispatching to this adapter.
            def checked_send(prepared, **options):  # type: ignore[no-untyped-def]
                before_send()
                return send(prepared, **options)

            self.adapter.send = checked_send

        def getresponse(self):  # type: ignore[no-untyped-def]
            response = super().getresponse()
            if 300 <= response.status < 400:
                raise WriteRedirected(f"Docs-pilot write was redirected ({response.status})")
            return response

    return OneShot


def main() -> None:
    request = json.load(sys.stdin)
    if request["path"] not in PATHS:
        raise SystemExit(f"Unsupported docs-pilot write: {request['path']}")

    sending = False

    def before_send() -> None:
        nonlocal sending
        if sending:
            raise WriteRedirected("Refusing to resend docs-pilot write")
        if time.monotonic() >= request["deadline"]:
            raise SystemExit(NOT_SENT)
        with closing(sqlite3.connect(request["backlog_uri"], uri=True)) as db:
            enabled = db.execute(
                "SELECT 1 FROM enabled WHERE repo=?", (request["repo"].casefold(),)
            ).fetchone()
        if time.monotonic() >= request["deadline"]:
            raise SystemExit(NOT_SENT)
        if enabled is None:
            raise SystemExit("Docs pilot is paused; the owner must enable it")
        sending = True
        print(SENDING, flush=True)

    Requester.injectConnectionClasses(
        _one_shot(HTTPRequestsConnectionClass, before_send),
        _one_shot(HTTPSRequestsConnectionClass, before_send),
    )
    with Github(auth=Auth.Token(request["token"]), retry=None, **request["settings"]) as client:
        _, data = client.requester.requestJsonAndCheck(
            "POST", request["url"] + request["path"], input=request["body"]
        )
        json.dump(data, sys.stdout)


if __name__ == "__main__":
    main()
