"""Course-scoped editor versions. Exercise grading stays in the Coding Lab API."""

from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi_backend.dao.notification_dao import NotificationDAO
from saarthi_backend.deps import get_current_user, get_db
from saarthi_backend.model import CodeVersion, Course, Enrollment, User
from saarthi_backend.service.sandbox import LANG_CONFIG

router = APIRouter(prefix="/product/solutions", tags=["coding versions"])
Account = Annotated[User, Depends(get_current_user)]
Db = Annotated[AsyncSession, Depends(get_db)]


class NewVersion(BaseModel):
    courseId: int = Field(gt=0, le=2147483647)
    title: str = Field(min_length=1, max_length=200)
    language: str = Field(min_length=1, max_length=32)
    code: str = Field(min_length=1, max_length=60000)
    status: Literal["draft", "submitted"]


class InstructorFeedback(BaseModel):
    comment: str = Field(min_length=1, max_length=10000)


def _response(version: CodeVersion) -> dict:
    return {
        "id": version.id, "course": version.course_id, "created": version.created_at.isoformat(),
        "data": {
            "title": version.title, "language": version.language, "code": version.code,
            "status": version.status, "feedback": version.feedback,
        },
    }


@router.post("", status_code=201)
async def save_version(body: NewVersion, user: Account, db: Db):
    if user.role != "student":
        raise HTTPException(403, "Only students can save or submit versions.")
    course = await db.get(Course, body.courseId)
    if course is None or not await db.scalar(select(Enrollment.id).where(
        Enrollment.course_id == body.courseId, Enrollment.user_id == user.id,
    )):
        raise HTTPException(403, "Join the course before saving work.")
    if not body.title.strip() or not body.code.strip() or body.language not in LANG_CONFIG:
        raise HTTPException(422, "Enter a title, code and a supported language.")
    version = CodeVersion(
        course_id=course.id, student_id=user.id, title=body.title.strip(),
        language=body.language, code=body.code, status=body.status,
    )
    db.add(version)
    await db.flush()
    identity = version.id
    if version.status == "submitted" and course.owner_id:
        await NotificationDAO.create(
            db, course.owner_id, "coding_submission", "New coding submission",
            version.title, f"/coding-submissions?course={course.id}&submission={identity}",
        )
    await db.commit()
    return {"id": identity}


@router.get("")
async def list_versions(user: Account, db: Db):
    query = select(CodeVersion)
    if user.role == "student":
        query = query.where(CodeVersion.student_id == user.id)
    elif user.role in ("teacher", "admin"):
        query = query.where(CodeVersion.status == "submitted")
        if user.role == "teacher":
            query = query.join(Course, Course.id == CodeVersion.course_id).where(Course.owner_id == user.id)
    else:
        raise HTTPException(403, "Coding versions are unavailable for this role.")
    versions = await db.scalars(query.order_by(CodeVersion.created_at.desc(), CodeVersion.id.desc()))
    return [_response(version) for version in versions]


@router.post("/{version_id}/feedback")
async def add_feedback(version_id: int, body: InstructorFeedback, user: Account, db: Db):
    if user.role not in ("teacher", "admin"):
        raise HTTPException(403, "Instructor access required.")
    version = await db.scalar(select(CodeVersion).where(CodeVersion.id == version_id).with_for_update())
    if version is None or version.status != "submitted":
        raise HTTPException(404, "Submission not found.")
    course = await db.get(Course, version.course_id)
    if user.role == "teacher" and (course is None or course.owner_id != user.id):
        raise HTTPException(403, "This submission belongs to another course.")
    comment = body.comment.strip()
    if not comment:
        raise HTTPException(422, "Enter feedback before sending.")
    version.feedback = [*version.feedback, {"comment": comment, "at": datetime.now(timezone.utc).isoformat()}]
    await NotificationDAO.create(
        db, version.student_id, "coding_feedback", "Your instructor left coding feedback",
        version.title, f"/code-lab?solution={version.id}",
    )
    response = _response(version)
    await db.commit()
    return response
