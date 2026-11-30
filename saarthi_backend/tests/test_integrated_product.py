"""Verify integrated course review, coding and platform reporting tenants."""
from datetime import datetime, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from saarthi_backend.deps import get_current_user, get_db
from saarthi_backend.main import app
from saarthi_backend.model import ChatMessage, Conversation, Course, Enrollment, User
from saarthi_backend.service import indexing_service, review_service


@pytest_asyncio.fixture
async def accounts(db_session, monkeypatch):
    roles = ("teacher", "teacher", "student", "student", "admin", "admin", "admin")
    people = {i: User(id=i, email=f"qa{i}@example.test", password_hash="unused", full_name=f"User {i}", role=role)
              for i, role in enumerate(roles, 1)}
    db_session.add_all(people.values())
    await db_session.flush()
    db_session.add(Course(id=11, code="DSP", title="Signals", owner_id=1, instructor="Teacher"))
    await db_session.flush()
    db_session.add_all([Enrollment(course_id=11, user_id=3), Enrollment(course_id=11, user_id=4),
                        Conversation(id=21, user_id=3, course_id=11, title="Sampling")])
    await db_session.flush()
    db_session.add(ChatMessage(id=31, conversation_id=21, course_id=11, role="user", content="What is sampling?"))
    await db_session.flush()
    db_session.add(ChatMessage(
        id=32, conversation_id=21, course_id=11, reply_to_id=31, role="assistant", content="Saved answer.",
        rating="down", first_rated_at=datetime(2026, 10, 11, tzinfo=timezone.utc),
    ))
    await db_session.commit()

    async def get_test_db():
        yield db_session

    async def fake_index(review):
        return False

    monkeypatch.setattr(review_service, "index_correction", fake_index)

    def client_as(identity):
        app.dependency_overrides[get_db] = get_test_db
        app.dependency_overrides[get_current_user] = lambda: people[identity]
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    yield client_as
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_review_request_and_correction_use_the_original_conversation(accounts):
    submission = {"messageId": 32, "concern": "Can you check the sampling rule?"}
    async with accounts(4) as other_student:
        assert (await other_student.post("/api/reviews/requests", json=submission)).status_code == 404
    async with accounts(3) as student:
        for _ in range(2):
            assert (await student.post("/api/reviews/requests", json=submission)).status_code == 201
    async with accounts(2) as other_teacher:
        assert (await other_teacher.get("/api/reviews", params={"courseId": 11})).status_code == 403
    async with accounts(1) as teacher:
        data = (await teacher.get("/api/reviews", params={"courseId": 11})).json()
        assert data["total"] == 1
        assert data["items"][0]["studentConcern"] == submission["concern"]
        identity = data["items"][0]["id"]
        correction = await teacher.post(f"/api/reviews/{identity}/correct", json={
            "correction": "Use more than twice the highest frequency.", "sourceReference": "Lecture 2, page 4",
        })
        assert correction.status_code == 200
    async with accounts(3) as student:
        data = (await student.get("/api/reviews/requests", params={"conversationId": 21})).json()
        assert data[0]["status"] == "corrected"
        assert data[0]["sourceReference"] == "Lecture 2, page 4"
        notices = (await student.get("/api/notifications")).json()["items"]
        assert notices[0]["link"] == "/chat?conversation=21&answer=32"


@pytest.mark.asyncio
async def test_instructor_feedback_targets_the_submitted_version(accounts):
    base = "/api/product/solutions"
    content = {"courseId": 11, "title": "Sampling lab", "language": "python", "code": "print(1)"}
    async with accounts(3) as student:
        draft = await student.post(base, json={**content, "status": "draft"})
        submitted = await student.post(base, json={**content, "status": "submitted"})
        assert draft.status_code == submitted.status_code == 201
        version = submitted.json()["id"]
    async with accounts(2) as other_teacher:
        assert (await other_teacher.get(base)).json() == []
        assert (await other_teacher.post(f"{base}/{version}/feedback", json={"comment": "Check"})).status_code == 403
    async with accounts(1) as teacher:
        assert [row["id"] for row in (await teacher.get(base)).json()] == [version]
        assert (await teacher.post(f"{base}/{version}/feedback", json={"comment": "Good work."})).status_code == 200
    async with accounts(3) as student:
        items = (await student.get(base)).json()
        assert items[0]["data"]["feedback"][0]["comment"] == "Good work."
        assert items[1]["data"]["status"] == "draft"


@pytest.mark.asyncio
async def test_admin_feedback_is_date_scoped_and_small_benchmarks_remain_pending(accounts):
    async with accounts(1) as teacher:
        assert (await teacher.get("/api/product/feedback-summary")).status_code == 403
        assert (await teacher.get("/api/product/evaluations")).status_code == 403
    async with accounts(5) as admin:
        summary = (await admin.get("/api/product/feedback-summary", params={"start": "2026-10-11", "end": "2026-10-11"})).json()
        assert summary["daily"] == [{"date": "2026-10-11", "helpful": 0, "notHelpful": 1}]
        assert "Saved answer." not in str(summary)
        empty = (await admin.get("/api/product/feedback-summary", params={"start": "2026-10-12"})).json()
        assert empty["sampleSize"] == 0 and empty["helpfulRate"] is None
        created = await admin.post("/api/product/evaluations", json={
            "title": "Pilot", "commit": "abcd123", "dataset": "Course set", "model": "Tutor",
            "cases": [{"id": "one", "question": "What is sampling?", "answer": "Answer",
                       "reference": "Course notes", "module": "Sampling", "level": "recall"}],
        })
        assert created.status_code == 201
        case = f"/api/product/evaluations/{created.json()['id']}/cases/one"
        assert (await admin.post(f"{case}/review", json={"verdict": "correct"})).status_code == 200
    async with accounts(6) as reviewer:
        assert (await reviewer.post(f"{case}/review", json={"verdict": "incorrect"})).status_code == 200
        assert (await reviewer.post(f"{case}/adjudicate", json={"verdict": "correct", "rationale": "Notes"})).status_code == 409
    async with accounts(7) as adjudicator:
        assert (await adjudicator.post(f"{case}/adjudicate", json={"verdict": "correct", "rationale": "Notes"})).status_code == 200
        evidence = (await adjudicator.get("/api/product/evaluations")).json()
        assert evidence[0]["metrics"]["accuracy"]["value"] is None


def test_failed_replacement_status_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(indexing_service, "_KB_ROOT", tmp_path)
    monkeypatch.setattr(indexing_service, "_status", {})
    index = tmp_path / "11" / "vector_store"
    index.mkdir(parents=True)
    for name in ("index.faiss", "index.pkl"):
        (index / name).touch()
    indexing_service._write_meta(index, {"materials": {"42": {"chunks": 3, "indexed_at": 1}}})
    indexing_service._set_status(42, "error", "Replacement failed", course_id=11)
    indexing_service._status.clear()
    data = indexing_service.get_material_index_status(11, 42)
    assert data["status"] == "error" and data["previousIndex"]["chunks"] == 3
