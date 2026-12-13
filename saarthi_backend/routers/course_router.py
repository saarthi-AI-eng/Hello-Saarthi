"""Courses, enrollments, assignments, materials, stream, file upload (under /api/courses)."""

import json
import mimetypes
import uuid
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote

from typing import Annotated

from fastapi import APIRouter, Depends, File, UploadFile, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse, JSONResponse, Response
from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi_backend.deps import get_current_user, get_db, get_pagination
from saarthi_backend.model import Assignment, Bookmark, CodeProblem, Course, CourseModule, Material, Quiz, User, Video
from saarthi_backend.model.course_model import MaterialAnnotation, ModulePrerequisite
from saarthi_backend.schema.course_schemas import (
    AssignmentCreate,
    AssignmentResponse,
    AssignmentSubmitRequest,
    GradeRequest,
    SubmissionResponse,
    AssignmentUpdate,
    BookmarkCreate,
    BookmarkResponse,
    ModuleCreate,
    ModuleOrderUpdate,
    ModuleResponse,
    ModuleUpdate,
    CourseArchiveUpdate,
    CourseCreate,
    CourseUpdate,
    CoursePersonResponse,
    CourseResponse,
    EnrollmentResponse,
    EnrollmentWithCourseResponse,
    InviteListItem,
    MyInviteItem,
    InviteRequest,
    InviteResponse,
    JoinRequest,
    JoinResponse,
    MaterialCreate,
    MaterialAnnotationCreate,
    MaterialAnnotationResponse,
    MaterialResponse,
    MaterialUpdate,
    SearchItem,
    SearchResponse,
    StreamCommentCreate,
    StreamCommentResponse,
    StreamItemCreate,
    StreamItemResponse,
    StreamItemUpdate,
)
from saarthi_backend.schema.common_schemas import PaginatedResponse, PaginationParams
from saarthi_backend.dao.course_dao import AssignmentSubmissionDAO, ClassroomInviteDAO, StreamCommentDAO, list_course_people
from saarthi_backend.dao.notification_dao import NotificationDAO
from saarthi_backend.dao.user_dao import UserDAO
from saarthi_backend.service import course_service
from saarthi_backend.utils.exceptions import ForbiddenError, NotFoundError, ValidationError
from saarthi_backend.utils.logging import get_logger
from saarthi_backend.service.indexing_service import (
    delete_material_from_index,
    get_material_index_status,
    index_material_background,
    is_indexable,
)

router = APIRouter(prefix="/courses", tags=["courses"])
logger = get_logger(__name__)

# File upload for assignment attachments (no separate upload router; one router per DAO)
_UPLOAD_DIR = Path(__file__).resolve().parent.parent.parent / "uploads"
_MAX_UPLOAD_MB = 20  # matches the frontend dropzone and the teacher assistant

# Strict allowlist for course material file types (serve + upload)
_ALLOWED_MATERIAL_EXTENSIONS = frozenset({
    ".pdf", ".doc", ".docx", ".ppt", ".pptx", ".txt", ".jpg", ".jpeg", ".png", ".gif", ".webp",
    # Solved exercises and code (WBS content types C and D).
    ".xls", ".xlsx", ".csv", ".m", ".py", ".ipynb",
})
_CHUNK_SIZE = 64 * 1024  # 64 KB for streaming


def _course_to_response(c):
    archived_at = c.archived_at
    if archived_at is not None and archived_at.tzinfo is None:
        archived_at = archived_at.replace(tzinfo=timezone.utc)
    return CourseResponse(
        id=str(c.id),
        title=c.title,
        code=c.code,
        instructor=c.instructor,
        description=c.description,
        thumbnailEmoji=c.thumbnail_emoji,
        color=c.color,
        archivedAt=archived_at.isoformat() if archived_at else None,
        syllabusName=c.syllabus_name,
    )


def _assignment_to_response(a, submission=None):
    return AssignmentResponse(
        status=submission.status if submission else "pending",
        grade=submission.grade if submission else None,
        id=str(a.id),
        courseId=str(a.course_id),
        title=a.title,
        description=a.description,
        dueDate=a.due_date,
        points=a.points,
        topic=a.topic,
        attachments=a.attachments,
        hardDeadline=bool(a.hard_deadline),
        createdAt=a.created_at.isoformat() if a.created_at else "",
        submittedAt=submission.submitted_at.isoformat() if submission and submission.submitted_at else None,
        attachmentUrl=submission.attachment_url if submission else None,
    )


def _due_at(due_date: str) -> datetime | None:
    """Due moment of an assignment. Newer dues are ISO with time zone; older date-only
    dues count until the end of that day (UTC, so never stricter than the student's day)."""
    try:
        if len(due_date) == 10:
            return datetime.fromisoformat(due_date + "T23:59:59+00:00")
        due = datetime.fromisoformat(due_date.replace("Z", "+00:00"))
        return due if due.tzinfo else due.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _require_future_due(due_date: str) -> None:
    """A due date being set must be a valid date that is not in the past (1 minute of slack for clock skew)."""
    due = _due_at(due_date)
    if due is None:
        raise ValidationError("Invalid due date.", details=None)
    if due < datetime.now(timezone.utc) - timedelta(minutes=1):
        raise ValidationError("The due date cannot be in the past.", details=None)


_MAX_ASSIGNMENT_ATTACHMENTS = 20


def _clean_attachments(raw: str | None) -> str | None:
    """Teacher's assignment attachments: a JSON list of {name, url}. A url is either an uploaded file
    ("/uploads/<file>") or an http(s) link, so no javascript: or data: URL reaches students' browsers.
    Returns the normalised JSON (None for an empty list)."""
    if raw is None:
        return None
    raw = raw.strip()
    if not raw:
        return ""
    try:
        items = json.loads(raw)
    except ValueError:
        raise ValidationError("Attachments must be a JSON list.", details=None)
    if not isinstance(items, list):
        raise ValidationError("Attachments must be a JSON list.", details=None)
    if len(items) > _MAX_ASSIGNMENT_ATTACHMENTS:
        raise ValidationError(f"At most {_MAX_ASSIGNMENT_ATTACHMENTS} attachments.", details=None)
    clean = []
    for it in items:
        if not isinstance(it, dict):
            raise ValidationError("Each attachment needs a name and a url.", details=None)
        url = str(it.get("url") or "").strip()
        name = str(it.get("name") or "").strip()[:200] or url[:200]
        is_upload = url.startswith("/uploads/") and ".." not in url
        is_link = url.lower().startswith(("http://", "https://")) and len(url) <= 2000
        if not (is_upload or is_link):
            raise ValidationError("An attachment must be an uploaded file or an http(s) link.", details=None)
        clean.append({"name": name, "url": url})
    return json.dumps(clean) if clean else ""


def _closed_for_submissions(assignment) -> bool:
    due = _due_at(assignment.due_date)
    return bool(assignment.hard_deadline) and due is not None and datetime.now(timezone.utc) > due


# Files in a submission are stored as a JSON list in the 512-character attachment_url column.
_MAX_SUBMISSION_FILES_CHARS = 512


def _uploads_filename_from_url(url: str) -> str | None:
    """Extract a safe uploads basename from material URL."""
    if not url or "/uploads/" not in url:
        return None
    parts = url.split("/uploads/", 1)
    if len(parts) != 2 or not parts[1].strip():
        return None
    name = parts[1].split("?")[0].strip()
    if not name or ".." in name:
        return None
    if name.startswith(("/", "\\")):
        return None
    if "/" in name or "\\" in name:
        return None
    return name


