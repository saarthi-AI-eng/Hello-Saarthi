"""DAO for courses, enrollments, assignments, materials, stream. Includes search (courses, materials, videos)."""

from datetime import datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi_backend.model import (
    Assignment,
    AssignmentSubmission,
    ClassroomInvite,
    Course,
    Enrollment,
    Material,
    StreamComment,
    StreamItem,
    User,
    Video,
)


async def count_pending_assignments_for_user(db: AsyncSession, user_id: int) -> int:
    """Count assignments in user's enrolled courses that are not submitted (or status pending)."""
    enrollments = await EnrollmentDAO.list_by_user(db, user_id, limit=10_000, offset=0)
    course_ids = [e.course_id for e in enrollments]
    if not course_ids:
        return 0
    # All assignments in those courses
    result = await db.execute(
        select(Assignment).where(Assignment.course_id.in_(course_ids))
    )
    assignments = list(result.scalars().all())
    pending = 0
    for a in assignments:
        sub = await AssignmentSubmissionDAO.get(db, user_id, a.id)
        if not sub or sub.status != "submitted":
            pending += 1
    return pending


class CourseDAO:
    @staticmethod
    async def get_by_id(db: AsyncSession, course_id: int, *, lock: bool = False) -> Course | None:
        query = select(Course).where(Course.id == course_id)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        result = await db.execute(query)
        return result.scalar_one_or_none()

    @staticmethod
    def archive_filter(archived: bool | None):
        if archived is None:
            return ()
        return (Course.archived_at.is_not(None) if archived else Course.archived_at.is_(None),)

    @staticmethod
    async def list_all(
        db: AsyncSession, limit: int = 100, offset: int = 0, *, archived: bool | None = None,
    ) -> list[Course]:
        result = await db.execute(
            select(Course).where(*CourseDAO.archive_filter(archived)).order_by(Course.id).limit(limit).offset(offset)
        )
        return list(result.scalars().all())

    @staticmethod
    async def count_all(db: AsyncSession, *, archived: bool | None = None) -> int:
        r = await db.execute(select(func.count()).select_from(Course).where(*CourseDAO.archive_filter(archived)))
        return r.scalar() or 0

    @staticmethod
    async def create(
        db: AsyncSession,
        title: str,
        code: str,
        instructor: str,
        description: str | None = None,
        thumbnail_emoji: str | None = None,
        color: str | None = None,
        owner_id: int | None = None,
    ) -> Course:
        c = Course(
            title=title,
            code=code,
            instructor=instructor,
            description=description,
            thumbnail_emoji=thumbnail_emoji,
            color=color,
            owner_id=owner_id,
        )
        db.add(c)
        await db.flush()
        await db.refresh(c)
        return c

    @staticmethod
    async def update(
        db: AsyncSession,
        course_id: int,
        title: str | None = None,
        code: str | None = None,
        instructor: str | None = None,
        description: str | None = None,
        thumbnail_emoji: str | None = None,
        color: str | None = None,
    ) -> Course | None:
        c = await CourseDAO.get_by_id(db, course_id)
        if not c:
            return None
        if title is not None:
            c.title = title
        if code is not None:
            c.code = code
        if instructor is not None:
            c.instructor = instructor
        if description is not None:
            c.description = description
        if thumbnail_emoji is not None:
            c.thumbnail_emoji = thumbnail_emoji
        if color is not None:
            c.color = color
        await db.flush()
        await db.refresh(c)
        return c

    @staticmethod
    async def list_by_owner(
        db: AsyncSession, owner_id: int, limit: int = 100, offset: int = 0, *, archived: bool | None = None,
    ) -> list[Course]:
        result = await db.execute(
            select(Course).where(Course.owner_id == owner_id, *CourseDAO.archive_filter(archived))
            .order_by(Course.id).limit(limit).offset(offset)
        )
        return list(result.scalars().all())

    @staticmethod
    async def count_by_owner(db: AsyncSession, owner_id: int, *, archived: bool | None = None) -> int:
        r = await db.execute(select(func.count()).select_from(Course).where(Course.owner_id == owner_id, *CourseDAO.archive_filter(archived)))
        return r.scalar() or 0

    @staticmethod
    async def delete(db: AsyncSession, course_id: int) -> bool:
        c = await CourseDAO.get_by_id(db, course_id)
        if c:
            await db.delete(c)
            await db.flush()
            return True
        return False


