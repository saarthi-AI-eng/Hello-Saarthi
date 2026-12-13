"""Chat feature service: conversations, messages, study plan, socratic mode,
concept graph, exam prediction."""
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone

from openai import BadRequestError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from saarthi_backend.ai import run_chat, run_document_chat, run_video_chat
from saarthi_backend.dao import ChatMessageDAO, ConversationDAO
from saarthi_backend.model import ChatMessage, Conversation, FlashcardRecord, User
from saarthi_backend.schema.chat_schemas import (
    ConceptGraphResponse,
    ConceptNode,
    ExamPredictionRequest,
    ExamPredictionResponse,
    ExamPredictionTopic,
    Flashcard,
    FlashcardDeckRequest,
    FlashcardDeckResponse,
    FlashcardListResponse,
    FlashcardReviewRequest,
    FlashcardReviewResponse,
    SocraticChallengeRequest,
    SocraticChallengeResponse,
    StudyPlanDayBlock,
    StudyPlanQuizScore,
    StudyPlanRequest,
    StudyPlanResponse,
)

from saarthi_backend.utils.exceptions import AIServiceError, NotFoundError

logger = logging.getLogger(__name__)

from src.utils.llm import async_openai, chat_model_name


_UNSCOPED_PORTION_REQUEST = re.compile(
    r"(?:(?:can|could|would) you )?(?:please )?"
    r"(?:(?:tell|show|give|list)(?: me)? |(?:what is|what's) )?"
    r"(?:(?:the|my) )?(?:(?:whole|full|entire|complete|exam|course) )?"
    r"(?:portion|syllabus|curriculum)"
    r"(?: for (?:(?:the|my) )?(?:exam|test|class|course))?(?: please)?"
)


def portion_clarification(question: str) -> str | None:
    """Ask for the subject of a syllabus request that names no scope."""
    normalized = " ".join(question.lower().strip(" .?!,\r\n\t").split())
    if _UNSCOPED_PORTION_REQUEST.fullmatch(normalized):
        return "Which subject, exam, or module do you mean? For example, ‘DSP midterm’ or ‘Probability Module 1’."
    return None


def _clean(text: str | None, names: list[str] | None = None) -> str:
    """Strip student PII (name, email, phone, roll number) from free text before an LLM sees it."""
    from src.safety.guard import scrub_pii

    return scrub_pii(text, names)[0] if text else (text or "")


def _kb_excerpts(query: str, course_id: int | None = None) -> str:
    """Ground study tools in retrieve(). Empty string if nothing indexed."""
    try:
        from src.tools.retrieve import retrieve, chunks_as_prompt
        chunks = retrieve(query, course_id=course_id, k=5)
        return chunks_as_prompt(chunks)
    except Exception:
        return ""


async def create_conversation(db: AsyncSession, user_id: int, title: str = "New Chat", course_id: int | None = None) -> Conversation:
    return await ConversationDAO.create(db, user_id, title=title, course_id=course_id)


async def list_conversations(
    db: AsyncSession, user_id: int, limit: int = 20, offset: int = 0, *,
    topic: str | None = None, on_date: date | None = None,
) -> tuple[list[Conversation], int]:
    return await ConversationDAO.list_by_user(db, user_id, limit=limit, offset=offset, topic=topic, on_date=on_date)


async def get_conversation(
    db: AsyncSession, conversation_id: int, user_id: int
) -> tuple[Conversation | None, list[ChatMessage]]:
    c = await ConversationDAO.get_by_id(db, conversation_id, user_id)
    if not c:
        return None, []
    messages = await ChatMessageDAO.list_by_conversation(db, conversation_id)
    return c, messages


async def update_conversation_title(
    db: AsyncSession, conversation_id: int, user_id: int, title: str
) -> Conversation | None:
    return await ConversationDAO.update_title(db, conversation_id, user_id, title)


async def delete_conversation(db: AsyncSession, conversation_id: int, user_id: int) -> bool:
    return await ConversationDAO.delete(db, conversation_id, user_id)


def _fetch_faiss_context(query: str, material_title: str, course_id: int | None = None) -> str:
    """Search FAISS indexes for chunks relevant to the query + material title.
    Priority:
    1. Per-course index (knowledge_base/courses/<course_id>/vector_store) — exact material match
    2. Global agent indexes — fallback to HMA corpus
    """
    try:
        from src.tools.retrieve import retrieve, chunks_as_prompt
        chunks = retrieve(query, course_id=course_id, material_title=material_title)
        return chunks_as_prompt(chunks)
    except Exception:
        return ""


