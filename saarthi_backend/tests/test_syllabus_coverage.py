"""Syllabus coverage through real request sessions and existing submission routes."""

import asyncio

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from saarthi_backend.main import app
from saarthi_backend.model import Assignment, Base, Course, Enrollment, Material, Quiz, QuizQuestion, User, Video
from saarthi_backend.utils.jwt_utils import create_access_token

PATH = "/api/courses/1/syllabus/coverage"


def token(user):
    return {"Authorization": f"Bearer {create_access_token(str(user))}"}


def link(kind, resource, required=True):
    return {"kind": kind, "resourceId": resource, "required": required}


def unit(title, *activities, identity=None):
    return {"id": identity, "title": title, "description": "", "activities": list(activities)}


@pytest_asyncio.fixture
async def syllabus_api(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'syllabus.sqlite').as_posix()}")

    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as db:
        db.add_all([User(id=i, email=f"syllabus{i}@test.edu", full_name=f"Test {i}", password_hash="unused", role=role)
                    for i, role in enumerate(("teacher", "student", "student", "student", "teacher", "admin"), 1)])
        await db.flush()
        db.add_all([Course(id=1, title="DSP", code="DSP", instructor="Teacher", owner_id=1),
                    Course(id=2, title="Other", code="OTHER", instructor="Other", owner_id=5)])
        await db.flush()
        db.add_all([Enrollment(user_id=2, course_id=1), Enrollment(user_id=3, course_id=1),
                    Material(id=1, course_id=1, title="Sampling notes", type="link", url="https://example.test/sampling"),
                    Material(id=2, course_id=2, title="Other course notes", type="link", url="https://example.test/other"),
                    Material(id=3, course_id=1, title="Placeholder reading", type="link", url=""),
                    Video(id=1, course_id=1, title="Optional example", url="https://example.test/lesson.mp4"),
                    Assignment(id=1, course_id=1, title="Earlier homework", due_date="2026-12-01"),
                    Quiz(id=1, course_id=1, title="Sampling quiz"), Quiz(id=2, course_id=1, title="Empty quiz"),
                    Quiz(id=3, title="Unassigned legacy quiz")])
        await db.flush()
        db.add(QuizQuestion(quiz_id=1, question_text="What is the Nyquist multiplier?", options_json='["1", "2"]', correct_index=1))
        await db.commit()
    previous = getattr(app.state, "db_session_factory", None)
    app.state.db_session_factory = factory
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client
    finally:
        app.state.db_session_factory = previous
        await engine.dispose()


async def save(client, version, units, user=1):
    return await client.put(PATH, headers=token(user), json={"version": version, "units": units})


async def checkoff(client, kind, completed, identity=1, user=2):
    return await client.put(f"{PATH}/completion/{kind}/{identity}", headers=token(user), json={"completed": completed})


@pytest.mark.asyncio
async def test_completion_from_existing_submissions_and_independent_checkoffs(syllabus_api):
    client = syllabus_api
    student_a, student_b = token(2), token(3)
    assignment = "/api/courses/1/assignments/1"
    assert (await client.post(f"{assignment}/submit", headers=student_a, json={})).status_code == 200
    initial = await save(client, 0, [unit("Sampling", link("reading", 1), link("quiz", 1)),
                                     unit("Practice", link("assignment", 1), link("video", 1, False))])
    assert initial.status_code == 200, initial.text
    initial = initial.json()
    assert initial["version"] == 1
    assert initial["units"][0]["activities"][1]["href"] == "/courses/1?tab=practice&quiz=1&from=syllabus"
    assert (await client.get(PATH, headers=student_a)).json()["progress"] == {"completed": 1, "required": 3, "percent": 33}
    assert (await checkoff(client, "video", True)).json()["progress"]["completed"] == 1
    assert (await checkoff(client, "reading", True)).json()["nextActivity"]["kind"] == "quiz"
    assert (await checkoff(client, "reading", True)).json()["progress"]["completed"] == 2
    assert (await checkoff(client, "quiz", True)).status_code == 422
    attempt = await client.post("/api/quizzes/1/attempts", headers=student_a)
    attempt_id = attempt.json()["id"]
    assert (await client.get(PATH, headers=student_a)).json()["progress"]["completed"] == 2
    submit_url = f"/api/quizzes/1/attempts/{attempt_id}/submit"
    answer = await client.post(submit_url, headers=student_a, json={"answers": []})
    assert answer.json()["score"] == 0
    assert (await client.post(submit_url, headers=student_a, json={"answers": []})).status_code == 400
    assert (await client.get(PATH, headers=student_a)).json()["progress"]["percent"] == 100
    assert (await client.get(PATH, headers=student_b)).json()["progress"]["completed"] == 0
    assert (await checkoff(client, "reading", True, user=3)).json()["progress"]["completed"] == 1
    report = (await client.get(f"{PATH}/report", headers=token(1))).json()
    assert report["enrolled"] == 2 and report["fullyComplete"] == 1
    assert [row["progress"]["completed"] for row in report["students"]] == [3, 1]
    assert report["students"][1]["units"][1]["remaining"] == ["Earlier homework"]

    practice_id = initial["units"][1]["id"]
    sampling_id = initial["units"][0]["id"]
    reordered = await save(client, 1, [unit("Practice renamed", link("video", 1), link("assignment", 1), identity=practice_id),
                                       unit("Sampling", link("quiz", 1), link("reading", 1, False), identity=sampling_id)])
    assert reordered.status_code == 200, reordered.text
    student = (await client.get(PATH, headers=student_a)).json()
    assert student["progress"]["percent"] == 100
    assert student["units"][1]["activities"][1]["complete"] is True
    assert (await checkoff(client, "video", False)).json()["nextActivity"]["kind"] == "video"
    assert (await checkoff(client, "video", False)).json()["progress"]["percent"] == 67
    empty = await save(client, 2, [unit("Optional", link("reading", 1, False), identity=sampling_id)])
    assert empty.json()["progress"]["percent"] is None


