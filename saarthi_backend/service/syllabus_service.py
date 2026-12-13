"""Authoritative syllabus order, resource availability and completion."""

from dataclasses import dataclass, field
from urllib.parse import urlsplit

from fastapi import HTTPException
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi_backend.model import (
    Assignment, AssignmentSubmission, CourseSyllabus, Enrollment, Material, Quiz, QuizAttempt,
    QuizQuestion, SyllabusActivity, SyllabusCheckoff, SyllabusUnit, User, Video,
)
from saarthi_backend.schema.syllabus_schemas import SyllabusInput
from saarthi_backend.service.course_files import file_size, material_extension_allowed, resolve_upload, uploads_filename

Key = tuple[str, int]
MANUAL_KINDS = {"reading", "video"}
RESOURCE_MODELS = {"reading": Material, "video": Video, "quiz": Quiz, "assignment": Assignment}


@dataclass(frozen=True)
class Resource:
    kind: str
    resourceId: int
    title: str
    href: str | None
    external: bool = False


@dataclass
class Unit:
    record: SyllabusUnit
    activities: list[SyllabusActivity] = field(default_factory=list)


def _safe_web_url(value: str) -> str | None:
    if not value or "\\" in value or any(char.isspace() for char in value):
        return None
    try:
        url = urlsplit(value)
        if url.scheme in {"http", "https"} and url.hostname and not url.username and not url.password:
            return value
    except ValueError:
        pass
    return None


def _local_upload_exists(filename: str) -> bool:
    path = resolve_upload(filename)
    return bool(path and file_size(path))


def _link(course_id: int, kind: str, resource) -> Resource:
    href = None
    external = False
    if kind == "reading":
        url = resource.url.strip()
        filename = uploads_filename(url)
        if filename:
            if material_extension_allowed(filename) and _local_upload_exists(filename):
                href = f"/courses/{course_id}?tab=syllabus&material={resource.id}"
        elif not url.startswith("/uploads/"):
            href = _safe_web_url(url)
            external = href is not None
    elif kind == "video":
        url = (resource.embed_url or resource.url).strip()
        filename = uploads_filename(url) if not resource.embed_url else None
        if (_safe_web_url(url) or (filename and url.startswith("/uploads/"))) and (not filename or _local_upload_exists(filename)):
            href = f"/courses/{course_id}/videos/{resource.id}?from=syllabus"
    elif kind == "quiz":
        href = f"/courses/{course_id}?tab=practice&quiz={resource.id}&from=syllabus"
    elif kind == "assignment":
        href = f"/courses/{course_id}?tab=syllabus&assignment={resource.id}"
    return Resource(kind, resource.id, resource.title, href, external)


async def resources(db: AsyncSession, course_id: int, keys: set[Key] | None = None) -> dict[Key, Resource]:
    catalog = {}
    for kind, model in RESOURCE_MODELS.items():
        query = select(model).where(model.course_id == course_id)
        if keys is not None:
            ids = [identity for resource_kind, identity in keys if resource_kind == kind]
            if not ids:
                continue
            query = query.where(model.id.in_(ids))
        if kind == "quiz":
            query = query.where(select(QuizQuestion.id).where(QuizQuestion.quiz_id == Quiz.id).exists())
        rows = (await db.scalars(query.order_by(model.title, model.id))).all()
        # Checking local files can block briefly on the upload filesystem.
        links = await run_in_threadpool(lambda: [_link(course_id, kind, row) for row in rows])
        catalog.update({(link.kind, link.resourceId): link for link in links})
    return catalog


async def structure(db: AsyncSession, course_id: int) -> tuple[int, list[Unit]]:
    result = await db.execute(
        select(CourseSyllabus.version, SyllabusUnit, SyllabusActivity)
        .select_from(CourseSyllabus)
        .outerjoin(SyllabusUnit, SyllabusUnit.course_id == CourseSyllabus.course_id)
        .outerjoin(SyllabusActivity, SyllabusActivity.unit_id == SyllabusUnit.id)
        .where(CourseSyllabus.course_id == course_id)
        .order_by(SyllabusUnit.position, SyllabusUnit.id, SyllabusActivity.position, SyllabusActivity.id)
    )
    version = 0
    units: dict[int, Unit] = {}
    for version, unit, item in result:
        if unit is not None:
            if unit.id not in units:
                units[unit.id] = Unit(unit)
            if item is not None:
                units[unit.id].activities.append(item)
    return version, list(units.values())


def activity_key(item: SyllabusActivity) -> Key:
    return item.kind, item.resource_id