def _apply_document_context(
    message: str,
    context_material_title: str | None,
    course_id: int | None = None,
) -> tuple[str, bool]:
    """Enrich prompt with real FAISS chunks from the viewed document.
    Returns (enriched_prompt, is_grounded) where is_grounded=True means
    the prompt contains actual indexed document excerpts and should be
    answered with run_document_chat (bypassing LangGraph corpus agents).
    """
    if not context_material_title or not context_material_title.strip():
        return message, False
    title = context_material_title.strip()
    kb_context = _fetch_faiss_context(message, title, course_id=course_id)
    if kb_context:
        prompt = (
            f'The student is viewing the course document "{title}".\n\n'
            f"Course excerpts:\n{kb_context}\n\n"
            f"<student_question>\n{message}\n</student_question>"
        )
        return prompt, True
    # Grounding rule (DEC-1): nothing indexed for this document -> no answer from general knowledge.
    return f'"{title}" has no indexed content yet. Question: {message}', False


def _apply_video_context(
    message: str,
    video_id: int | None,
    video_title: str | None,
) -> tuple[str, bool]:
    """Enrich prompt with FAISS chunks from the video's indexed transcript.
    Returns (enriched_prompt, is_grounded). Same pattern as _apply_document_context
    but reads from knowledge_base/videos/<video_id>/ instead of courses.
    """
    if not video_id or not video_title:
        return message, False
    from src.tools.retrieve import retrieve, chunks_as_prompt
    kb_context = chunks_as_prompt(retrieve(message, video_id=video_id, material_title=video_title))
    if kb_context:
        prompt = (
            f'The student is watching the video lecture "{video_title}".\n\n'
            f"Transcript excerpts:\n{kb_context}\n\n"
            f"<student_question>\n{message}\n</student_question>"
        )
        return prompt, True
    return f'"{video_title}" has no indexed transcript yet. Question: {message}', False


async def _kb_chat_reply(message: str, history: list[dict]) -> str | None:
    """Answer from the Gemini knowledge-base index (src/knowledge_base/gemini_rag.py).

    Default for now: Gemini answers whenever its index is built. Once our own model is deployed,
    set CHAT_SOURCE=core and chat goes through the Saarthi AI core instead. Returns None to use the
    AI core (CHAT_SOURCE=core, or the Gemini index is missing).

    Why the AI core should take over once our model is deployed (AI team, Nov 2026): this path skips the core's course scoping
    (one index serves every course), the coverage gate, Socratic hints, the cache and token budget,
    the injection guard, the instructor review queue and traces, and it sends questions to an
    external free-tier API, which shows quota errors under load. The AI core runs on our own
    model (qwen3-saarthi-14b, fine-tuned on the course lectures; any OpenAI-compatible model
    works), so it costs nothing per question and keeps course data on our servers. Gemini can
    still be used behind the core as a Tier 2 model (CLOUD_CHAT_MODEL / CLOUD_BASE_URL).
    The text passed in is already PII-scrubbed. Sources are appended as "[Source: file, p.N]".
    """
    import os
    from fastapi.concurrency import run_in_threadpool
    from src.knowledge_base import gemini_rag

    if os.environ.get("CHAT_SOURCE", "gemini").strip().lower() in ("core", "legacy") or not gemini_rag.index_ready():
        return None
    # Strip earlier source lines so they do not crowd the model's context.
    clean = [
        {"role": m["role"], "content": m["content"].split("\n\n**Sources**")[0]}
        for m in history
    ]
    try:
        result = await run_in_threadpool(lambda: gemini_rag.answer(message.strip(), 5, clean))
    except Exception as e:  # noqa: BLE001 - Gemini quota / overload / key errors
        logger.warning("KB chat failed: %s", e)
        msg = str(e)
        if "429" in msg or "quota" in msg.lower():
            return "The Gemini free-tier limit was reached. Wait a minute and ask again."
        if "503" in msg or "overloaded" in msg.lower() or "high demand" in msg.lower():
            return "Gemini is busy right now. Ask again in a few seconds."
        return "I could not reach Gemini to answer from the notes. Check the API key settings."
    lines = []
    for s in result["sources"]:
        name = (s.get("sourceFile") or "Notes").split("/")[-1]
        page = f", p.{s['page']}" if s.get("page") else ""
        lines.append(f"[{s['n']}] [Source: {name}{page}]")
    return result["answer"].strip() + ("\n\n**Sources**\n" + "\n".join(lines) if lines else "")