@pytest.mark.asyncio
async def test_permissions_validation_conflict_and_unavailable_links(syllabus_api):
    client = syllabus_api
    assert (await client.get(PATH)).status_code == 401
    assert (await client.get(PATH, headers=token(4))).status_code == 403
    assert (await client.get(PATH, headers=token(5))).status_code == 403
    assert (await client.get(f"{PATH}/report", headers=token(2))).status_code == 403
    assert (await client.get(f"{PATH}/activities", headers=token(2))).status_code == 403
    assert (await save(client, 0, [], 2)).status_code == 403
    assert (await checkoff(client, "reading", True, user=1)).status_code == 403
    assert (await checkoff(client, "reading", True, user=4)).status_code == 403
    for item in (link("reading", 2), link("reading", 3), link("quiz", 2)):
        assert (await save(client, 0, [unit("Invalid", item)])).status_code == 422
    assert (await save(client, 0, [unit("Repeat", link("reading", 1), link("reading", 1))])).status_code == 422
    assert (await save(client, 0, [unit("Foreign unit", identity=1000)])).status_code == 422
    valid = await save(client, 0, [unit("Notes", link("reading", 1))], user=6)
    assert valid.status_code == 200, valid.text
    assert (await save(client, 0, [])).status_code == 409
    assert (await client.put(f"{PATH}/completion/reading/1", headers=token(2), json={"completed": True, "userId": 3})).status_code == 422
    assert (await checkoff(client, "reading", True)).json()["progress"]["percent"] == 100
    assert (await client.delete("/api/courses/1/materials/1", headers=token(1))).status_code == 204
    missing = (await client.get(PATH, headers=token(2))).json()
    assert missing["nextActivity"]["href"] is None and missing["nextActivity"]["title"] == "Sampling notes"
    assert missing["progress"] == {"completed": 0, "required": 1, "percent": 0}
    assert (await checkoff(client, "reading", True)).status_code == 409
    existing_id = valid.json()["units"][0]["id"]
    retained = await save(client, 1, [unit("Rename pending repair", link("reading", 1), identity=existing_id)])
    assert retained.status_code == 200, retained.text
    repaired = await save(client, 2, [unit("Optional only", link("video", 1, False), identity=existing_id)])
    assert repaired.json()["progress"]["required"] == 0
    report = (await client.get("/api/courses/2/syllabus/coverage/report", headers=token(5))).json()
    assert report["enrolled"] == 0 and report["students"] == []


@pytest.mark.asyncio
async def test_concurrent_save_and_repeated_updates(syllabus_api):
    client = syllabus_api
    responses = await asyncio.gather(save(client, 0, [unit("First", link("reading", 1))]),
                                     save(client, 0, [unit("Second", link("reading", 1))]))
    assert sorted(response.status_code for response in responses) == [200, 409]
    responses = await asyncio.gather(checkoff(client, "reading", True), checkoff(client, "reading", True))
    assert all(response.status_code == 200 and response.json()["progress"]["completed"] == 1 for response in responses)
