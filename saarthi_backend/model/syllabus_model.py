"""Ordered course syllabi and explicit learning activity checkoffs."""

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, ForeignKeyConstraint, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from .context_model import Base


class CourseSyllabus(Base):
    __tablename__ = "saarthi_course_syllabi"

    course_id: Mapped[int] = mapped_column(ForeignKey("saarthi_courses.id", ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(server_default=text("0"))


class SyllabusUnit(Base):
    __tablename__ = "saarthi_syllabus_units"
    __table_args__ = (UniqueConstraint("id", "course_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    course_id: Mapped[int] = mapped_column(ForeignKey("saarthi_course_syllabi.course_id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text)
    position: Mapped[int]


class SyllabusActivity(Base):
    __tablename__ = "saarthi_syllabus_activities"
    __table_args__ = (
        ForeignKeyConstraint(["unit_id", "course_id"], ["saarthi_syllabus_units.id", "saarthi_syllabus_units.course_id"], ondelete="CASCADE"),
        UniqueConstraint("course_id", "kind", "resource_id"),
        CheckConstraint("kind IN ('reading', 'video', 'quiz', 'assignment')"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    unit_id: Mapped[int] = mapped_column(index=True)
    course_id: Mapped[int]
    kind: Mapped[str] = mapped_column(String(12))
    resource_id: Mapped[int]
    last_known_title: Mapped[str] = mapped_column(String(255))
    required: Mapped[bool] = mapped_column(Boolean)
    position: Mapped[int]


class SyllabusCheckoff(Base):
    """A checkoff belongs to the student and original resource, even if its syllabus link is removed."""

    __tablename__ = "saarthi_syllabus_checkoffs"
    __table_args__ = (CheckConstraint("kind IN ('reading', 'video')"),)

    course_id: Mapped[int] = mapped_column(ForeignKey("saarthi_course_syllabi.course_id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("saarthi_users.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(12), primary_key=True)
    resource_id: Mapped[int] = mapped_column(primary_key=True)