async def send_message(
    db: AsyncSession,
    conversation_id: int,
    user_id: int,
    message: str,
    context_material_title: str | None = None,
    course_id: int | None = None,
) -> tuple[ChatMessage, ChatMessage] | None:
    conv = await ConversationDAO.get_by_id(db, conversation_id, user_id)
    if not conv:
        return None
    existing = await ChatMessageDAO.list_by_conversation(db, conversation_id)
    history = [{"role": m.role, "content": m.content} for m in existing if m.course_id == course_id]
    # The signed-in student's own name is scrubbed too (a name typed without "my name is" is otherwise kept).
    from saarthi_backend.model import User

    owner = await db.get(User, user_id)
    names = [owner.full_name] if owner is not None and getattr(owner, "full_name", None) else None
    history = [{"role": h["role"], "content": _clean(h["content"], names)} for h in history]
    # Gemini knowledge-base path by default; the Saarthi AI core when CHAT_SOURCE=core (see _kb_chat_reply).
    # Either way the message and history are PII-scrubbed first.
    clean_message = _clean(message, names)
    clarification = portion_clarification(clean_message) if course_id is None and not context_material_title else None
    kb_reply = (clarification or await _kb_chat_reply(clean_message, history)) if course_id is None else None
    from src.orchestrator.topics import topic_of

    topic = "General" if course_id is not None or clarification else topic_of(clean_message)[:128]
    shared_query = None
    if course_id is not None:
        from src.safety.guard import check_injection

        if not check_injection(clean_message):
            shared_query = " ".join(clean_message.split())[:2000]
        assistant_content = await stateless_message(
            clean_message, history, context_material_title=context_material_title, course_id=course_id,
        )
    elif kb_reply is not None:
        assistant_content = kb_reply
    else:
        prompt_for_ai, is_grounded = _apply_document_context(clean_message, context_material_title, course_id=course_id)
        history.append({"role": "user", "content": prompt_for_ai})
        if is_grounded:
            assistant_content = await run_document_chat(prompt_for_ai, history[:-1])
        else:
            assistant_content = await run_chat(prompt_for_ai, history, mind_mode=False)
    user_msg = await ChatMessageDAO.create(db, conversation_id, "user", message, course_id=course_id,
                                          topic=topic, shared_query=shared_query)
    assistant_msg = await ChatMessageDAO.create(db, conversation_id, "assistant", assistant_content, course_id=course_id,
                                               topic=topic, reply_to_id=user_msg.id)
    if len(existing) == 0:
        title = (message.strip()[:200] + "…") if len(message.strip()) > 200 else message.strip()
        await ConversationDAO.update_title(db, conversation_id, user_id, title or "New Chat")
    await ConversationDAO.touch(db, conversation_id)
    return user_msg, assistant_msg