def _material_file_extension_allowed(filename: str) -> bool:
    """True if filename has an extension in the allowlist (case-insensitive)."""
    if not filename:
        return False
    ext = Path(filename).suffix.lower()
    return ext in _ALLOWED_MATERIAL_EXTENSIONS


def _material_to_response(m):
    # For local /uploads files, expose the authenticated file route so access control isn't bypassed.
    if _uploads_filename_from_url(m.url or ""):
        download_url = f"/courses/{m.course_id}/materials/{m.id}/file"
    else:
        download_url = m.url or ""
    return MaterialResponse(
        id=str(m.id),
        courseId=str(m.course_id),
        title=m.title,
        description=m.description,
        type=m.type,
        url=download_url,
        topic=m.topic,
        createdAt=m.created_at.isoformat() if m.created_at else "",
    )


def _stream_to_response(s):
    return StreamItemResponse(
        resourceId=str(s.resource_id) if s.resource_id is not None else None,
        id=str(s.id),
        courseId=str(s.course_id),
        type=s.type,
        title=s.title,
        description=s.description,
        author=s.author,
        createdAt=s.created_at.isoformat() if s.created_at else "",
    )


# ----- Search (no dedicated search_router; under course domain) -----
@router.get("/search", response_model=SearchResponse)
async def search(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    pagination: Annotated[PaginationParams, Depends(get_pagination)],
    q: str = "",
):
    """Search courses, materials, videos. GET /api/courses/search?q=..."""
    from saarthi_backend.service.access_scope import allowed_course_ids

    courses, materials, videos, total_courses, total_materials, total_videos = await course_service.search(
        db, q, limit_per_type=pagination.limit, offset_per_type=pagination.offset,
        allowed_courses=await allowed_course_ids(db, user),
    )
    return SearchResponse(
        limit=pagination.limit,
        offset=pagination.offset,
        courses=[
            SearchItem(type="course", id=str(c.id), title=c.title, subtitle=c.code, link=f"/courses/{c.id}")
            for c in courses
        ],
        materials=[
            SearchItem(
                type="material",
                id=str(m.id),
                title=m.title,
                subtitle=m.type or "",
                courseId=str(m.course_id),
                link=(
                    f"/courses/{m.course_id}/materials/{m.id}/file"
                    if _uploads_filename_from_url(m.url or "")
                    else (m.url or "")
                ),
            )
            for m in materials
        ],
        videos=[
            SearchItem(type="video", id=str(v.id), title=v.title, subtitle=f"{v.duration_seconds}s",
                       courseId=str(v.course_id) if v.course_id else None,
                       link=f"/courses/{v.course_id}/videos/{v.id}" if v.course_id else f"/videos/{v.id}")
            for v in videos
        ],
        totalCourses=total_courses,
        totalMaterials=total_materials,
        totalVideos=total_videos,
    )


