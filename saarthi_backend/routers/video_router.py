"""Videos, progress, notes (under /api/videos)."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi_backend.deps import get_current_user, get_db, get_pagination
from saarthi_backend.model import User, Video, VideoComment
from saarthi_backend.schema.common_schemas import PaginatedResponse, PaginationParams
from saarthi_backend.schema.course_schemas import StreamCommentCreate
from saarthi_backend.schema.video_schemas import (
    VideoCommentResponse,
    VideoCreate,
    VideoNoteCreate,
    VideoNoteResponse,
    VideoProgressResponse,
    VideoProgressUpdate,
    VideoResponse,
    VideoTranscriptUpload,
)
from saarthi_backend.service import course_service, video_service
from saarthi_backend.service.access_scope import allowed_course_ids
from saarthi_backend.utils.exceptions import ForbiddenError, NotFoundError, ValidationError

router = APIRouter(prefix="/videos", tags=["videos"])


def _video_to_response(v):
    return VideoResponse(
        id=str(v.id),
        courseId=str(v.course_id) if v.course_id else None,
        title=v.title,
        description=v.description,
        durationSeconds=v.duration_seconds,
        thumbnailUrl=v.thumbnail_url,
        url=v.url,
        embedUrl=v.embed_url,
        chaptersJson=v.chapters_json,
        sortOrder=v.sort_order,
        hasTranscript=bool(v.transcript_text),
        topic=v.topic,
    )


def _progress_to_response(p):
    return VideoProgressResponse(
        positionSeconds=p.position_seconds,
        completed=p.completed,
        updatedAt=p.updated_at.isoformat() if p.updated_at else "",
    )


def _note_to_response(n):
    return VideoNoteResponse(
        id=str(n.id),
        videoId=str(n.video_id),
        timeSeconds=n.time_seconds,
        text=n.text,
        createdAt=n.created_at.isoformat() if n.created_at else "",
    )


async def _require_editor(db: AsyncSession, user: User, course_id: int | None) -> None:
    course = await course_service.get_course(db, course_id) if course_id is not None else None
    if course_id is not None and course is None:
        raise NotFoundError("Course not found.")
    if user.role != "admin" and not (user.role == "teacher" and course and course.owner_id == user.id):
        raise ForbiddenError("Only an authorized instructor can manage this video.")


async def _require_video(
    db: AsyncSession, user: User, video_id: int, *, edit: bool = False,
) -> Video:
    video = await video_service.get_video(db, video_id)
    if video is None:
        raise NotFoundError("Video not found.")
    if edit:
        await _require_editor(db, user, video.course_id)
    else:
        course_ids = await allowed_course_ids(db, user)
        if course_ids is not None and video.course_id not in course_ids:
            raise NotFoundError("Video not found.")
    return video


@router.get("", response_model=PaginatedResponse[VideoResponse])
async def list_videos(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
    pagination: Annotated[PaginationParams, Depends(get_pagination)],
    course_id: int | None = None,
):
    """List videos, optionally filtered by course_id (paginated)."""
    course_ids = await allowed_course_ids(db, user)
    if course_id is not None and course_ids is not None and course_id not in course_ids:
        raise ForbiddenError("Join this course to see its videos.")
    videos, total = await video_service.list_videos(
        db, course_id=course_id, limit=pagination.limit, offset=pagination.offset, allowed_courses=course_ids,
    )
    return PaginatedResponse(
        items=[_video_to_response(v) for v in videos],
        total=total,
        limit=pagination.limit,
        offset=pagination.offset,
    )


@router.delete("/{video_id}", status_code=204)
async def delete_video(
    video_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete video (admin/teacher). Must be declared before GET for same path."""
    existing = await _require_video(db, user, video_id, edit=True)
    course_id = existing.course_id
    deleted = await video_service.delete_video(db, video_id)
    if not deleted:
        raise NotFoundError("Video not found.", details=None)
    from saarthi_backend.service.indexing_service import delete_video_transcript_index
    delete_video_transcript_index(video_id, course_id=course_id)
    await db.commit()