def _insert(db: AsyncSession, model):
    factory = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgres_insert
    return factory(model)


async def save(db: AsyncSession, course_id: int, body: SyllabusInput) -> None:
    await db.execute(_insert(db, CourseSyllabus).values(course_id=course_id).on_conflict_do_nothing())
    changed = await db.execute(update(CourseSyllabus).where(
        CourseSyllabus.course_id == course_id, CourseSyllabus.version == body.version,
    ).values(version=CourseSyllabus.version + 1))
    if changed.rowcount != 1:
        raise HTTPException(409, "Another edit was saved first. Keep a copy of your changes, then reload the latest syllabus.")

    _, saved_units = await structure(db, course_id)
    previous_units = {unit.record.id: unit.record for unit in saved_units}
    previous_links = {activity_key(item): item for unit in saved_units for item in unit.activities}
    requested_units = {unit.id for unit in body.units if unit.id is not None}
    if requested_units - previous_units.keys():
        raise HTTPException(422, "A unit in this draft does not belong to this course.")
    requested_links = {(item.kind, item.resourceId) for unit in body.units for item in unit.activities}
    available = await resources(db, course_id, requested_links)
    for key in requested_links:
        if key not in previous_links and (key not in available or not available[key].href):
            raise HTTPException(422, "An activity is unavailable or does not belong to this course. Choose an available course activity.")

    # Rewrite the small ordered link set in one transaction. Stable resource keys own completion.
    await db.execute(delete(SyllabusActivity).where(SyllabusActivity.course_id == course_id))
    for unit_id in previous_units.keys() - requested_units:
        await db.delete(previous_units[unit_id])
    for unit_position, draft in enumerate(body.units):
        unit = previous_units.get(draft.id) if draft.id is not None else SyllabusUnit(course_id=course_id)
        unit.title = draft.title
        unit.description = draft.description
        unit.position = unit_position
        db.add(unit)
        await db.flush()
        for item_position, item in enumerate(draft.activities):
            key = (item.kind, item.resourceId)
            known_title = available[key].title if key in available else previous_links[key].last_known_title
            db.add(SyllabusActivity(unit_id=unit.id, course_id=course_id, kind=item.kind,
                                    resource_id=item.resourceId, last_known_title=known_title,
                                    required=item.required, position=item_position))
    await db.commit()


async def set_checkoff(db: AsyncSession, course_id: int, user_id: int, kind: str, resource_id: int, completed: bool) -> None:
    if kind not in MANUAL_KINDS:
        raise HTTPException(422, "Quizzes and assignments complete through their submission workflows.")
    await db.execute(select(CourseSyllabus.course_id).where(CourseSyllabus.course_id == course_id).with_for_update())
    item_id = await db.scalar(select(SyllabusActivity.id).where(
        SyllabusActivity.course_id == course_id, SyllabusActivity.kind == kind, SyllabusActivity.resource_id == resource_id,
    ))
    if item_id is None:
        raise HTTPException(404, "This activity is no longer linked to the syllabus.")
    resource = (await resources(db, course_id, {(kind, resource_id)})).get((kind, resource_id))
    if resource is None or not resource.href:
        raise HTTPException(409, "This activity is unavailable. Ask your instructor to update the syllabus.")
    identity = dict(course_id=course_id, user_id=user_id, kind=kind, resource_id=resource_id)
    if completed:
        await db.execute(_insert(db, SyllabusCheckoff).values(**identity).on_conflict_do_nothing())
    else:
        await db.execute(delete(SyllabusCheckoff).filter_by(**identity))
    await db.commit()