class EnrollmentDAO:
    @staticmethod
    async def get(db: AsyncSession, user_id: int, course_id: int) -> Enrollment | None:
        result = await db.execute(
            select(Enrollment).where(
                Enrollment.user_id == user_id,
                Enrollment.course_id == course_id,
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def list_by_user(
        db: AsyncSession, user_id: int, limit: int = 100, offset: int = 0
    ) -> list[Enrollment]:
        result = await db.execute(
            select(Enrollment)
            .where(Enrollment.user_id == user_id)
            .order_by(Enrollment.id)
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    @staticmethod
    async def count_by_user(db: AsyncSession, user_id: int) -> int:
        r = await db.execute(
            select(func.count()).select_from(Enrollment).where(Enrollment.user_id == user_id)
        )
        return r.scalar() or 0

    @staticmethod
    async def list_by_course(
        db: AsyncSession, course_id: int, limit: int = 100, offset: int = 0
    ) -> list[Enrollment]:
        result = await db.execute(
            select(Enrollment)
            .where(Enrollment.course_id == course_id)
            .order_by(Enrollment.id)
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    @staticmethod
    async def count_by_course(db: AsyncSession, course_id: int) -> int:
        r = await db.execute(
            select(func.count())
            .select_from(Enrollment)
            .where(Enrollment.course_id == course_id)
        )
        return r.scalar() or 0

    @staticmethod
    async def create(db: AsyncSession, user_id: int, course_id: int) -> Enrollment:
        e = Enrollment(user_id=user_id, course_id=course_id)
        db.add(e)
        await db.flush()
        await db.refresh(e)
        return e

    @staticmethod
    async def update_progress(
        db: AsyncSession, user_id: int, course_id: int, progress_percent: float
    ) -> None:
        e = await EnrollmentDAO.get(db, user_id, course_id)
        if e:
            e.progress_percent = progress_percent
            await db.flush()


async def list_course_people(
    db: AsyncSession, course_id: int, limit: int = 100, offset: int = 0
) -> list[tuple[Enrollment, User]]:
    """Return (Enrollment, User) for each enrolled user in the course."""
    result = await db.execute(
        select(Enrollment, User)
        .join(User, Enrollment.user_id == User.id)
        .where(Enrollment.course_id == course_id)
        .order_by(Enrollment.id)
        .limit(limit)
        .offset(offset)
    )
    return list(result.all())


async def count_course_people(db: AsyncSession, course_id: int) -> int:
    r = await db.execute(
        select(func.count())
        .select_from(Enrollment)
        .where(Enrollment.course_id == course_id)
    )
    return r.scalar() or 0


class AssignmentDAO:
    @staticmethod
    async def get_by_id(db: AsyncSession, assignment_id: int) -> Assignment | None:
        result = await db.execute(select(Assignment).where(Assignment.id == assignment_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def list_by_course(
        db: AsyncSession, course_id: int, limit: int = 100, offset: int = 0
    ) -> list[Assignment]:
        result = await db.execute(
            select(Assignment)
            .where(Assignment.course_id == course_id)
            .order_by(Assignment.id)
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    @staticmethod
    async def count_by_course(db: AsyncSession, course_id: int) -> int:
        r = await db.execute(
            select(func.count())
            .select_from(Assignment)
            .where(Assignment.course_id == course_id)
        )
        return r.scalar() or 0

    @staticmethod
    async def create(
        db: AsyncSession,
        course_id: int,
        title: str,
        due_date: str,
        description: str | None = None,
        points: int = 100,
        topic: str | None = None,
        attachments: str | None = None,
    ) -> Assignment:
        a = Assignment(
            course_id=course_id,
            title=title,
            description=description,
            due_date=due_date,
            points=points,
            topic=topic,
            attachments=attachments,
        )
        db.add(a)
        await db.flush()
        await db.refresh(a)
        return a

    @staticmethod
    async def update(
        db: AsyncSession,
        assignment_id: int,
        title: str | None = None,
        description: str | None = None,
        due_date: str | None = None,
        points: int | None = None,
        topic: str | None = None,
        attachments: str | None = None,
    ) -> Assignment | None:
        a = await AssignmentDAO.get_by_id(db, assignment_id)
        if not a:
            return None
        if title is not None:
            a.title = title
        if description is not None:
            a.description = description
        if due_date is not None:
            a.due_date = due_date
        if points is not None:
            a.points = points
        if topic is not None:
            a.topic = topic
        if attachments is not None:
            a.attachments = attachments
        await db.flush()
        await db.refresh(a)
        return a

    @staticmethod
    async def delete(db: AsyncSession, assignment_id: int) -> bool:
        a = await AssignmentDAO.get_by_id(db, assignment_id)
        if a:
            await db.delete(a)
            await db.flush()
            return True
        return False


class AssignmentSubmissionDAO:
    @staticmethod
    async def get(db: AsyncSession, user_id: int, assignment_id: int) -> AssignmentSubmission | None:
        result = await db.execute(
            select(AssignmentSubmission).where(
                AssignmentSubmission.user_id == user_id,
                AssignmentSubmission.assignment_id == assignment_id,
            )
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def create_or_update(
        db: AsyncSession,
        user_id: int,
        assignment_id: int,
        status: str = "submitted",
        attachment_url: str | None = None,
    ) -> AssignmentSubmission:
        from datetime import datetime, timezone

        sub = await AssignmentSubmissionDAO.get(db, user_id, assignment_id)
        if sub:
            sub.status = status
            sub.submitted_at = datetime.now(timezone.utc)
            # The student's current file list replaces the old one ("Mark as done" sends none).
            sub.attachment_url = attachment_url
            await db.flush()
            await db.refresh(sub)
            return sub
        sub = AssignmentSubmission(
            user_id=user_id,
            assignment_id=assignment_id,
            status=status,
            attachment_url=attachment_url,
            submitted_at=datetime.now(timezone.utc),
        )
        db.add(sub)
        await db.flush()
        await db.refresh(sub)
        return sub

    @staticmethod
    async def list_by_assignment(db: AsyncSession, assignment_id: int) -> list[AssignmentSubmission]:
        result = await db.execute(
            select(AssignmentSubmission).where(AssignmentSubmission.assignment_id == assignment_id)
        )
        return list(result.scalars().all())

    @staticmethod
    async def set_grade(
        db: AsyncSession, user_id: int, assignment_id: int, grade: float | None
    ) -> AssignmentSubmission:
        """Grade (or ungrade) a student's work. Missing work can be graded too, as in Google Classroom."""
        sub = await AssignmentSubmissionDAO.get(db, user_id, assignment_id)
        if not sub:
            sub = AssignmentSubmission(user_id=user_id, assignment_id=assignment_id, status="pending")
            db.add(sub)
        sub.grade = grade
        if grade is not None:
            sub.status = "graded"
        else:
            sub.status = "submitted" if sub.submitted_at else "pending"
        await db.flush()
        await db.refresh(sub)
        return sub


class MaterialDAO:
    @staticmethod
    async def get_by_id(db: AsyncSession, material_id: int) -> Material | None:
        result = await db.execute(select(Material).where(Material.id == material_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def list_by_course(
        db: AsyncSession, course_id: int, limit: int = 100, offset: int = 0
    ) -> list[Material]:
        result = await db.execute(
            select(Material)
            .where(Material.course_id == course_id)
            .order_by(Material.id)
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    @staticmethod
    async def count_by_course(db: AsyncSession, course_id: int) -> int:
        r = await db.execute(
            select(func.count())
            .select_from(Material)
            .where(Material.course_id == course_id)
        )
        return r.scalar() or 0

    @staticmethod
    async def create(
        db: AsyncSession,
        course_id: int,
        title: str,
        type: str,
        url: str,
        description: str | None = None,
        topic: str | None = None,
    ) -> Material:
        m = Material(
            course_id=course_id,
            title=title,
            description=description,
            type=type,
            url=url,
            topic=topic,
        )
        db.add(m)
        await db.flush()
        await db.refresh(m)
        return m

    @staticmethod
    async def update(
        db: AsyncSession,
        material_id: int,
        title: str | None = None,
        description: str | None = None,
        type: str | None = None,
        url: str | None = None,
        topic: str | None = None,
    ) -> Material | None:
        m = await MaterialDAO.get_by_id(db, material_id)
        if not m:
            return None
        if title is not None:
            m.title = title
        if description is not None:
            m.description = description
        if type is not None:
            m.type = type
        if url is not None:
            m.url = url
        if topic is not None:
            m.topic = topic
        await db.flush()
        await db.refresh(m)
        return m

    @staticmethod
    async def delete(db: AsyncSession, material_id: int) -> bool:
        m = await MaterialDAO.get_by_id(db, material_id)
        if m:
            await db.delete(m)
            await db.flush()
            return True
        return False


class StreamItemDAO:
    @staticmethod
    async def get_by_id(db: AsyncSession, item_id: int) -> StreamItem | None:
        result = await db.execute(select(StreamItem).where(StreamItem.id == item_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def list_by_course(
        db: AsyncSession, course_id: int, limit: int = 50, offset: int = 0
    ) -> list[StreamItem]:
        result = await db.execute(
            select(StreamItem)
            .where(StreamItem.course_id == course_id)
            .order_by(StreamItem.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    @staticmethod
    async def count_by_course(db: AsyncSession, course_id: int) -> int:
        r = await db.execute(
            select(func.count())
            .select_from(StreamItem)
            .where(StreamItem.course_id == course_id)
        )
        return r.scalar() or 0

    @staticmethod
    async def create(
        db: AsyncSession,
        course_id: int,
        description: str,
        author: str,
        type: str = "announcement",
        title: str | None = None,
        resource_id: int | None = None,
    ) -> StreamItem:
        s = StreamItem(
            course_id=course_id,
            resource_id=resource_id,
            type=type,
            title=title,
            description=description,
            author=author,
        )
        db.add(s)
        await db.flush()
        await db.refresh(s)
        return s

    @staticmethod
    async def update(
        db: AsyncSession,
        item_id: int,
        title: str | None = None,
        description: str | None = None,
        type: str | None = None,
    ) -> StreamItem | None:
        s = await StreamItemDAO.get_by_id(db, item_id)
        if not s:
            return None
        if title is not None:
            s.title = title
        if description is not None:
            s.description = description
        if type is not None:
            s.type = type
        await db.flush()
        await db.refresh(s)
        return s

    @staticmethod
    async def delete(db: AsyncSession, item_id: int) -> bool:
        s = await StreamItemDAO.get_by_id(db, item_id)
        if s:
            await db.delete(s)
            await db.flush()
            return True
        return False


# ----- Search (no dedicated search_dao; lives under course domain) -----
def _course_filter(term: str):
    return or_(Course.title.ilike(term), Course.code.ilike(term))


async def search(
    db: AsyncSession, q: str, limit_per_type: int = 20, offset_per_type: int = 0,
    *, allowed_courses: set[int] | None = None,
) -> tuple[list[Course], list[Material], list[Video], int, int, int]:
    term = f"%{q.strip()}%" if q else "%"

    async def page(statement, ordering):
        total = await db.scalar(select(func.count()).select_from(statement.subquery())) or 0
        rows = await db.scalars(statement.order_by(ordering).limit(limit_per_type).offset(offset_per_type))
        return list(rows), total

    courses = select(Course).where(_course_filter(term))
    materials = select(Material).where(Material.title.ilike(term))
    videos = select(Video).where(Video.title.ilike(term))
    if allowed_courses is not None:
        courses = courses.where(Course.id.in_(allowed_courses))
        materials = materials.where(Material.course_id.in_(allowed_courses))
        videos = videos.where(Video.course_id.in_(allowed_courses))

    course_rows, course_count = await page(courses, Course.id)
    material_rows, material_count = await page(materials, Material.id)
    video_rows, video_count = await page(videos, Video.id)
    return course_rows, material_rows, video_rows, course_count, material_count, video_count


# ----- Scoped course listing for students -----

async def list_courses_for_student(
    db: AsyncSession, user_id: int, limit: int = 100, offset: int = 0, *, archived: bool | None = None,
) -> tuple[list[Course], int]:
    """Return only courses the student is enrolled in."""
    enrolled_subq = select(Enrollment.course_id).where(Enrollment.user_id == user_id)
    filters = (Course.id.in_(enrolled_subq), *CourseDAO.archive_filter(archived))
    result = await db.execute(
        select(Course)
        .where(*filters)
        .order_by(Course.id)
        .limit(limit)
        .offset(offset)
    )
    count_result = await db.execute(
        select(func.count()).select_from(Course).where(*filters)
    )
    return list(result.scalars().all()), count_result.scalar_one()


# ----- ClassroomInvite -----

class ClassroomInviteDAO:
    @staticmethod
    async def create(
        db: AsyncSession,
        course_id: int,
        invited_by: int,
        email: str,
        invite_code: str,
        expires_at: datetime,
    ) -> ClassroomInvite:
        invite = ClassroomInvite(
            course_id=course_id,
            invited_by=invited_by,
            email=email,
            invite_code=invite_code,
            expires_at=expires_at,
        )
        db.add(invite)
        await db.flush()
        return invite

    @staticmethod
    async def get_by_code(db: AsyncSession, invite_code: str) -> ClassroomInvite | None:
        result = await db.execute(
            select(ClassroomInvite).where(ClassroomInvite.invite_code == invite_code)
        )
        return result.scalar_one_or_none()

    @staticmethod
    async def get_by_email_and_course(
        db: AsyncSession, email: str, course_id: int
    ) -> ClassroomInvite | None:
        result = await db.execute(
            select(ClassroomInvite).where(
                ClassroomInvite.email == email,
                ClassroomInvite.course_id == course_id,
                ClassroomInvite.accepted == False,  # noqa: E712
            )
            .order_by(ClassroomInvite.created_at.desc())
            .limit(1)
        )
        return result.scalars().first()

    @staticmethod
    async def mark_accepted(db: AsyncSession, invite_id: int) -> None:
        result = await db.execute(
            select(ClassroomInvite).where(ClassroomInvite.id == invite_id)
        )
        invite = result.scalar_one_or_none()
        if invite:
            invite.accepted = True
            await db.flush()

    @staticmethod
    async def list_pending_for_email(db: AsyncSession, email: str) -> list[ClassroomInvite]:
        """Personal invites addressed to this email that are not accepted and not expired."""
        result = await db.execute(
            select(ClassroomInvite)
            .where(
                ClassroomInvite.email == email.lower().strip(),
                ClassroomInvite.accepted == False,  # noqa: E712
                ClassroomInvite.expires_at > datetime.now(timezone.utc),
            )
            .order_by(ClassroomInvite.created_at.desc())
        )
        return list(result.scalars().all())

    @staticmethod
    async def get_by_id(db: AsyncSession, invite_id: int) -> ClassroomInvite | None:
        result = await db.execute(select(ClassroomInvite).where(ClassroomInvite.id == invite_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def delete(db: AsyncSession, invite: ClassroomInvite) -> None:
        await db.delete(invite)
        await db.flush()

    @staticmethod
    async def list_by_course(
        db: AsyncSession, course_id: int, limit: int = 200, offset: int = 0
    ) -> list[ClassroomInvite]:
        result = await db.execute(
            select(ClassroomInvite)
            .where(ClassroomInvite.course_id == course_id)
            .order_by(ClassroomInvite.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())


class StreamCommentDAO:
    @staticmethod
    async def list_by_item(db: AsyncSession, item_id: int, limit: int = 200) -> list[StreamComment]:
        result = await db.execute(
            select(StreamComment)
            .where(StreamComment.stream_item_id == item_id)
            .order_by(StreamComment.created_at)
            .limit(limit)
        )
        return list(result.scalars().all())

    @staticmethod
    async def get_by_id(db: AsyncSession, comment_id: int) -> StreamComment | None:
        result = await db.execute(select(StreamComment).where(StreamComment.id == comment_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def create(db: AsyncSession, item_id: int, user_id: int, author: str, body: str) -> StreamComment:
        c = StreamComment(stream_item_id=item_id, user_id=user_id, author=author, body=body)
        db.add(c)
        await db.flush()
        await db.refresh(c)
        return c

    @staticmethod
    async def delete(db: AsyncSession, comment: StreamComment) -> None:
        await db.delete(comment)
        await db.flush()