# ----- Courses -----
@router.get("", response_model=PaginatedResponse[CourseResponse])
async def list_courses(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    pagination: Annotated[PaginationParams, Depends(get_pagination)],
    archived: bool | None = None,
):
    """List courses. Admins see all; teachers see only their own courses; students see only enrolled courses."""
    if user.role == "admin":
        courses, total = await course_service.list_courses(db, limit=pagination.limit, offset=pagination.offset, archived=archived)
    elif user.role == "teacher":
        courses, total = await course_service.list_owned_courses(db, owner_id=user.id, limit=pagination.limit, offset=pagination.offset, archived=archived)
    else:
        courses, total = await course_service.list_enrolled_courses(db, user.id, limit=pagination.limit, offset=pagination.offset, archived=archived)
    return PaginatedResponse(
        items=[_course_to_response(c) for c in courses],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/my/invites", response_model=list[MyInviteItem])
async def my_invites(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Pending email invites for the current user, shown as cards on the Courses page."""
    out = []
    seen_courses: set[int] = set()
    for invite in await ClassroomInviteDAO.list_pending_for_email(db, user.email):
        # Newest first: if the teacher invited twice, show the course once.
        if invite.course_id in seen_courses:
            continue
        seen_courses.add(invite.course_id)
        if await course_service.get_enrollment(db, user.id, invite.course_id):
            continue  # already joined another way (class code)
        course = await course_service.get_course(db, invite.course_id)
        if not course or course.archived_at:
            continue
        out.append(
            MyInviteItem(
                id=str(invite.id),
                inviteCode=invite.invite_code,
                courseId=str(course.id),
                courseTitle=course.title,
                courseCode=course.code,
                instructor=course.instructor,
                thumbnailEmoji=course.thumbnail_emoji,
                expiresAt=invite.expires_at.isoformat(),
            )
        )
    return out


@router.get("/my/bookmarks", response_model=list[BookmarkResponse])
async def list_my_bookmarks(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    course_id: int | None = None,
):
    """The signed-in user's bookmarks, newest first, optionally for one course."""
    stmt = select(Bookmark).where(Bookmark.user_id == user.id)
    if course_id is not None:
        stmt = stmt.where(Bookmark.course_id == course_id)
    rows = (await db.execute(stmt.order_by(Bookmark.created_at.desc()))).scalars().all()
    return [_bookmark_to_response(b) for b in rows]


@router.post("/invites/{invite_id}/decline", status_code=204)
async def decline_invite(
    invite_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Reject an email invite addressed to the current user. The invite is removed."""
    invite = await ClassroomInviteDAO.get_by_id(db, invite_id)
    if not invite or invite.email != user.email.lower().strip():
        raise NotFoundError("Invite not found.", details=None)
    await ClassroomInviteDAO.delete(db, invite)
    await db.commit()


@router.get("/my/enrollments", response_model=PaginatedResponse[EnrollmentWithCourseResponse])
async def my_enrollments(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    pagination: Annotated[PaginationParams, Depends(get_pagination)],
):
    """List current user's enrollments with course details (paginated)."""
    enrollments, total = await course_service.list_my_enrollments(
        db, user.id, limit=pagination.limit, offset=pagination.offset
    )
    out = []
    for e in enrollments:
        course = await course_service.get_course(db, e.course_id)
        if not course:
            continue
        out.append(
            EnrollmentWithCourseResponse(
                id=str(e.id),
                courseId=str(e.course_id),
                progressPercent=e.progress_percent,
                lastAccessedAt=e.last_accessed_at.isoformat() if e.last_accessed_at else None,
                course=_course_to_response(course),
            )
        )
    return PaginatedResponse(
        items=out,
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.get("/{course_id}", response_model=CourseResponse)
async def get_course(
    course_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get course by id. Teachers can only access their own courses; admins see all; students need enrollment."""
    course = await course_service.get_course(db, course_id)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    if user.role == "teacher" and course.owner_id != user.id:
        raise ForbiddenError("You can only access courses you created.", details=None)
    if user.role == "student":
        enrollment = await course_service.get_enrollment(db, user.id, course_id)
        if not enrollment:
            raise ForbiddenError("You must be enrolled in this course to view it.", details=None)
    return _course_to_response(course)


@router.get("/{course_id}/people", response_model=PaginatedResponse[CoursePersonResponse])
async def list_course_people_route(
    course_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    pagination: Annotated[PaginationParams, Depends(get_pagination)],
):
    """List people enrolled in the course (paginated)."""
    course = await course_service.get_course(db, course_id)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    pairs, total = await course_service.list_course_people_paginated(
        db, course_id, limit=pagination.limit, offset=pagination.offset
    )
    return PaginatedResponse(
        items=[
            CoursePersonResponse(
                userId=str(u.id),
                fullName=u.full_name or "",
                progressPercent=e.progress_percent,
            )
            for e, u in pairs
        ],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("", response_model=CourseResponse, status_code=status.HTTP_201_CREATED)
async def create_course(
    body: CourseCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create course (admin/teacher)."""
    if user.role not in ("admin", "teacher"):
        raise ValidationError("Forbidden.", details=None)
    course = await course_service.create_course(
        db,
        title=body.title,
        code=body.code,
        instructor=body.instructor,
        description=body.description,
        thumbnail_emoji=body.thumbnailEmoji,
        color=body.color,
        owner_id=user.id,
    )
    await db.commit()
    return _course_to_response(course)


@router.patch("/{course_id}", response_model=CourseResponse)
async def update_course(
    course_id: int,
    body: CourseUpdate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update course details (its teacher or an admin)."""
    await _owned_course(db, user, course_id)
    course = await course_service.update_course(
        db,
        course_id,
        title=body.title,
        code=body.code,
        instructor=body.instructor,
        description=body.description,
        thumbnail_emoji=body.thumbnailEmoji,
        color=body.color,
    )
    await db.commit()
    return _course_to_response(course)


@router.put("/{course_id}/archive", response_model=CourseResponse)
async def set_course_archive(
    course_id: int, body: CourseArchiveUpdate,
    user: Annotated[User, Depends(get_current_user)], db: Annotated[AsyncSession, Depends(get_db)],
):
    course = await _owned_course(db, user, course_id, lock=True)
    if body.archived and not course.archived_at:
        course.archived_at = datetime.now(timezone.utc)
    elif not body.archived:
        course.archived_at = None
    response = _course_to_response(course)
    await db.commit()
    return response


@router.put("/{course_id}/syllabus", response_model=CourseResponse)
async def upload_syllabus(
    course_id: int, file: Annotated[UploadFile, File()],
    user: Annotated[User, Depends(get_current_user)], db: Annotated[AsyncSession, Depends(get_db)],
):
    await _owned_course(db, user, course_id)
    filename = Path((file.filename or "").replace("\\", "/")).name
    if Path(filename).suffix.lower() != ".pdf" or len(filename) > 255:
        raise ValidationError("Choose a syllabus PDF with a file name of 255 characters or fewer.", details=None)
    size_limit = _MAX_UPLOAD_MB * 1024 * 1024
    content = await file.read(size_limit + 1)
    if len(content) > size_limit:
        raise ValidationError(f"Syllabus PDFs can be up to {_MAX_UPLOAD_MB} MB.", details=None)
    if not content.startswith(b"%PDF-"):
        raise ValidationError("The syllabus file must be a PDF.", details=None)
    course = await _owned_course(db, user, course_id, lock=True)
    course.syllabus_name = filename
    course.syllabus_pdf = content
    response = _course_to_response(course)
    await db.commit()
    return response


@router.get("/{course_id}/syllabus")
async def download_syllabus(
    course_id: int, user: Annotated[User, Depends(get_current_user)], db: Annotated[AsyncSession, Depends(get_db)],
):
    await _course_for_member(db, user, course_id)
    syllabus = (await db.execute(select(Course.syllabus_name, Course.syllabus_pdf).where(Course.id == course_id))).one_or_none()
    if syllabus is None or not syllabus.syllabus_pdf or not syllabus.syllabus_name:
        raise NotFoundError("No syllabus has been uploaded.", details=None)
    return Response(syllabus.syllabus_pdf, media_type="application/pdf", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(syllabus.syllabus_name, safe='')}",
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    })


@router.delete("/{course_id}", status_code=204)
async def delete_course(
    course_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete course (its teacher or an admin). Cascades to related course data."""
    await _owned_course(db, user, course_id)
    await course_service.delete_course(db, course_id)
    await db.commit()


# ----- Enrollments -----
@router.post("/{course_id}/enroll", response_model=EnrollmentResponse, status_code=status.HTTP_201_CREATED)
async def enroll(
    course_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Enroll in a course. Students must use an invite code (POST /courses/join). Teachers/admins can enroll directly."""
    if user.role == "student":
        raise ForbiddenError(
            "Students must join a course via an invite link. Ask your teacher for an invite.",
            details=None,
        )
    course = await course_service.get_course(db, course_id, lock=True)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    existing = await course_service.get_enrollment(db, user.id, course_id)
    if existing:
        return EnrollmentResponse(
            id=str(existing.id),
            courseId=str(existing.course_id),
            progressPercent=existing.progress_percent,
            lastAccessedAt=existing.last_accessed_at.isoformat() if existing.last_accessed_at else None,
        )
    if course.archived_at:
        raise ValidationError("This course is archived and closed to new enrollments.", details=None)
    enrollment = await course_service.enroll(db, user.id, course_id)
    await db.commit()
    return EnrollmentResponse(
        id=str(enrollment.id),
        courseId=str(enrollment.course_id),
        progressPercent=enrollment.progress_percent,
        lastAccessedAt=enrollment.last_accessed_at.isoformat() if enrollment.last_accessed_at else None,
    )


# ----- Classroom invites -----
@router.post("/{course_id}/invite", response_model=InviteResponse, status_code=status.HTTP_201_CREATED)
async def invite_student(
    course_id: int,
    body: InviteRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Send an invite for a student to join this course (teacher/admin only)."""
    if user.role not in ("admin", "teacher"):
        raise ForbiddenError("Only teachers and admins can send invites.", details=None)
    course = await course_service.get_course(db, course_id, lock=True)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    if user.role != "admin" and course.owner_id != user.id:
        raise ForbiddenError("You can only manage invites for your own courses.", details=None)
    if course.archived_at:
        raise ValidationError("Restore the course before sending invitations.", details=None)
    invite = await course_service.create_invite(
        db, course_id=course_id, invited_by=user.id, email=body.email
    )
    await db.commit()

    # Send invite email after commit — fire-and-forget, never blocks the response
    if body.email != "*":
        import asyncio
        from saarthi_backend.utils.email import send_invite_email
        asyncio.create_task(
            send_invite_email(
                to_email=invite.email,
                inviter_name=user.full_name or "Your teacher",
                course_title=course.title,
                invite_code=invite.invite_code,
            )
        )

    return InviteResponse(
        inviteCode=invite.invite_code,
        email=invite.email,
        courseId=str(invite.course_id),
        expiresAt=invite.expires_at.isoformat(),
        inviteLink=f"/join?code={invite.invite_code}",
    )


@router.get("/{course_id}/invites", response_model=list[InviteListItem])
async def list_invites(
    course_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List all invites for this course (teacher/admin only)."""
    if user.role not in ("admin", "teacher"):
        raise ForbiddenError("Only teachers and admins can view invites.", details=None)
    course = await course_service.get_course(db, course_id)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    if user.role != "admin" and course.owner_id != user.id:
        raise ForbiddenError("You can only manage invites for your own courses.", details=None)
    invites = await course_service.list_course_invites(db, course_id)
    return [
        InviteListItem(
            id=str(i.id),
            email=i.email,
            inviteCode=i.invite_code,
            accepted=i.accepted,
            expiresAt=i.expires_at.isoformat(),
            createdAt=i.created_at.isoformat() if i.created_at else "",
        )
        for i in invites
    ]


@router.post("/join", response_model=JoinResponse, status_code=status.HTTP_200_OK)
async def join_course(
    body: JoinRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Join a course using an invite code (students)."""
    result = await course_service.join_by_invite_code(
        db, user_id=user.id, user_email=user.email, invite_code=body.inviteCode
    )
    if result is None:
        # Students often type the course code (e.g. "DS101") instead of the class code.
        from sqlalchemy import func, select
        from saarthi_backend.model import Course
        code = (body.inviteCode or "").strip()
        is_course_code = (await db.execute(
            select(func.count()).select_from(Course).where(func.lower(Course.code) == code.lower())
        )).scalar()
        if is_course_code:
            raise ValidationError(
                f'"{code}" is the course code, not a join code. Ask your teacher for the class code '
                "(People → Invite Students → Create class code).",
                details=None,
            )
        raise ValidationError(
            "Invalid or expired invite code. Ask your teacher for a new link.",
            details=None,
        )
    _, course = result
    await db.commit()
    return JoinResponse(
        courseId=str(course.id),
        courseTitle=course.title,
        message=f"You have successfully joined {course.title}!",
    )


# ----- Assignments -----
@router.get("/{course_id}/assignments", response_model=PaginatedResponse[AssignmentResponse])
async def list_assignments(
    course_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    pagination: Annotated[PaginationParams, Depends(get_pagination)],
):
    """List assignments for a course (paginated). Members only; students also get their own submission status."""
    await _course_for_member(db, user, course_id)
    assignments, total = await course_service.list_assignments(
        db, course_id, limit=pagination.limit, offset=pagination.offset
    )
    subs = {}
    if user.role == "student":
        for a in assignments:
            subs[a.id] = await course_service.get_submission(db, user.id, a.id)
    return PaginatedResponse(
        items=[_assignment_to_response(a, subs.get(a.id)) for a in assignments],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/{course_id}/assignments", response_model=AssignmentResponse, status_code=status.HTTP_201_CREATED)
async def create_assignment(
    course_id: int,
    body: AssignmentCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create assignment (the course's teacher or admin)."""
    course = await course_service.get_course(db, course_id)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    _require_course_owner(user, course)
    _require_future_due(body.dueDate)
    a = await course_service.create_assignment(
        db,
        course_id=course_id,
        title=body.title,
        due_date=body.dueDate,
        description=body.description,
        points=body.points,
        topic=body.topic,
        attachments=_clean_attachments(body.attachments),
    )
    a.hard_deadline = body.hardDeadline
    await course_service.create_stream_item(
        db,
        course_id=course_id,
        description=a.title,
        author=user.full_name or "Instructor",
        type="assignment",
        resource_id=a.id,
        title=f"{user.full_name or 'Instructor'} posted a new assignment:",
    )
    await db.commit()
    return _assignment_to_response(a)


@router.patch("/{course_id}/assignments/{assignment_id}", response_model=AssignmentResponse)
async def update_assignment(
    course_id: int,
    assignment_id: int,
    body: AssignmentUpdate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update assignment (the course's teacher or admin)."""
    course = await course_service.get_course(db, course_id)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    _require_course_owner(user, course)
    assignment = await course_service.get_assignment(db, assignment_id)
    if not assignment or assignment.course_id != course_id:
        raise NotFoundError("Assignment not found.", details=None)
    # Changing the due date must move it to now or later; keeping the old one (even past) is fine.
    if body.dueDate is not None and _due_at(body.dueDate) != _due_at(assignment.due_date):
        _require_future_due(body.dueDate)
    updated = await course_service.update_assignment(
        db,
        assignment_id,
        title=body.title,
        description=body.description,
        due_date=body.dueDate,
        points=body.points,
        topic=body.topic,
        attachments=_clean_attachments(body.attachments),
    )
    if body.hardDeadline is not None:
        updated.hard_deadline = body.hardDeadline
    await db.commit()
    return _assignment_to_response(updated)


@router.delete("/{course_id}/assignments/{assignment_id}", status_code=204)
async def delete_assignment(
    course_id: int,
    assignment_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete assignment (the course's teacher or admin)."""
    course = await course_service.get_course(db, course_id)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    _require_course_owner(user, course)
    assignment = await course_service.get_assignment(db, assignment_id)
    if not assignment or assignment.course_id != course_id:
        raise NotFoundError("Assignment not found.", details=None)
    await course_service.delete_assignment(db, assignment_id)
    await db.commit()


@router.post("/{course_id}/assignments/{assignment_id}/submit", response_model=dict)
async def submit_assignment(
    course_id: int,
    assignment_id: int,
    body: AssignmentSubmitRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Submit assignment for current user."""
    await _course_for_member(db, user, course_id)
    assignment = await course_service.get_assignment(db, assignment_id)
    if not assignment or assignment.course_id != course_id:
        raise NotFoundError("Assignment not found.", details=None)
    existing = await course_service.get_submission(db, user.id, assignment_id)
    if existing and existing.status == "graded":
        raise ValidationError("This assignment has already been graded.", details=None)
    if _closed_for_submissions(assignment):
        raise ValidationError("The deadline has passed and this assignment no longer accepts work.", details=None)
    if body.attachmentUrl and len(body.attachmentUrl) > _MAX_SUBMISSION_FILES_CHARS:
        raise ValidationError("Too many files attached. Remove some and try again.", details=None)
    sub = await course_service.submit_assignment(
        db,
        user.id,
        assignment_id,
        status="submitted",
        attachment_url=body.attachmentUrl,
    )
    await db.commit()
    return {"success": True, "submissionId": str(sub.id)}


@router.post("/{course_id}/assignments/{assignment_id}/unsubmit", response_model=dict)
async def unsubmit_assignment(
    course_id: int,
    assignment_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Take back turned-in work so it can be changed (files are kept), as in Google Classroom."""
    await _course_for_member(db, user, course_id)
    assignment = await course_service.get_assignment(db, assignment_id)
    if not assignment or assignment.course_id != course_id:
        raise NotFoundError("Assignment not found.", details=None)
    sub = await course_service.get_submission(db, user.id, assignment_id)
    if not sub or sub.status != "submitted":
        raise ValidationError("There is no turned-in work to unsubmit.", details=None)
    if _closed_for_submissions(assignment):
        raise ValidationError("The deadline has passed, so this work could not be turned in again.", details=None)
    sub.status = "pending"
    sub.submitted_at = None
    await db.commit()
    return {"success": True}


@router.get("/{course_id}/assignments/{assignment_id}/submissions", response_model=list[SubmissionResponse])
async def list_submissions(
    course_id: int,
    assignment_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Every enrolled student's work on this assignment, including students who have not turned it in."""
    await _owned_course(db, user, course_id)
    assignment = await course_service.get_assignment(db, assignment_id)
    if not assignment or assignment.course_id != course_id:
        raise NotFoundError("Assignment not found.", details=None)
    subs = {s.user_id: s for s in await AssignmentSubmissionDAO.list_by_assignment(db, assignment_id)}
    out = []
    for _enrollment, student in await list_course_people(db, course_id, limit=1000, offset=0):
        s = subs.get(student.id)
        out.append(
            SubmissionResponse(
                userId=str(student.id),
                studentName=student.full_name or student.email,
                studentEmail=student.email,
                status=s.status if s else "pending",
                submittedAt=s.submitted_at.isoformat() if s and s.submitted_at else None,
                attachmentUrl=s.attachment_url if s else None,
                grade=s.grade if s else None,
            )
        )
    return out


@router.put("/{course_id}/assignments/{assignment_id}/submissions/{student_id}/grade", response_model=SubmissionResponse)
async def grade_submission(
    course_id: int,
    assignment_id: int,
    student_id: int,
    body: GradeRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Set or clear a student's grade (course teacher or admin). The student is notified."""
    await _owned_course(db, user, course_id)
    assignment = await course_service.get_assignment(db, assignment_id)
    if not assignment or assignment.course_id != course_id:
        raise NotFoundError("Assignment not found.", details=None)
    if body.grade is not None and body.grade > assignment.points:
        raise ValidationError(f"Grade cannot be more than {assignment.points} points.", details=None)
    if not await course_service.get_enrollment(db, student_id, course_id):
        raise NotFoundError("Student is not in this course.", details=None)
    sub = await AssignmentSubmissionDAO.set_grade(db, student_id, assignment_id, body.grade)
    if body.grade is not None:
        await NotificationDAO.create(
            db,
            user_id=student_id,
            type="grade",
            title="Assignment graded",
            body=f"{assignment.title}: {body.grade:g}/{assignment.points}",
            link=f"/courses/{course_id}",
        )
    await db.commit()
    student = await UserDAO.get_by_id(db, student_id)
    return SubmissionResponse(
        userId=str(student_id),
        studentName=student.full_name or student.email,
        studentEmail=student.email,
        status=sub.status,
        submittedAt=sub.submitted_at.isoformat() if sub.submitted_at else None,
        attachmentUrl=sub.attachment_url,
        grade=sub.grade,
    )


# ----- Materials -----
@router.get("/{course_id}/materials", response_model=PaginatedResponse[MaterialResponse])
async def list_materials(
    course_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    pagination: Annotated[PaginationParams, Depends(get_pagination)],
):
    """List materials for a course (paginated). Members only."""
    await _course_for_member(db, user, course_id)
    materials, total = await course_service.list_materials(
        db, course_id, limit=pagination.limit, offset=pagination.offset
    )
    return PaginatedResponse(
        items=[_material_to_response(m) for m in materials],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/{course_id}/materials", response_model=MaterialResponse, status_code=status.HTTP_201_CREATED)
async def create_material(
    course_id: int,
    body: MaterialCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create material (course teacher or admin)."""
    await _owned_course(db, user, course_id)
    m = await course_service.create_material(
        db,
        course_id=course_id,
        title=body.title,
        type=body.type,
        url=body.url,
        description=body.description,
        topic=body.topic,
    )
    # Attach the material to the stream post (same "___ATTACHMENTS___" format announcements use)
    # so students can open it from the Stream. Store its id, not the raw file URL, so the
    # members-only file route still guards access.
    attachment = json.dumps([{"name": m.title, "materialId": str(m.id)}])
    await course_service.create_stream_item(
        db,
        course_id=course_id,
        description=f"{m.title}___ATTACHMENTS___{attachment}",
        author=user.full_name or "Instructor",
        type="material",
        resource_id=m.id,
        title=f"{user.full_name or 'Instructor'} posted a new material:",
    )
    course = await course_service.get_course(db, course_id)
    await course_service.notify_course_students(
        db, course_id, "material", f"New material in {course.title}", m.title,
        link=f"/courses/{course_id}?tab=classwork&material={m.id}",
    )
    await db.commit()

    # Auto-index uploaded files so the AI can answer questions from them immediately.
    # Decide by the file's extension, not the dropdown type (a .txt saved as "doc"
    # used to be skipped while the UI kept polling for it).
    _index_material_file(m.url or "", m.title, course_id, m.id)

    return _material_to_response(m)


def _index_material_file(url: str, title: str, course_id: int, material_id: int) -> str | None:
    """Queue indexing for a local upload. Returns a skip reason, or None if queued."""
    filename = _uploads_filename_from_url(url)
    if not filename:
        return "No local file (external URL or link material)"
    file_path = _resolve_upload_path(filename)
    if not file_path or not file_path.exists():
        return "File not found on disk"
    if not is_indexable(file_path):
        return f"File type {file_path.suffix.lower()} not supported for indexing"
    index_material_background(file_path, title, course_id, material_id)
    return None


@router.patch("/{course_id}/materials/{material_id}", response_model=MaterialResponse)
async def update_material(
    course_id: int,
    material_id: int,
    body: MaterialUpdate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update material (course teacher or admin)."""
    await _owned_course(db, user, course_id)
    material = await course_service.get_material(db, material_id)
    if not material or material.course_id != course_id:
        raise NotFoundError("Material not found.", details=None)
    old_url, old_title = material.url, material.title
    updated = await course_service.update_material(
        db,
        material_id,
        title=body.title,
        description=body.description,
        type=body.type,
        url=body.url,
        topic=body.topic,
    )
    await db.commit()
    if updated and (updated.url != old_url or updated.title != old_title):
        # Chunks carry the title for filtering; re-index so they match the new file/title.
        _index_material_file(updated.url or "", updated.title, course_id, material_id)
    return _material_to_response(updated)


def _read_file_range_sync(path: Path, start: int, length: int) -> bytes:
    """Read up to `length` bytes from `path` at `start` (blocking)."""
    with open(path, "rb") as f:
        f.seek(start)
        return f.read(length)


async def _stream_file_chunks(path: Path, start: int, end: int):
    """Async generator: stream bytes from path from start to end (inclusive) in chunks."""
    offset = start
    while offset <= end:
        chunk_size = min(_CHUNK_SIZE, end - offset + 1)
        chunk = await run_in_threadpool(_read_file_range_sync, path, offset, chunk_size)
        if not chunk:
            break
        yield chunk
        offset += len(chunk)


def _resolve_upload_path(filename: str) -> Path | None:
    """Resolve upload path and ensure it stays inside _UPLOAD_DIR."""
    try:
        base = _UPLOAD_DIR.resolve()
        candidate = (base / filename).resolve()
    except OSError:
        return None
    if candidate == base:
        return None
    if base not in candidate.parents:
        return None
    return candidate


def _safe_file_size_sync(path: Path) -> int | None:
    """Return file size if regular file exists; else None."""
    try:
        if not path.is_file():
            return None
        return path.stat().st_size
    except OSError:
        return None


@router.post("/{course_id}/materials/{material_id}/reindex", status_code=202)
async def reindex_material(
    course_id: int,
    material_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Re-trigger background indexing for an existing material (admin/teacher only).
    Use this for materials that existed before auto-indexing was deployed."""
    await _owned_course(db, user, course_id)
    material = await course_service.get_material(db, material_id)
    if not material or material.course_id != course_id:
        raise NotFoundError("Material not found.", details=None)
    reason = _index_material_file(material.url or "", material.title, course_id, material_id)
    if reason:
        return {"status": "skipped", "reason": reason}
    return {"status": "indexing", "material": material.title, "course_id": course_id}


@router.get("/{course_id}/materials/{material_id}/index-status")
async def material_index_status(
    course_id: int,
    material_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Indexing progress polled by the course page: queued | running | done | error | unsupported | none."""
    material = await course_service.get_material(db, material_id)
    if not material or material.course_id != course_id:
        raise NotFoundError("Material not found.", details=None)
    return await run_in_threadpool(get_material_index_status, course_id, material_id)


@router.delete("/{course_id}/materials/{material_id}", status_code=204)
async def delete_material(
    course_id: int,
    material_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete material (course teacher or admin). Removes DB record and file from uploads if stored locally."""
    await _owned_course(db, user, course_id)
    material = await course_service.get_material(db, material_id)
    if not material or material.course_id != course_id:
        raise NotFoundError("Material not found.", details=None)
    filename = _uploads_filename_from_url(material.url or "")
    if filename:
        file_path = _resolve_upload_path(filename)
        if file_path and await run_in_threadpool(_safe_file_size_sync, file_path) is not None:
            try:
                await run_in_threadpool(file_path.unlink)
            except OSError as exc:
                logger.warning(
                    "Failed to delete material file '%s' at '%s': %s",
                    filename,
                    file_path,
                    exc,
                )
    await course_service.delete_material(db, material_id)
    await db.commit()
    # Remove from FAISS index in background
    delete_material_from_index(material.title, course_id, material_id)


@router.get("/{course_id}/materials/{material_id}/file")
async def get_material_file(
    request: Request,
    course_id: int,
    material_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Stream material file (PDF etc.) with Range support. Course members only."""
    await _course_for_member(db, user, course_id)
    material = await course_service.get_material(db, material_id)
    if not material or material.course_id != course_id:
        raise NotFoundError("Material not found.", details=None)
    filename = _uploads_filename_from_url(material.url or "")
    if not filename:
        raise NotFoundError("File not found.", details=None)
    if not _material_file_extension_allowed(filename):
        raise ForbiddenError(
            "File type not allowed for course materials.",
            details={"allowedExtensions": list(_ALLOWED_MATERIAL_EXTENSIONS)},
        )
    file_path = _resolve_upload_path(filename)
    if not file_path:
        raise NotFoundError("File not found.", details=None)
    file_size = await run_in_threadpool(_safe_file_size_sync, file_path)
    if file_size is None or file_size == 0:
        raise NotFoundError("File not found.", details=None)

    # Real type so browsers can show images and PDFs inline instead of treating them as downloads.
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    content_disp = f'inline; filename="{filename}"'

    range_header = request.headers.get("range")
    start = 0
    end = file_size - 1
    use_range = False
    invalid_range = False
    if range_header and range_header.strip().lower().startswith("bytes="):
        part = range_header[6:].strip()
        if "-" in part:
            s, e = part.split("-", 1)
            try:
                if not s and e:
                    # Suffix range: bytes=-N (last N bytes)
                    suffix_length = int(e)
                    if suffix_length <= 0:
                        invalid_range = True
                    else:
                        start = max(0, file_size - suffix_length)
                        end = file_size - 1
                else:
                    # Standard range: bytes=start-end or bytes=start-
                    start = int(s) if s else 0
                    end = int(e) if e else file_size - 1
                    if start < 0 or end < 0 or start >= file_size:
                        invalid_range = True
                    elif end >= file_size:
                        end = file_size - 1
            except ValueError:
                invalid_range = True
            if not invalid_range and start <= end:
                use_range = True
            elif not invalid_range:
                invalid_range = True
        else:
            invalid_range = True

    if invalid_range:
        return JSONResponse(
            status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
            content={"detail": "Requested Range Not Satisfiable"},
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": content_disp,
        "X-Document-Version": _document_version(material),
    }
    if use_range:
        content_length = end - start + 1
        headers.update({
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(content_length),
        })
        return StreamingResponse(
            _stream_file_chunks(file_path, start, end),
            status_code=206,
            media_type=media_type,
            headers=headers,
        )
    headers["Content-Length"] = str(file_size)
    return StreamingResponse(
        _stream_file_chunks(file_path, 0, file_size - 1),
        status_code=200,
        media_type=media_type,
        headers=headers,
    )


def _document_version(material: Material) -> str:
    # The upload handler assigns a new immutable storage name to every replacement.
    return sha256(material.url.encode("utf-8")).hexdigest()


async def _annotation_material(db: AsyncSession, user: User, course_id: int, material_id: int, *, lock: bool = False):
    await _course_for_member(db, user, course_id)
    query = select(Material).where(Material.id == material_id, Material.course_id == course_id)
    material = await db.scalar(query.with_for_update() if lock else query)
    filename = _uploads_filename_from_url(material.url) if material else None
    if not material or not filename or Path(filename).suffix.lower() != ".pdf":
        raise NotFoundError("Course PDF not found.", details=None)
    return material


def _annotation_response(annotation: MaterialAnnotation) -> MaterialAnnotationResponse:
    return MaterialAnnotationResponse(
        id=str(annotation.id), documentVersion=annotation.document_version, page=annotation.page,
        quote=annotation.quote, note=annotation.note, rectangles=annotation.rectangles,
    )


@router.get("/{course_id}/materials/{material_id}/annotations", response_model=list[MaterialAnnotationResponse])
async def list_material_annotations(
    course_id: int, material_id: int,
    user: Annotated[User, Depends(get_current_user)], db: Annotated[AsyncSession, Depends(get_db)],
):
    material = await _annotation_material(db, user, course_id, material_id)
    rows = await db.scalars(select(MaterialAnnotation).where(
        MaterialAnnotation.user_id == user.id, MaterialAnnotation.material_id == material.id,
        MaterialAnnotation.document_version == _document_version(material),
    ).order_by(MaterialAnnotation.page, MaterialAnnotation.id))
    return [_annotation_response(row) for row in rows]


@router.post("/{course_id}/materials/{material_id}/annotations", response_model=MaterialAnnotationResponse, status_code=201)
async def create_material_annotation(
    course_id: int, material_id: int, body: MaterialAnnotationCreate,
    user: Annotated[User, Depends(get_current_user)], db: Annotated[AsyncSession, Depends(get_db)],
):
    material = await _annotation_material(db, user, course_id, material_id, lock=True)
    version = _document_version(material)
    if version != body.documentVersion:
        raise ValidationError("This PDF was replaced. Reopen it before saving a highlight.", details=None)
    quote = body.quote.strip()
    if not quote:
        raise ValidationError("Select text to highlight.", details=None)
    annotation = MaterialAnnotation(
        user_id=user.id, material_id=material.id, document_version=version, page=body.page,
        quote=quote, note=body.note.strip(), rectangles=[rect.model_dump() for rect in body.rectangles],
    )
    db.add(annotation)
    await db.flush()
    response = _annotation_response(annotation)
    await db.commit()
    return response


@router.delete("/{course_id}/materials/{material_id}/annotations/{annotation_id}", status_code=204)
async def delete_material_annotation(
    course_id: int, material_id: int, annotation_id: int,
    user: Annotated[User, Depends(get_current_user)], db: Annotated[AsyncSession, Depends(get_db)],
):
    await _annotation_material(db, user, course_id, material_id)
    annotation = await db.scalar(select(MaterialAnnotation).where(
        MaterialAnnotation.id == annotation_id, MaterialAnnotation.material_id == material_id,
        MaterialAnnotation.user_id == user.id,
    ))
    if annotation is None:
        raise NotFoundError("Highlight not found.", details=None)
    await db.delete(annotation)
    await db.commit()


# ----- Stream -----
async def _course_for_member(db: AsyncSession, user: User, course_id: int, *, lock: bool = False):
    """Course if the user may read its content (owner, admin or enrolled student); else 404/403."""
    course = await course_service.get_course(db, course_id, lock=lock)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    if user.role == "admin" or course.owner_id == user.id:
        return course
    if user.role == "student" and await course_service.get_enrollment(db, user.id, course_id):
        return course
    raise ForbiddenError("Join this course to see its content.", details=None)


def _require_course_owner(user: User, course) -> None:
    if user.role != "admin" and not (user.role == "teacher" and course.owner_id == user.id):
        raise ForbiddenError("Only the course teacher can make this change.", details=None)


async def _owned_course(db: AsyncSession, user: User, course_id: int, *, lock: bool = False):
    """Course if the user is its teacher or an admin; else 404/403."""
    course = await course_service.get_course(db, course_id, lock=lock)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    _require_course_owner(user, course)
    return course


def _comment_to_response(c):
    return StreamCommentResponse(
        id=str(c.id),
        streamItemId=str(c.stream_item_id),
        userId=str(c.user_id),
        author=c.author,
        body=c.body,
        createdAt=c.created_at.isoformat() if c.created_at else "",
    )


@router.get("/{course_id}/stream", response_model=PaginatedResponse[StreamItemResponse])
async def list_stream(
    course_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    pagination: Annotated[PaginationParams, Depends(get_pagination)],
):
    """List stream/announcements for a course (paginated). Members only."""
    await _course_for_member(db, user, course_id)
    items, total = await course_service.list_stream_items(
        db, course_id, limit=pagination.limit, offset=pagination.offset
    )
    return PaginatedResponse(
        items=[_stream_to_response(s) for s in items],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.post("/{course_id}/stream", response_model=StreamItemResponse, status_code=status.HTTP_201_CREATED)
async def create_stream_item(
    course_id: int,
    body: StreamItemCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create announcement (the course's teacher or admin)."""
    course = await course_service.get_course(db, course_id)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    _require_course_owner(user, course)
    s = await course_service.create_stream_item(
        db,
        course_id=course_id,
        description=body.description,
        author=user.full_name,
        type=body.type,
        title=body.title,
    )
    if body.type == "announcement":
        text_only = body.description.split("___ATTACHMENTS___")[0].strip()
        preview = text_only if len(text_only) <= 120 else text_only[:117] + "…"
        await course_service.notify_course_students(
            db, course_id, "announcement", f"New announcement in {course.title}", preview or "Open the course to read it."
        )
    await db.commit()
    return _stream_to_response(s)


@router.patch("/{course_id}/stream/{item_id}", response_model=StreamItemResponse)
async def update_stream_item(
    course_id: int,
    item_id: int,
    body: StreamItemUpdate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Update stream item (the course's teacher or admin)."""
    course = await course_service.get_course(db, course_id)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    _require_course_owner(user, course)
    item = await course_service.get_stream_item(db, item_id)
    if not item or item.course_id != course_id:
        raise NotFoundError("Stream item not found.", details=None)
    updated = await course_service.update_stream_item(
        db, item_id, title=body.title, description=body.description, type=body.type
    )
    await db.commit()
    return _stream_to_response(updated)


@router.delete("/{course_id}/stream/{item_id}", status_code=204)
async def delete_stream_item(
    course_id: int,
    item_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete stream item (the course's teacher or admin)."""
    course = await course_service.get_course(db, course_id)
    if not course:
        raise NotFoundError("Course not found.", details=None)
    _require_course_owner(user, course)
    item = await course_service.get_stream_item(db, item_id)
    if not item or item.course_id != course_id:
        raise NotFoundError("Stream item not found.", details=None)
    await course_service.delete_stream_item(db, item_id)
    await db.commit()


# ----- Stream comments (students and the teacher can comment; only the teacher posts) -----
@router.get("/{course_id}/stream/{item_id}/comments", response_model=list[StreamCommentResponse])
async def list_stream_comments(
    course_id: int,
    item_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await _course_for_member(db, user, course_id)
    item = await course_service.get_stream_item(db, item_id)
    if not item or item.course_id != course_id:
        raise NotFoundError("Stream item not found.", details=None)
    return [_comment_to_response(c) for c in await StreamCommentDAO.list_by_item(db, item_id)]


@router.post(
    "/{course_id}/stream/{item_id}/comments",
    response_model=StreamCommentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_stream_comment(
    course_id: int,
    item_id: int,
    body: StreamCommentCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    await _course_for_member(db, user, course_id)
    item = await course_service.get_stream_item(db, item_id)
    if not item or item.course_id != course_id:
        raise NotFoundError("Stream item not found.", details=None)
    c = await StreamCommentDAO.create(db, item_id, user.id, user.full_name, body.body.strip())
    await db.commit()
    return _comment_to_response(c)


@router.delete("/{course_id}/stream/{item_id}/comments/{comment_id}", status_code=204)
async def delete_stream_comment(
    course_id: int,
    item_id: int,
    comment_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete a comment: its author, the course's teacher, or an admin."""
    course = await _course_for_member(db, user, course_id)
    comment = await StreamCommentDAO.get_by_id(db, comment_id)
    if not comment or comment.stream_item_id != item_id:
        raise NotFoundError("Comment not found.", details=None)
    if comment.user_id != user.id and user.role != "admin" and course.owner_id != user.id:
        raise ForbiddenError("You can only delete your own comments.", details=None)
    await StreamCommentDAO.delete(db, comment)
    await db.commit()


# ----- File upload (assignment attachments) -----
def _write_upload_sync(dest: Path, content: bytes) -> None:
    dest.write_bytes(content)


@router.post("/upload", response_model=dict)
async def upload_file(
    file: Annotated[UploadFile, File()],
    user: Annotated[User, Depends(get_current_user)],
):
    """Upload a file; returns { url: "/uploads/..." }. Only allowed extensions accepted."""
    if not file.filename:
        return JSONResponse(
            status_code=400,
            content={"success": False, "error": {"code": "INVALID", "message": "No filename"}},
        )
    ext = (Path(file.filename).suffix or "").lower()
    if ext not in _ALLOWED_MATERIAL_EXTENSIONS:
        return JSONResponse(
            status_code=400,
            content={
                "success": False,
                "error": {
                    "code": "INVALID",
                    "message": "File type not allowed.",
                    "details": {"allowedExtensions": list(_ALLOWED_MATERIAL_EXTENSIONS)},
                },
            },
        )
    content = await file.read()
    if len(content) > _MAX_UPLOAD_MB * 1024 * 1024:
        return JSONResponse(
            status_code=400,
            content={
                "success": False,
                "error": {"code": "INVALID", "message": f"File too large (max {_MAX_UPLOAD_MB}MB)"},
            },
        )
    _UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = f"{uuid.uuid4().hex}{ext}"
    dest = _UPLOAD_DIR / safe_name
    await run_in_threadpool(_write_upload_sync, dest, content)
    return {"url": f"/uploads/{safe_name}"}


# ----- Course modules (Classwork topics) -----
# Items (materials, assignments, videos, quizzes) link to a module by its title in their `topic`.

_TOPIC_COLUMNS = (
    (Material, Material.topic), (Assignment, Assignment.topic), (Video, Video.topic), (Quiz, Quiz.topic),
    (CodeProblem, CodeProblem.topic),
)


def _module_to_response(m: CourseModule, prerequisites: list[int] | tuple[int, ...] = ()) -> ModuleResponse:
    return ModuleResponse(
        id=str(m.id), courseId=str(m.course_id), title=m.title, sortOrder=m.sort_order,
        prerequisiteIds=[str(item) for item in prerequisites],
    )


async def _prerequisite_graph(db: AsyncSession, course_id: int) -> dict[int, list[int]]:
    rows = await db.execute(
        select(ModulePrerequisite.module_id, ModulePrerequisite.prerequisite_id)
        .join(CourseModule, CourseModule.id == ModulePrerequisite.module_id)
        .where(CourseModule.course_id == course_id)
        .order_by(ModulePrerequisite.prerequisite_id)
    )
    graph: dict[int, list[int]] = {}
    for module_id, prerequisite_id in rows:
        graph.setdefault(module_id, []).append(prerequisite_id)
    return graph


async def _set_prerequisites(db: AsyncSession, course_id: int, module_id: int, requested: list[int], graph: dict[int, list[int]]) -> list[int]:
    ids = set(requested)
    known = set(await db.scalars(select(CourseModule.id).where(CourseModule.course_id == course_id)))
    if not ids <= known:
        raise ValidationError("Prerequisite topics must belong to this course.", details=None)
    seen: set[int] = set()
    pending = list(ids)
    while pending:
        current = pending.pop()
        if current == module_id:
            raise ValidationError("These prerequisites create a circular dependency.", details=None)
        if current not in seen:
            seen.add(current)
            pending.extend(graph.get(current, []))

    existing = set(graph.get(module_id, []))
    removed = existing - ids
    if removed:
        await db.execute(delete(ModulePrerequisite).where(
            ModulePrerequisite.module_id == module_id, ModulePrerequisite.prerequisite_id.in_(removed),
        ))
    db.add_all(ModulePrerequisite(module_id=module_id, prerequisite_id=item) for item in ids - existing)
    return sorted(ids)


def _bookmark_to_response(b) -> BookmarkResponse:
    return BookmarkResponse(
        id=str(b.id), courseId=str(b.course_id), itemType=b.item_type, itemId=b.item_id,
        title=b.title, createdAt=b.created_at.isoformat() if b.created_at else "",
    )


async def _set_items_topic(db: AsyncSession, course_id: int, old: str, new: str | None) -> None:
    for model, column in _TOPIC_COLUMNS:
        await db.execute(update(model).where(model.course_id == course_id, column == old).values(topic=new))


async def _get_module(db: AsyncSession, course_id: int, module_id: int):
    m = await db.get(CourseModule, module_id)
    if not m or m.course_id != course_id:
        raise NotFoundError("Topic not found.", details=None)
    return m


@router.get("/{course_id}/modules", response_model=list[ModuleResponse])
async def list_modules(
    course_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Course topics in order. Topics used by items but not saved yet are added first."""
    await _course_for_member(db, user, course_id, lock=True)
    modules = list((await db.execute(
        select(CourseModule).where(CourseModule.course_id == course_id).order_by(CourseModule.sort_order, CourseModule.id)
    )).scalars().all())
    # Courses created before modules existed keep their topics only on the items.
    known = {m.title for m in modules}
    used: list[str] = []
    for model, column in _TOPIC_COLUMNS:
        rows = await db.execute(select(column).where(model.course_id == course_id, column.is_not(None)).distinct())
        used += [t for (t,) in rows.all() if t and t != "No topic" and t not in known and t not in used]
    graph = await _prerequisite_graph(db, course_id)
    if used:
        next_order = (modules[-1].sort_order + 1) if modules else 0
        for i, title in enumerate(used):
            m = CourseModule(course_id=course_id, title=title, sort_order=next_order + i)
            db.add(m)
            modules.append(m)
        await db.commit()
    return [_module_to_response(m, graph.get(m.id, [])) for m in modules]


@router.post("/{course_id}/modules", response_model=ModuleResponse, status_code=status.HTTP_201_CREATED)
async def create_module(
    course_id: int,
    body: ModuleCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Add a topic at the end (course teacher only)."""
    await _owned_course(db, user, course_id, lock=True)
    title = body.title.strip()
    if not title:
        raise ValidationError("Enter a topic name.", details=None)
    existing = (await db.execute(select(CourseModule).where(CourseModule.course_id == course_id))).scalars().all()
    if any(m.title.lower() == title.lower() for m in existing) or title == "No topic":
        raise ValidationError("A topic with this name already exists.", details=None)
    m = CourseModule(course_id=course_id, title=title, sort_order=max((x.sort_order for x in existing), default=-1) + 1)
    db.add(m)
    await db.commit()
    await db.refresh(m)
    return _module_to_response(m)


@router.put("/{course_id}/modules/order", response_model=list[ModuleResponse])
async def set_module_order(
    course_id: int, body: ModuleOrderUpdate,
    user: Annotated[User, Depends(get_current_user)], db: Annotated[AsyncSession, Depends(get_db)],
):
    await _owned_course(db, user, course_id, lock=True)
    modules = {item.id: item for item in await db.scalars(select(CourseModule).where(CourseModule.course_id == course_id))}
    if len(body.moduleIds) != len(modules) or set(body.moduleIds) != set(modules):
        raise ValidationError("Refresh Classwork and order all topics in this course.", details=None)
    graph = await _prerequisite_graph(db, course_id)
    response = []
    for position, module_id in enumerate(body.moduleIds):
        module = modules[module_id]
        module.sort_order = position
        response.append(_module_to_response(module, graph.get(module_id, [])))
    await db.commit()
    return response


@router.patch("/{course_id}/modules/{module_id}", response_model=ModuleResponse)
async def update_module(
    course_id: int,
    module_id: int,
    body: ModuleUpdate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Rename, reorder, or set prerequisite topics."""
    await _owned_course(db, user, course_id, lock=True)
    m = await _get_module(db, course_id, module_id)
    graph = await _prerequisite_graph(db, course_id)
    prerequisites = graph.get(module_id, [])
    if body.prerequisiteIds is not None:
        prerequisites = await _set_prerequisites(db, course_id, module_id, body.prerequisiteIds, graph)
    if body.title is not None and body.title.strip() != m.title:
        title = body.title.strip()
        if not title:
            raise ValidationError("Enter a topic name.", details=None)
        others = (await db.execute(
            select(CourseModule).where(CourseModule.course_id == course_id, CourseModule.id != module_id)
        )).scalars().all()
        if any(x.title.lower() == title.lower() for x in others) or title == "No topic":
            raise ValidationError("A topic with this name already exists.", details=None)
        await _set_items_topic(db, course_id, m.title, title)
        m.title = title
    if body.sortOrder is not None:
        m.sort_order = body.sortOrder
    await db.commit()
    await db.refresh(m)
    return _module_to_response(m, prerequisites)


@router.delete("/{course_id}/modules/{module_id}", status_code=204)
async def delete_module(
    course_id: int,
    module_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete a topic. Its items stay in the course under "No topic" (course teacher only)."""
    await _owned_course(db, user, course_id, lock=True)
    m = await _get_module(db, course_id, module_id)
    await _set_items_topic(db, course_id, m.title, None)
    await db.execute(delete(ModulePrerequisite).where(or_(
        ModulePrerequisite.module_id == module_id, ModulePrerequisite.prerequisite_id == module_id,
    )))
    await db.delete(m)
    await db.commit()


# ----- Bookmarks -----

@router.post("/{course_id}/bookmarks", response_model=BookmarkResponse, status_code=status.HTTP_201_CREATED)
async def add_bookmark(
    course_id: int,
    body: BookmarkCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Bookmark a course item. Bookmarking the same item twice returns the existing bookmark."""
    await _course_for_member(db, user, course_id)
    existing = (await db.execute(select(Bookmark).where(
        Bookmark.user_id == user.id, Bookmark.item_type == body.itemType, Bookmark.item_id == body.itemId
    ))).scalar_one_or_none()
    if existing:
        return _bookmark_to_response(existing)
    b = Bookmark(user_id=user.id, course_id=course_id, item_type=body.itemType, item_id=body.itemId, title=body.title)
    db.add(b)
    await db.commit()
    await db.refresh(b)
    return _bookmark_to_response(b)


@router.delete("/{course_id}/bookmarks/{bookmark_id}", status_code=204)
async def delete_bookmark(
    course_id: int,
    bookmark_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Remove one of your bookmarks."""
    b = await db.get(Bookmark, bookmark_id)
    if not b or b.user_id != user.id or b.course_id != course_id:
        raise NotFoundError("Bookmark not found.", details=None)
    await db.delete(b)
    await db.commit()