async def _completions(db: AsyncSession, course_id: int, catalog: dict[Key, Resource], user_id: int | None = None) -> dict[int, set[Key]]:
    if not catalog:
        return {}
    learners = select(Enrollment.user_id).where(Enrollment.course_id == course_id)
    if user_id is not None:
        learners = learners.where(Enrollment.user_id == user_id)
    marks = (await db.execute(select(SyllabusCheckoff.user_id, SyllabusCheckoff.kind, SyllabusCheckoff.resource_id)
                              .where(SyllabusCheckoff.course_id == course_id, SyllabusCheckoff.user_id.in_(learners)))).all()
    completed: dict[int, set[Key]] = {}
    for learner, kind, identity in marks:
        if (kind, identity) in catalog:
            completed.setdefault(learner, set()).add((kind, identity))

    quiz_ids = [identity for kind, identity in catalog if kind == "quiz"]
    if quiz_ids:
        attempts = await db.execute(select(QuizAttempt.user_id, QuizAttempt.quiz_id).where(
            QuizAttempt.user_id.in_(learners), QuizAttempt.quiz_id.in_(quiz_ids),
            QuizAttempt.submitted_at.is_not(None), QuizAttempt.score.is_not(None),
        ).distinct())
        for learner, identity in attempts:
            completed.setdefault(learner, set()).add(("quiz", identity))

    assignment_ids = [identity for kind, identity in catalog if kind == "assignment"]
    if assignment_ids:
        # The assignment submit route has always persisted its status. Older first submissions can lack a timestamp.
        submissions = await db.execute(select(AssignmentSubmission.user_id, AssignmentSubmission.assignment_id).where(
            AssignmentSubmission.user_id.in_(learners), AssignmentSubmission.assignment_id.in_(assignment_ids),
            AssignmentSubmission.status.in_(("submitted", "graded")),
        ).distinct())
        for learner, identity in submissions:
            completed.setdefault(learner, set()).add(("assignment", identity))
    return completed


def _count(completed: int, required: int) -> dict:
    return {"completed": completed, "required": required,
            "percent": round(100 * completed / required) if required else None}


def _required_summary(activities: list[dict]) -> dict:
    required = [item for item in activities if item["required"]]
    return _count(sum(item["complete"] for item in required), len(required))


def _progress(units: list[Unit], catalog: dict[Key, Resource], completed: set[Key]) -> dict:
    path = []
    all_activities = []
    next_activity = None
    for unit in units:
        activities = []
        for item in unit.activities:
            key = activity_key(item)
            resource = catalog.get(key)
            href = resource.href if resource else None
            activity = {"kind": item.kind, "resourceId": item.resource_id, "required": item.required,
                        "title": resource.title if resource else item.last_known_title, "href": href,
                        "external": bool(resource and resource.external), "complete": bool(href and key in completed),
                        "completionMethod": "manual" if item.kind in MANUAL_KINDS else "submission"}
            activities.append(activity)
            if next_activity is None and item.required and not activity["complete"]:
                next_activity = {**activity, "unitId": unit.record.id, "unitTitle": unit.record.title}
        all_activities.extend(activities)
        path.append({"id": unit.record.id, "title": unit.record.title, "description": unit.record.description,
                     "activities": activities, "progress": _required_summary(activities)})
    return {"units": path, "progress": _required_summary(all_activities), "nextActivity": next_activity}


async def _load(db: AsyncSession, course_id: int):
    version, units = await structure(db, course_id)
    keys = {activity_key(item) for unit in units for item in unit.activities}
    return version, units, await resources(db, course_id, keys)


async def view(db: AsyncSession, course_id: int, user_id: int | None) -> dict:
    version, units, catalog = await _load(db, course_id)
    available = {key: value for key, value in catalog.items() if value.href}
    completed = (await _completions(db, course_id, available, user_id)).get(user_id, set()) if user_id is not None else set()
    return {"version": version, **_progress(units, catalog, completed)}


async def class_report(db: AsyncSession, course_id: int) -> dict:
    _, units, catalog = await _load(db, course_id)
    learners = (await db.execute(select(User.id, User.full_name).where(
        User.role == "student", select(Enrollment.id).where(
            Enrollment.course_id == course_id, Enrollment.user_id == User.id,
        ).exists(),
    ).order_by(User.full_name, User.id))).all()
    available = {key: value for key, value in catalog.items() if value.href}
    completed = await _completions(db, course_id, available)
    syllabus = _progress(units, catalog, set())
    summary = [{"id": unit["id"], "title": unit["title"], "required": unit["progress"]["required"],
                "completedStudents": 0} for unit in syllabus["units"]]
    students = []
    fully_complete = 0
    for learner, name in learners:
        path = _progress(units, catalog, completed.get(learner, set()))
        rows = []
        for unit, total in zip(path["units"], summary):
            progress = unit["progress"]
            if progress["required"] and progress["completed"] == progress["required"]:
                total["completedStudents"] += 1
            rows.append({"id": unit["id"], "title": unit["title"], "progress": progress,
                         "remaining": [item["title"] for item in unit["activities"] if item["required"] and not item["complete"]]})
        progress = path["progress"]
        fully_complete += bool(progress["required"] and progress["completed"] == progress["required"])
        students.append({"id": learner, "name": name, "progress": progress, "units": rows})
    return {"enrolled": len(learners), "required": syllabus["progress"]["required"],
            "fullyComplete": fully_complete, "units": summary, "students": students}
