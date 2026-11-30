"""Course-scoped syllabus, checkoffs and class coverage report."""

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi_backend.deps import get_current_user, get_db
from saarthi_backend.model import User
from saarthi_backend.service.access_scope import allowed_course_ids
from saarthi_backend.service.course_service import get_course
from saarthi_backend.schema.syllabus_schemas import ActivityKind, SyllabusCheckoffInput, SyllabusInput
from saarthi_backend.service import syllabus_service

router = APIRouter(prefix="/courses/{course_id}/syllabus/coverage", tags=["syllabus"])
UserDep = Annotated[User, Depends(get_current_user)]
DbDep = Annotated[AsyncSession, Depends(get_db)]
Id = Annotated[int, Path(ge=1, le=2147483647)]


async def course_access(db: AsyncSession, user: User, course_id: int, *, writing: bool = False) -> None:
    course = await get_course(db, course_id)
    if course is None:
        raise HTTPException(404, "Course not found.")
    if writing:
        if user.role != "admin" and not (user.role == "teacher" and course.owner_id == user.id):
            raise HTTPException(403, "Only the course instructor may manage the learning plan.")
    else:
        course_ids = await allowed_course_ids(db, user)
        if course_ids is not None and course_id not in course_ids:
            raise HTTPException(403, "Join this course to view its learning plan.")


@router.get("")
async def get_syllabus(course_id: Id, user: UserDep, db: DbDep):
    await course_access(db, user, course_id)
    return await syllabus_service.view(db, course_id, user.id if user.role == "student" else None)


@router.get("/activities")
async def list_available_activities(course_id: Id, user: UserDep, db: DbDep):
    await course_access(db, user, course_id, writing=True)
    catalog = await syllabus_service.resources(db, course_id)
    return [asdict(resource) for resource in catalog.values() if resource.href]


@router.put("")
async def save_syllabus(course_id: Id, body: SyllabusInput, user: UserDep, db: DbDep):
    await course_access(db, user, course_id, writing=True)
    await syllabus_service.save(db, course_id, body)
    return await syllabus_service.view(db, course_id, None)


@router.put("/completion/{kind}/{resource_id}")
async def set_completion(course_id: Id, kind: ActivityKind, resource_id: Id,
                         body: SyllabusCheckoffInput, user: UserDep, db: DbDep):
    if user.role != "student":
        raise HTTPException(403, "Only students can mark their own activities complete.")
    await course_access(db, user, course_id)
    await syllabus_service.set_checkoff(db, course_id, user.id, kind, resource_id, body.completed)
    return await syllabus_service.view(db, course_id, user.id)


@router.get("/report")
async def get_class_report(course_id: Id, user: UserDep, db: DbDep):
    await course_access(db, user, course_id, writing=True)
    return await syllabus_service.class_report(db, course_id)