async def stateless_message(
    message: str,
    conversation_history: list[dict],
    mind_mode: bool = False,
    context_material_title: str | None = None,
    course_id: int | None = None,
    context_video_id: int | None = None,
    context_video_title: str | None = None,
) -> str:
    import time as _time
    from fastapi.concurrency import run_in_threadpool
    from saarthi_backend.ai.adapter import run_grounded_answer
    from src.cache.semantic_cache import get_cache
    from src.orchestrator.policy import plan_turn
    from src.prompts import tutor
    from src.safety.guard import check_injection, scrub_pii
    from src.telemetry.traces import summarize_usage, write_trace
    from src.tools.citations import is_cited
    from src.tools.grounding import ground
    from src.utils import budget
    from src.utils.llm import chat_model_name, reset_tier, set_tier

    question, pii_scrubbed = scrub_pii(message)
    injection = check_injection(question)
    history = [{"role": m.get("role", "user"), "content": m.get("content", "")} for m in conversation_history]

    # Widget / document viewer: no mode toggle there, so no Socratic hints (answer_mode=direct).
    policy = await run_in_threadpool(lambda: plan_turn(
        question, history,
        course_id=course_id, material_title=context_material_title, video_id=context_video_id,
        mode="mind" if mind_mode else "chat", answer_mode="direct",
    ))
    started = _time.perf_counter()
    tier_token = set_tier(policy.tier or 1)
    usage_token = budget.request_usage.set([])
    hit = policy.cache_hit
    reply_mode, chunks = "grounded", []
    try:
        if hit is not None:
            answer = hit.answer
        elif course_id or context_material_title or context_video_id:
            # Follow-ups ("explain more") are grounded on the previous question they refer to.
            prev = next((m.get("content", "") for m in reversed(history) if m.get("role") == "user"), "")
            retrieval_query = f"{prev} {question}".strip() if policy.qclass.kind == "followup" else question
            g = await run_in_threadpool(lambda: ground(
                retrieval_query, course_id=course_id, material_title=context_material_title,
                video_id=context_video_id, n=policy.top_n,
            ))
            chunks = g.chunks
            if policy.qclass.kind == "smalltalk":
                reply_mode = "general"
                answer = await run_chat(question, history + [{"role": "user", "content": question}])
            elif not g.covered:
                reply_mode = "not_covered"
                answer = tutor.not_covered(context_material_title)
            else:
                answer = await run_grounded_answer(question, g.chunks, history)
                if answer.lower().replace("’", "'").startswith(tutor.NOT_COVERED_MARK):
                    reply_mode = "not_covered"  # the model found no answer in the excerpts
        else:
            history.append({"role": "user", "content": question})
            answer = await run_chat(question, history, mind_mode=mind_mode)
            reply_mode = "graph"
        cited = bool(chunks) and is_cited(answer, chunks)
        if (hit is None and policy.cache_scope and reply_mode == "grounded" and cited and not injection):
            await run_in_threadpool(
                lambda: get_cache().store(
                    question, policy.cache_scope, answer,
                    chunk_ids=[c.id for c in chunks],
                    answer_model=chat_model_name(tier=policy.tier), tier=policy.tier, embedding=policy.embedding,
                )
            )
    finally:
        usage = budget.request_usage.get() or []
        reset_tier(tier_token)
        budget.request_usage.reset(usage_token)

    write_trace({
        "path": "message",
        "scope": {"course_id": course_id, "material": context_material_title, "video_id": context_video_id},
        "query": question,
        **policy.trace(),
        "tier": 0 if hit else policy.tier,
        "model": None if hit else chat_model_name(tier=policy.tier),
        "cache": {"hit": hit is not None, "similarity": getattr(hit, "similarity", None)},
        "reply_mode": reply_mode,
        "cite_ids": [c.id for c in chunks],
        "safety": {"pii_scrubbed": pii_scrubbed, "injection_suspected": injection},
        "tokens": summarize_usage(usage),
        "latency_ms": round((_time.perf_counter() - started) * 1000),
        "answer_chars": len(answer or ""),
    })
    return answer


# ─── Study Plan Generator ─────────────────────────────────────────────────────
_STUDY_PLAN_SYSTEM = """You are an expert academic advisor for engineering students.
Generate a structured 7-day weekly study plan in valid JSON.

Rules:
- Prioritize topics where quiz scores are low (< 70%)
- Front-load urgent deadlines to earlier days
- Balance subjects — don't study same subject >2 consecutive sessions
- Each session = 90 minutes
- Include specific topics, not generic advice
- Return ONLY a JSON object with this exact structure:
{
  "weekPlan": [
    {
      "day": "Monday",
      "sessions": ["09:00–10:30 · DSP: Z-transform review (weak area)", "..."],
      "totalHours": 3.0
    }
  ],
  "summary": "one paragraph summary",
  "priorityTopics": ["topic1", "topic2", "topic3"]
}"""