@router.get("/{video_id}", response_model=VideoResponse)
async def get_video(
    video_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get a video visible to the current user."""
    return _video_to_response(await _require_video(db, user, video_id))


@router.post("", response_model=VideoResponse, status_code=201)
async def create_video(
    body: VideoCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Create video (admin/teacher)."""
    await _require_editor(db, user, body.courseId)
    v = await video_service.create_video(
        db,
        title=body.title,
        url=body.url,
        duration_seconds=body.durationSeconds,
        course_id=body.courseId,
        description=body.description,
        thumbnail_url=body.thumbnailUrl,
        embed_url=body.embedUrl,
        chapters_json=body.chaptersJson,
        sort_order=body.sortOrder,
    )
    v.topic = body.topic or None
    if body.courseId:
        await course_service.create_stream_item(
            db,
            course_id=body.courseId,
            description=v.title,
            author=user.full_name or "Instructor",
            type="video",
            resource_id=v.id,
            title=f"{user.full_name or 'Instructor'} posted a new video lecture:",
        )
        await course_service.notify_course_students(
            db, body.courseId, "video", "New video lecture", v.title,
            link=f"/courses/{body.courseId}/videos/{v.id}",
        )
    await db.commit()
    # Auto-fetch YouTube transcript in background — no admin action needed
    from saarthi_backend.service.indexing_service import auto_index_youtube_video
    auto_index_youtube_video(v.id, v.title, v.url or "", v.embed_url, course_id=v.course_id)
    return _video_to_response(v)


# ----- Transcript -----

@router.post("/{video_id}/transcript", status_code=200)
async def upload_transcript(
    video_id: int,
    body: VideoTranscriptUpload,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Upload / replace a video transcript (admin/teacher). Triggers background FAISS indexing."""
    video = await _require_video(db, user, video_id, edit=True)
    video.transcript_text = body.transcriptText
    await db.commit()
    from saarthi_backend.service.indexing_service import index_video_transcript_background
    index_video_transcript_background(video_id, video.title, body.transcriptText, course_id=video.course_id)
    return {"status": "indexing", "videoId": video_id}


# ----- Progress -----

@router.get("/{video_id}/progress", response_model=VideoProgressResponse)
async def get_progress(
    video_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Get current user's watch progress for video."""
    await _require_video(db, user, video_id)
    prog = await video_service.get_progress(db, user.id, video_id)
    if not prog:
        return VideoProgressResponse(positionSeconds=0, completed=False, updatedAt="")
    return _progress_to_response(prog)


@router.put("/{video_id}/progress", response_model=VideoProgressResponse)
async def update_progress(
    video_id: int,
    body: VideoProgressUpdate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Upsert watch progress."""
    await _require_video(db, user, video_id)
    prog = await video_service.upsert_progress(
        db,
        user.id,
        video_id,
        position_seconds=body.positionSeconds,
        completed=body.completed,
    )
    await db.commit()
    return _progress_to_response(prog)


# ----- Notes -----

@router.get("/{video_id}/notes", response_model=list[VideoNoteResponse])
async def list_notes(
    video_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """List current user's notes for video."""
    await _require_video(db, user, video_id)
    notes = await video_service.list_video_notes(db, user.id, video_id)
    return [_note_to_response(n) for n in notes]


@router.post("/{video_id}/notes", response_model=VideoNoteResponse, status_code=201)
async def create_note(
    video_id: int,
    body: VideoNoteCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Add note at timestamp."""
    await _require_video(db, user, video_id)
    n = await video_service.create_video_note(
        db, user.id, video_id, time_seconds=body.timeSeconds, text=body.text
    )
    await db.commit()
    return _note_to_response(n)


@router.delete("/{video_id}/notes/{note_id}", status_code=204)
async def delete_note(
    video_id: int,
    note_id: int,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
):
    """Delete own note."""
    await _require_video(db, user, video_id)
    deleted = await video_service.delete_video_note(db, note_id, user.id, video_id)
    if deleted:
        await db.commit()
    return None


def _comment_response(comment: VideoComment) -> VideoCommentResponse:
    return VideoCommentResponse(id=str(comment.id), userId=str(comment.user_id), author=comment.author,
                                body=comment.body, createdAt=comment.created_at.isoformat())


@router.get('/{video_id}/comments', response_model=list[VideoCommentResponse])
async def video_comments(video_id: int, user: Annotated[User, Depends(get_current_user)], db: Annotated[AsyncSession, Depends(get_db)]):
    video = await _require_video(db, user, video_id)
    if video.course_id is None:
        raise NotFoundError('Discussion is only available for course videos.')
    comments = (await db.scalars(select(VideoComment).where(VideoComment.video_id == video_id)
                                 .order_by(VideoComment.created_at, VideoComment.id))).all()
    return [_comment_response(comment) for comment in comments]


@router.post('/{video_id}/comments', response_model=VideoCommentResponse, status_code=201)
async def post_video_comment(video_id: int, body: StreamCommentCreate, user: Annotated[User, Depends(get_current_user)],
                             db: Annotated[AsyncSession, Depends(get_db)]):
    video = await _require_video(db, user, video_id)
    if video.course_id is None:
        raise NotFoundError('Discussion is only available for course videos.')
    message = body.body.strip()
    if not message:
        raise ValidationError('Write a comment before posting.')
    comment = VideoComment(video_id=video_id, user_id=user.id, author=user.full_name, body=message)
    db.add(comment)
    await db.flush()
    await db.refresh(comment)
    response = _comment_response(comment)
    await db.commit()
    return response


@router.delete('/{video_id}/comments/{comment_id}', status_code=204)
async def remove_video_comment(video_id: int, comment_id: int, user: Annotated[User, Depends(get_current_user)],
                               db: Annotated[AsyncSession, Depends(get_db)]):
    video = await _require_video(db, user, video_id)
    if video.course_id is None:
        raise NotFoundError('Discussion is only available for course videos.')
    comment = await db.get(VideoComment, comment_id)
    if not comment or comment.video_id != video_id:
        raise NotFoundError('Comment not found.')
    if comment.user_id != user.id:
        await _require_editor(db, user, video.course_id)
    await db.delete(comment)
    await db.commit()
