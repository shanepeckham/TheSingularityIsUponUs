"""Read-only baseline for the internal documentation pilot."""

from datetime import datetime, timezone
from statistics import median

from github import GithubException

from .pilot import LANE, DocsPilot, PilotError


def _first_ci(pilot: DocsPilot, sha: str, branch: str) -> bool | None:
    try:
        workflow = pilot.repo.get_workflow("locked-preflight.yml")
        runs = list(workflow.get_runs(head_sha=sha, branch=branch, event="pull_request"))
        if not runs:
            return None
        first = min(runs, key=lambda run: (run.created_at, run.id))
        _, attempt = pilot.repo.requester.requestJsonAndCheck("GET", f"{first.url}/attempts/1")
    except GithubException as error:
        if error.status == 404:
            return None
        raise
    result = attempt.get("conclusion")
    if attempt.get("status") != "completed" or not isinstance(result, str) or not result:
        return None
    return result == "success"


def collect_baseline(pilot: DocsPilot) -> dict[str, object]:
    """Report GitHub evidence with explicit unknowns and metric sample sizes."""
    items = pilot.backlog.list(pilot.repo.full_name, LANE)
    waits: list[float] = []
    first_passes: list[bool] = []
    rework: list[bool] = []
    costs: list[float] = []
    accepted = 0
    published = 0
    rows = []
    for item in items:
        with pilot._exclusive():
            snapshot = pilot.ledger(item).restore()
        if (
            item.premium_requests is not None
            and not snapshot.usage_unknown
            and not snapshot.pending_reservations
        ):
            costs.append(item.premium_requests + snapshot.premium_requests)

        number = int(snapshot.pull_request_ids[0]) if snapshot.pull_request_ids else None
        wait = None
        first_pass = None
        revised = None
        merged = None
        if number is not None:
            sha = snapshot.checkpoints.get("candidate_sha")
            if not sha:
                raise PilotError(f"Run {item.run_id} has a PR but no original candidate SHA")
            pr = pilot.repo.get_pull(number)
            published += 1
            merged = pr.merged_at is not None
            accepted += merged
            reviews = [
                review
                for review in pr.get_reviews()
                if review.submitted_at is not None
                and review.submitted_at >= pr.created_at
                and review.user is not None
                and review.user.type == "User"
                and review.user.login.casefold() != pr.user.login.casefold()
            ]
            if reviews:
                first_review = min(review.submitted_at for review in reviews)
                wait = (first_review - pr.created_at).total_seconds() / 3600
                waits.append(wait)
            first_pass = _first_ci(pilot, sha, f"release-flow/docs-{item.run_id}")
            if first_pass is not None:
                first_passes.append(first_pass)
            if pr.head.sha != sha or any(review.state == "CHANGES_REQUESTED" for review in reviews):
                revised = True
            elif pr.state == "closed":
                revised = False
            if revised is not None:
                rework.append(revised)
        rows.append(
            {
                "task_ref": item.task_ref,
                "run_id": item.run_id,
                "pull_request": number,
                "merged": merged,
                "review_wait_hours": wait,
                "first_pass_ci": first_pass,
                "rework": revised,
                "authoring_premium_requests": item.premium_requests,
            }
        )

    return {
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "queued_runs": len(items),
        "published_prs": published,
        "accepted_prs": accepted,
        "median_review_wait_hours": median(waits) if waits else None,
        "review_wait_sample": len(waits),
        "first_pass_ci_rate": sum(first_passes) / len(first_passes) if first_passes else None,
        "first_pass_ci_sample": len(first_passes),
        "rework_rate": sum(rework) / len(rework) if rework else None,
        "rework_sample": len(rework),
        "premium_requests_per_accepted_pr": (
            sum(costs) / accepted if accepted and len(costs) == len(items) else None
        ),
        "premium_requests_known_runs": len(costs),
        "runs": rows,
    }
