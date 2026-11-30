"""Saved flashcards and their per-student review schedules."""

from datetime import datetime

from sqlalchemy import DateTime, Double, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from saarthi_backend.model.context_model import Base


class FlashcardRecord(Base):
    __tablename__ = "saarthi_flashcards"
    __table_args__ = (Index("ix_saarthi_flashcards_user_next", "user_id", "next_review_at"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("saarthi_users.id", ondelete="CASCADE"), nullable=False)
    topic: Mapped[str] = mapped_column(String(255), nullable=False)
    front: Mapped[str] = mapped_column(Text, nullable=False)
    back: Mapped[str] = mapped_column(Text, nullable=False)
    difficulty: Mapped[str] = mapped_column(String(16), nullable=False, server_default="medium")
    interval: Mapped[int] = mapped_column(nullable=False, server_default="1")
    ease_factor: Mapped[float] = mapped_column(Double, nullable=False, server_default="2.5")
    next_review_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
