"""Verify the chat flashcard API stores cards and owns their review schedules."""

import json
from types import SimpleNamespace

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from saarthi_backend.main import app
from saarthi_backend.model import Base, User
from saarthi_backend.service import chat_service
from saarthi_backend.utils.jwt_utils import create_access_token


def auth(user_id):
    return {"Authorization": f"Bearer {create_access_token(str(user_id))}"}


@pytest_asyncio.fixture
async def flashcard_api(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'flashcards.sqlite').as_posix()}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as db:
        db.add_all([
            User(id=user_id, email=f"flashcard{user_id}@example.test", full_name=f"Student {user_id}", password_hash="unused", role="student")
            for user_id in (1, 2)
        ])
        await db.commit()
    monkeypatch.setattr(app.state, "db_session_factory", factory, raising=False)
    monkeypatch.setattr(app.state, "isolated_demo", False, raising=False)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_generate_list_and_review_saved_cards(flashcard_api, monkeypatch):
    content = "A baseband signal limited to B Hz requires a sampling rate above 2B."
    generated = [
        {"front": "What is the sampling rule?", "back": "Above 2B", "difficulty": "easy"},
        {"front": "What is B?", "back": "The highest signal frequency.", "difficulty": "medium"},
        {"front": "What is B?", "back": "Duplicate"},
        {"front": "Empty", "back": " "},
    ]

    async def fake_provider(**options):
        assert content in options["messages"][1]["content"]
        result = "Here are your cards:\n" + json.dumps({"cards": generated})
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=result))])

    monkeypatch.setattr(chat_service, "async_openai", lambda: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_provider))
    ))
    client = flashcard_api
    base = "/api/chat/flashcards"
    assert (await client.get(base)).status_code == 401
    response = await client.post(base + "/generate", headers=auth(1), json={"topic": "Sampling", "sourceText": content})
    assert response.status_code == 200, response.text
    cards = response.json()["cards"]
    assert [card["back"] for card in cards] == ["Above 2B", "The highest signal frequency."]
    assert (await client.get(base, headers=auth(1))).json() == {"cards": cards, "topics": ["Sampling"]}
    assert (await client.get(base, headers=auth(2))).json()["cards"] == []

    review = {"cardId": cards[0]["id"], "quality": 4, "currentInterval": 40, "currentEaseFactor": 9}
    denied = await client.post(base + "/review", headers=auth(2), json=review)
    assert denied.status_code == 404
    updated = await client.post(base + "/review", headers=auth(1), json=review)
    assert updated.status_code == 200
    schedule = updated.json()
    assert schedule["nextInterval"] == 6 and schedule["nextEaseFactor"] == 2.5

    generated.append({"front": "What is aliasing?", "back": "Different frequencies yield identical samples."})
    repeated = await client.post(base + "/generate", headers=auth(1), json={"topic": "Aliasing", "sourceText": content})
    assert repeated.status_code == 200
    library = (await client.get(base, headers=auth(1))).json()
    assert len(library["cards"]) == 3
    assert library["topics"] == ["Sampling", "Aliasing"]
    assert library["cards"][0]["nextReviewAt"] == schedule["nextReviewAt"]
    assert library["cards"][0]["id"] == cards[0]["id"]
    assert len((await client.get(base, headers=auth(1), params={"topic": "Aliasing"})).json()["cards"]) == 1


@pytest.mark.asyncio
async def test_isolated_demo_reports_generation_unavailable(flashcard_api, monkeypatch):
    monkeypatch.setattr(app.state, "isolated_demo", True)
    response = await flashcard_api.post("/api/chat/flashcards/generate", headers=auth(1), json={
        "topic": "Sampling", "sourceText": "The sampling theorem and frequency limits.",
    })
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "FLASHCARDS_UNAVAILABLE"
