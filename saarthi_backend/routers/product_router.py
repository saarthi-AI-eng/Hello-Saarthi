"""Admin-only benchmark evidence, aggregate answer feedback and telemetry."""

from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi_backend.deps import get_current_user, get_db
from saarthi_backend.model import AnswerReview, ChatMessage, EvaluationRun, User
from saarthi_backend.schema.evaluation_schemas import Adjudication, Review, Run
from saarthi_backend.service import answer_telemetry
from saarthi_backend.service.evaluation_service import evaluation_metrics
from src.telemetry.traces import hash_user
from src.utils import budget

router = APIRouter(prefix="/product", tags=["platform analytics"])
Db = Annotated[AsyncSession, Depends(get_db)]


async def require_admin(user: Annotated[User, Depends(get_current_user)]) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Platform analytics requires Admin access.")
    return user


Admin = Annotated[User, Depends(require_admin)]


@router.get("/evaluations")
async def evaluations(user: Admin, db: Db):
    runs = await db.scalars(select(EvaluationRun).order_by(EvaluationRun.created_at.desc(), EvaluationRun.id.desc()))
    output = []
    for run in runs:
        data = deepcopy(run.data)
        metrics = evaluation_metrics(data)
        for case in data.get("cases", []):
            case["reviews"] = {
                key if key == str(user.id) else f"rater-{hash_user(key)}": verdict
                for key, verdict in case.get("reviews", {}).items()
            }
            for history in ("reviewHistory", "adjudicationHistory"):
                for entry in case.get(history, []):
                    entry["reviewer"] = f"rater-{hash_user(entry['reviewer'])}"
            if case.get("adjudication"):
                reviewer = case["adjudication"]["reviewer"]
                case["adjudication"]["reviewer"] = f"rater-{hash_user(reviewer)}"
        output.append({"id": run.id, "created": run.created_at.isoformat(), "data": data, "metrics": metrics})
    return output


@router.post("/evaluations", status_code=201)
async def create_evaluation(body: Run, user: Admin, db: Db):
    run = EvaluationRun(created_by=user.id, data=body.model_dump())
    db.add(run)
    await db.flush()
    identity = run.id
    await db.commit()
    return {"id": identity}


async def _writable_case(db: AsyncSession, run_id: int, case_id: str):
    run = await db.scalar(select(EvaluationRun).where(EvaluationRun.id == run_id).with_for_update())
    if run is None:
        raise HTTPException(404, "Evaluation run not found.")
    data = deepcopy(run.data)
    case = next((row for row in data["cases"] if row["id"] == case_id), None)
    if case is None:
        raise HTTPException(404, "Case not found.")
    if case.get("adjudication"):
        raise HTTPException(409, "Adjudicated answers are locked.")
    return run, data, case


@router.post("/evaluations/{run_id}/cases/{case_id}/review")
async def review_case(run_id: int, case_id: str, body: Review, user: Admin, db: Db):
    run, data, case = await _writable_case(db, run_id, case_id)
    reviewer = str(user.id)
    case.setdefault("reviews", {})[reviewer] = body.verdict
    case.setdefault("reviewHistory", []).append({
        "reviewer": reviewer, "verdict": body.verdict, "at": datetime.now(timezone.utc).isoformat(),
    })
    run.data = data
    await db.commit()
    return {"saved": True}


@router.post("/evaluations/{run_id}/cases/{case_id}/adjudicate")
async def adjudicate(run_id: int, case_id: str, body: Adjudication, user: Admin, db: Db):
    run, data, case = await _writable_case(db, run_id, case_id)
    votes = case.get("reviews", {})
    if len(votes) < 2 or len(set(votes.values())) < 2:
        raise HTTPException(409, "Two disagreeing independent reviews are required.")
    if str(user.id) in votes:
        raise HTTPException(409, "The adjudicator must be independent of the raters.")
    entry = {**body.model_dump(), "reviewer": str(user.id), "at": datetime.now(timezone.utc).isoformat()}
    case["adjudication"] = entry
    case.setdefault("adjudicationHistory", []).append(dict(entry))
    run.data = data
    await db.commit()
    return {"saved": True}


def _bounds(start: str, end: str):
    try:
        first = date.fromisoformat(start) if start else None
        last = date.fromisoformat(end) if end else None
        if first is not None and last is not None and first > last:
            raise ValueError()
        lower = datetime.combine(first, time.min, tzinfo=timezone.utc) if first is not None else None
        upper = datetime.combine(last + timedelta(days=1), time.min, tzinfo=timezone.utc) if last and last < date.max else None
        return lower, upper
    except ValueError as error:
        raise HTTPException(422, "Supply a valid start and end date.") from error


def _between(column, lower, upper):
    conditions = []
    if lower is not None:
        conditions.append(column >= lower)
    if upper is not None:
        conditions.append(column < upper)
    return conditions


@router.get("/feedback-summary")
async def feedback_summary(_user: Admin, db: Db, start: str = "", end: str = ""):
    lower, upper = _bounds(start, end)
    rated_at = func.coalesce(ChatMessage.first_rated_at, ChatMessage.created_at)
    dated = func.timezone("UTC", rated_at) if db.get_bind().dialect.name == "postgresql" else rated_at
    day = func.date(dated)
    rows = await db.execute(select(day, ChatMessage.rating, func.count()).where(
        ChatMessage.role == "assistant", ChatMessage.rating.in_(("up", "down")),
        *_between(rated_at, lower, upper),
    ).group_by(day, ChatMessage.rating).order_by(day))
    daily = {}
    for day_key, rating, count in rows:
        key = str(day_key)
        entry = daily.setdefault(key, {"date": key, "helpful": 0, "notHelpful": 0})
        entry["helpful" if rating == "up" else "notHelpful"] = count
    helpful = sum(row["helpful"] for row in daily.values())
    total = helpful + sum(row["notHelpful"] for row in daily.values())
    annotations = await db.scalar(select(func.count(AnswerReview.id)).where(
        AnswerReview.status == "corrected", AnswerReview.corrected_at.is_not(None),
        *_between(AnswerReview.corrected_at, lower, upper),
    ))
    return {
        "start": start, "end": end, "sampleSize": total,
        "helpfulRate": helpful / total if total else None, "annotations": annotations, "daily": list(daily.values()),
        "definition": "Latest rating per answer grouped by first rating date in UTC. Older ratings use the answer date.",
    }


@router.get("/operations")
def operations(_user: Admin):
    usage = budget.summary()
    # The upstream usage file also contains per-user totals. Return only the tier aggregates.
    return {**answer_telemetry.summary(), "usageToday": {key: usage[key] for key in ("tier1", "tier2") if key in usage}}