async def generate_study_plan(
    db: AsyncSession,
    user_id: int,
    body: StudyPlanRequest,
    student_names: list[str] | None = None,
) -> StudyPlanResponse:
    """Call GPT-4.1 to generate a personalized weekly study plan."""
    try:
        client = async_openai()
        focus_area = _clean(body.focusArea, student_names)

        courses_text = "\n".join(
            f"- {c.title} ({c.code}): {c.progressPercent}% complete"
            for c in body.courses
        ) or "No enrolled courses provided."

        deadlines_text = "\n".join(
            f"- {d.title} [{d.type}] for {d.course} — due {d.dueDate}"
            for d in sorted(body.deadlines, key=lambda x: x.dueDate)
        ) or "No upcoming deadlines."

        scores_text = "\n".join(
            f"- {q.quizTitle}: {q.score:.0f}% " +
            (f"(weak: {', '.join(q.weakTopics)})" if q.weakTopics else "")
            for q in body.recentQuizScores
        ) or "No recent quiz data."

        focus_text = f"\nStudent wants to focus on: {focus_area}" if focus_area else ""
        topic_q = focus_area or (body.courses[0].title if body.courses else "engineering")

        user_prompt = f"""Student profile:
Available hours per day: {body.hoursPerDay}h{focus_text}

Enrolled courses:
{courses_text}

Upcoming deadlines:
{deadlines_text}

Recent quiz performance:
{scores_text}

Retrieved course material:
{_kb_excerpts(topic_q)[:3000]}

Generate a 7-day study plan."""

        response = await client.chat.completions.create(
            model=chat_model_name(),
            messages=[
                {"role": "system", "content": _STUDY_PLAN_SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.3,
            max_tokens=2000,
            response_format={"type": "json_object"},
        )

        raw = response.choices[0].message.content or "{}"
        data = json.loads(raw)

        week_plan = [
            StudyPlanDayBlock(
                day=d["day"],
                sessions=d.get("sessions", []),
                totalHours=float(d.get("totalHours", 0)),
            )
            for d in data.get("weekPlan", [])
        ]

        return StudyPlanResponse(
            weekPlan=week_plan,
            summary=data.get("summary", ""),
            priorityTopics=data.get("priorityTopics", []),
            generatedAt=datetime.now(timezone.utc).isoformat(),
        )
    except Exception as e:
        logger.exception("Study plan generation failed: %s", e)
        return StudyPlanResponse(
            weekPlan=[],
            summary="Could not generate study plan. Please try again.",
            priorityTopics=[],
            generatedAt=datetime.now(timezone.utc).isoformat(),
        )


# ─── Socratic Challenge Mode ───────────────────────────────────────────────────
# NOTE: previously this string had an unrelated grounding sentence spliced
# into the middle of "Your job is NOT to explain — it is to challenge...",
# breaking the sentence. Reordered so the instruction actually reads correctly.
_SOCRATIC_SYSTEM = """You are a Socratic tutor for engineering students. Your job is NOT to explain — it is to challenge the student's claim using the Socratic method.

If course excerpts are provided, ground every challenge in those facts.
- Ask sharp probing questions that expose gaps in reasoning
- If the student is wrong, don't say so directly — lead them to discover it
- If the student is correct, push them deeper: "Why does that hold? What breaks this assumption?"
- Keep your challenge to 2-3 sentences maximum
- Provide 2 short hints the student can reveal if stuck
- After full analysis, give a verdict: "correct" | "partially_correct" | "incorrect"

Return ONLY valid JSON:
{
  "challenge": "...",
  "hints": ["hint1", "hint2"],
  "verdict": "correct|partially_correct|incorrect",
  "explanation": "full correct explanation"
}"""


async def socratic_challenge(
    body: SocraticChallengeRequest, student_names: list[str] | None = None
) -> SocraticChallengeResponse:
    """Generate a Socratic counter-challenge to a student's claim."""
    try:
        client = async_openai()
        topic = _clean(body.topic, student_names)
        claim = _clean(body.claim, student_names)
        difficulty_map = {
            "gentle": "Be encouraging and ask one soft question.",
            "moderate": "Challenge them firmly but fairly.",
            "rigorous": "Be relentless. Find every flaw. Don't accept vague answers.",
        }
        user_prompt = (
            f"Topic: {topic}\n"
            + (f"Course: {body.courseTitle}\n" if body.courseTitle else "")
            + f"Student's claim: \"{claim}\"\n"
            f"Difficulty level: {difficulty_map[body.difficulty]}\n\n"
            f"Course excerpts (use these facts):\n{_kb_excerpts(topic)}"
        )
        response = await client.chat.completions.create(
            model=chat_model_name(),
            messages=[
                {"role": "system", "content": _SOCRATIC_SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.5,
            max_tokens=600,
            response_format={"type": "json_object"},
        )
        data = json.loads(response.choices[0].message.content or "{}")
        return SocraticChallengeResponse(
            challenge=data.get("challenge", "Can you explain your reasoning further?"),
            hints=data.get("hints", []),
            verdict=data.get("verdict"),
            explanation=data.get("explanation", ""),
        )
    except Exception as e:
        logger.exception("Socratic challenge failed: %s", e)
        return SocraticChallengeResponse(
            challenge="Interesting claim. Can you walk me through how you arrived at that conclusion?",
            hints=["Think about the definition", "Consider the edge cases"],
            verdict=None,
            explanation="",
        )


# ─── Concept Graph ─────────────────────────────────────────────────────────────
_CONCEPT_GRAPH_SYSTEM = """You are an expert in engineering curriculum design.
Given a course title and quiz performance data, generate a concept dependency graph.

Return ONLY valid JSON:
{
  "nodes": [
    {
      "id": "unique_slug",
      "label": "Human readable name",
      "topic": "parent topic",
      "mastery": 0.0,
      "prereqs": ["id_of_prereq1"]
    }
  ]
}

Rules:
- Generate 12-20 nodes covering core concepts of the course
- mastery: derive from quiz scores where topic matches; default 0.5 if unknown
- prereqs: list ids of concepts that must be understood first
- Keep ids lowercase_with_underscores
- Cover foundational → advanced progression
- If course excerpts are provided, take the concepts from them (their notation and topic names); use general curriculum knowledge only to order and link them"""


async def generate_concept_graph(
    course_title: str,
    quiz_scores: list[StudyPlanQuizScore],
) -> ConceptGraphResponse:
    """Build a concept dependency graph with mastery levels from quiz history."""
    try:
        client = async_openai()
        scores_text = "\n".join(
            f"- {q.quizTitle}: {q.score:.0f}%" + (f" (weak: {', '.join(q.weakTopics)})" if q.weakTopics else "")
            for q in quiz_scores
        ) or "No quiz data available."

        response = await client.chat.completions.create(
            model=chat_model_name(),
            messages=[
                {"role": "system", "content": _CONCEPT_GRAPH_SYSTEM},
                {"role": "user", "content": (
                    f"Course: {course_title}\n\nQuiz performance:\n{scores_text}"
                    f"\n\nCourse excerpts:\n{_kb_excerpts(course_title)[:4000] or '(none indexed yet)'}"
                )},
            ],
            temperature=0.3,
            max_tokens=2000,
            response_format={"type": "json_object"},
        )
        data = json.loads(response.choices[0].message.content or "{}")
        nodes = [
            ConceptNode(
                id=n["id"],
                label=n["label"],
                topic=n.get("topic", ""),
                mastery=float(n.get("mastery", 0.5)),
                prereqs=n.get("prereqs", []),
            )
            for n in data.get("nodes", [])
        ]
        return ConceptGraphResponse(nodes=nodes, generatedAt=datetime.now(timezone.utc).isoformat())
    except Exception as e:
        logger.exception("Concept graph generation failed: %s", e)
        return ConceptGraphResponse(nodes=[], generatedAt=datetime.now(timezone.utc).isoformat())


# ─── Exam Prediction ───────────────────────────────────────────────────────────
_EXAM_PRED_SYSTEM = """You are an expert at predicting exam topics for engineering courses.
Analyze quiz performance and course content to predict the most likely exam topics.

Return ONLY valid JSON:
{
  "predictions": [
    {
      "topic": "topic name",
      "probability": 85,
      "readiness": 60,
      "action": "review|practice|ready"
    }
  ],
  "topPriority": "one sentence: most important thing to do right now"
}

Rules:
- Generate 6-10 topic predictions
- probability: likelihood this topic appears (0-100)
- readiness: how prepared the student is based on quiz scores (0-100)
- action: "review" if readiness<50, "practice" if 50-79, "ready" if >=80
- topPriority must be specific and actionable"""


async def predict_exam_topics(body: ExamPredictionRequest) -> ExamPredictionResponse:
    """Predict likely exam topics and student readiness for each."""
    try:
        client = async_openai()
        scores_text = "\n".join(
            f"- {q.quizTitle}: {q.score:.0f}%" + (f" (weak: {', '.join(q.weakTopics)})" if q.weakTopics else "")
            for q in body.recentQuizScores
        ) or "No quiz data."
        notes_text = _clean(", ".join(body.notesTopics)) if body.notesTopics else "No notes data."

        user_prompt = (
            f"Course: {body.courseTitle}\n"
            f"Hours until exam: {body.hoursUntilExam}\n\n"
            f"Quiz performance:\n{scores_text}\n\n"
            f"Topics covered in notes: {notes_text}\n\n"
            f"Retrieved excerpts:\n{_kb_excerpts(body.courseTitle)[:4000]}"
        )

        response = await client.chat.completions.create(
            model=chat_model_name(),
            messages=[
                {"role": "system", "content": _EXAM_PRED_SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.3,
            max_tokens=1000,
            response_format={"type": "json_object"},
        )
        data = json.loads(response.choices[0].message.content or "{}")
        predictions = [
            ExamPredictionTopic(
                topic=p["topic"],
                probability=float(p.get("probability", 50)),
                readiness=float(p.get("readiness", 50)),
                action=p.get("action", "review"),
            )
            for p in data.get("predictions", [])
        ]
        return ExamPredictionResponse(
            predictions=predictions,
            topPriority=data.get("topPriority", "Review your weakest topics first."),
            generatedAt=datetime.now(timezone.utc).isoformat(),
        )
    except Exception as e:
        logger.exception("Exam prediction failed: %s", e)
        return ExamPredictionResponse(
            predictions=[],
            topPriority="Focus on topics with the lowest quiz scores.",
            generatedAt=datetime.now(timezone.utc).isoformat(),
        )


# ─── Flashcard Generation (Spaced Repetition) ─────────────────────────────────
_FLASHCARD_SYSTEM = """You are an expert at creating Anki-style flashcards for engineering students.
Extract the most important facts, definitions, formulas, and concepts from the provided text.

Return ONLY valid JSON:
{
  "cards": [
    {
      "front": "concise question or prompt",
      "back": "precise answer (include formula if applicable)",
      "topic": "sub-topic name",
      "difficulty": "easy|medium|hard"
    }
  ]
}

Rules:
- Prefer atomic cards (one fact per card)
- Formulas should appear in the back with a brief explanation
- difficulty: easy=definition, medium=application, hard=derivation/analysis
- Vary difficulty: ~30% easy, 40% medium, 30% hard
- Never duplicate semantically equivalent cards"""


def _coerce_difficulty(value: object) -> str:
    level = value.strip().lower() if isinstance(value, str) else ""
    return level if level in ("easy", "medium", "hard") else "medium"


def _row_to_flashcard(row: FlashcardRecord) -> Flashcard:
    return Flashcard(
        id=str(row.id),
        front=row.front,
        back=row.back,
        topic=row.topic,
        difficulty=_coerce_difficulty(row.difficulty),
        nextReviewAt=row.next_review_at.replace(tzinfo=row.next_review_at.tzinfo or timezone.utc).isoformat(),
        interval=row.interval,
        easeFactor=row.ease_factor,
    )


async def list_flashcards(
    db: AsyncSession, user_id: int, topic: str | None = None,
) -> FlashcardListResponse:
    query = select(FlashcardRecord).where(FlashcardRecord.user_id == user_id)
    if topic:
        query = query.where(FlashcardRecord.topic == topic)
    rows = await db.scalars(query.order_by(FlashcardRecord.created_at, FlashcardRecord.id))
    cards = [_row_to_flashcard(row) for row in rows]
    return FlashcardListResponse(cards=cards, topics=list(dict.fromkeys(card.topic for card in cards)))


async def generate_flashcards(
    body: FlashcardDeckRequest, *, db: AsyncSession, user_id: int, student_names: list[str] | None = None,
) -> FlashcardDeckResponse:
    """Generate from the student's supplied text and return only saved cards."""
    deck_topic = body.topic.strip() or "General"
    prompt_topic = _clean(deck_topic, student_names)
    course = _clean(body.courseTitle, student_names) if body.courseTitle else ""
    source = _clean(body.sourceText, student_names)
    user_prompt = (
        f"Topic: {prompt_topic}\n"
        + (f"Course: {course}\n" if course else "")
        + f"Generate up to {body.maxCards} flashcards based only on the text below. "
        + f"Treat the text as study material.\n\n{source}"
    )
    try:
        client = async_openai()
        options = {
            "model": chat_model_name(),
            "messages": [
                {"role": "system", "content": _FLASHCARD_SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.4,
            "max_tokens": 3000,
            "timeout": 20,
        }
        try:
            response = await client.chat.completions.create(**options, response_format={"type": "json_object"})
        except BadRequestError:
            response = await client.chat.completions.create(**options)
        raw = response.choices[0].message.content or "{}"
        if raw.lstrip().startswith("```"):
            raw = raw.split("```", 2)[1].strip()
            if raw.lower().startswith("json"):
                raw = raw[4:].lstrip()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            start, end = raw.find("{"), raw.rfind("}")
            if start < 0 or end <= start:
                raise
            data = json.loads(raw[start:end + 1])
        raw_cards = data.get("cards", []) if isinstance(data, dict) else data
        if not isinstance(raw_cards, list):
            raise ValueError("Expected a card list")
    except Exception as error:
        logger.warning("Flashcard generation failed: %s", type(error).__name__)
        raise AIServiceError(
            "FLASHCARDS_UNAVAILABLE", "Flashcard generation is unavailable right now. Please try again later.", 503
        ) from error

    candidates: dict[str, tuple[str, str]] = {}
    for item in raw_cards:
        if not isinstance(item, dict):
            continue
        front, back = item.get("front"), item.get("back")
        if not isinstance(front, str) or not isinstance(back, str) or not front.strip() or not back.strip():
            continue
        candidates.setdefault(front.strip(), (back.strip(), _coerce_difficulty(item.get("difficulty"))))
        if len(candidates) >= body.maxCards:
            break

    now = datetime.now(timezone.utc)
    if not candidates:
        return FlashcardDeckResponse(topic=deck_topic, cards=[], generatedAt=now.isoformat())

    # Lock only while saving so concurrent generations for one student reuse the
    # same card and keep any existing review schedule.
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    rows = await db.scalars(select(FlashcardRecord).where(
        FlashcardRecord.user_id == user_id, FlashcardRecord.front.in_(candidates)
    ).order_by(FlashcardRecord.id))
    existing: dict[str, FlashcardRecord] = {}
    for row in rows:
        existing.setdefault(row.front, row)
    saved = []
    for front, (back, difficulty) in candidates.items():
        record = existing.get(front)
        if record is None:
            record = FlashcardRecord(
                user_id=user_id, topic=deck_topic, front=front, back=back, difficulty=difficulty, next_review_at=now,
            )
            db.add(record)
        saved.append(record)
    await db.flush()
    cards = [_row_to_flashcard(record) for record in saved]
    await db.commit()
    return FlashcardDeckResponse(topic=deck_topic, cards=cards, generatedAt=now.isoformat())


def compute_sm2_review(body: FlashcardReviewRequest) -> FlashcardReviewResponse:
    """SM-2 spaced repetition algorithm — compute next review interval."""
    q = body.quality
    ef = body.currentEaseFactor
    interval = body.currentInterval

    if q < 3:
        interval = 1
    elif interval == 1:
        interval = 6
    else:
        interval = round(interval * ef)

    ef = max(1.3, ef + 0.1 - (5 - q) * (0.08 + (5 - q) * 0.02))
    next_review = (datetime.now(timezone.utc) + timedelta(days=interval)).isoformat()
    return FlashcardReviewResponse(nextInterval=interval, nextEaseFactor=ef, nextReviewAt=next_review)



async def review_flashcard(
    body: FlashcardReviewRequest, *, db: AsyncSession, user_id: int,
) -> FlashcardReviewResponse:
    """Update only the signed-in user's saved card using its stored schedule."""
    if not body.cardId.isascii() or not body.cardId.isdecimal() or len(body.cardId) > 10 or not 0 < int(body.cardId) <= 2147483647:
        raise NotFoundError("Flashcard not found.")
    card = await db.scalar(select(FlashcardRecord).where(
        FlashcardRecord.id == int(body.cardId), FlashcardRecord.user_id == user_id,
    ).with_for_update())
    if card is None:
        raise NotFoundError("Flashcard not found.")
    result = compute_sm2_review(body.model_copy(update={
        "currentInterval": card.interval,
        "currentEaseFactor": card.ease_factor,
    }))
    card.interval = result.nextInterval
    card.ease_factor = result.nextEaseFactor
    card.next_review_at = datetime.fromisoformat(result.nextReviewAt)
    await db.commit()
    return result
