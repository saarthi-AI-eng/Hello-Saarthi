"""Execute code through the selected isolated runner and explain student errors."""
import asyncio
import json
import logging
import time
from collections.abc import AsyncGenerator

from saarthi_backend.schema.code_schemas import (
    CodeExecuteRequest,
    CodeExecuteResponse,
    CodeExecuteResult,
    CodeExplainRequest,
    CodeExplainResponse,
)
from saarthi_backend.service.sandbox import LANG_CONFIG, run_code, runtimes

logger = logging.getLogger(__name__)
from src.utils.llm import async_openai, chat_model_name

# ── Execute ─────────────────────────────────────────────────────────────────
async def execute_code(body: CodeExecuteRequest) -> CodeExecuteResponse:
    lang = body.language.lower()
    if lang not in LANG_CONFIG:
        return CodeExecuteResponse(
            result=CodeExecuteResult(
                stdout="", stderr=f"Language '{lang}' is not supported.",
                exitCode=1, language=lang, runtime=lang,
            )
        )

    loop = asyncio.get_running_loop()
    t0 = time.monotonic()
    # run_code() shells out (or calls `docker run`) synchronously — keep it
    # off the event loop.
    boxed = await loop.run_in_executor(None, run_code, lang, body.code, body.stdin or "")
    elapsed = round((time.monotonic() - t0) * 1000, 1)

    runtime_label = f"{boxed.get('runtime') or lang} ({boxed.get('sandbox') or 'unknown'})"
    result = CodeExecuteResult(
        stdout=boxed.get("stdout") or "",
        stderr=boxed.get("stderr") or "",
        exitCode=int(boxed.get("exit_code") or 0),
        language=lang,
        runtime=runtime_label,
        executionMs=elapsed,
    )

    ai_explanation = None
    ai_suggestions: list[str] = []
    if body.explainOnError and boxed.get("sandbox") != "unavailable" and (result.exitCode != 0 or result.stderr):
        explained = await explain_error(CodeExplainRequest(
            code=body.code, language=lang, stderr=result.stderr,
            exitCode=result.exitCode, courseContext=body.courseContext,
        ))
        ai_explanation = explained.explanation
        ai_suggestions = explained.suggestions

    return CodeExecuteResponse(result=result, aiExplanation=ai_explanation, aiSuggestions=ai_suggestions)


# ── AI error explanation ─────────────────────────────────────────────────────
_EXPLAIN_SYSTEM = """You are a programming tutor for engineering students (spec 7.2: Socratic debugging).
A student's code failed. Explain the error in plain language, then guide — do not fix it for them.

Return ONLY valid JSON:
{
  "explanation": "2-3 sentences: what the error message means and where it comes from",
  "suggestions": ["hint 1", "hint 2", "hint 3"]
}

Rules:
- Reference the actual error message and line number when visible.
- suggestions are Socratic hints: point to what to check or ask a guiding question.
  Never give the corrected line or corrected code.
- If it is a logic error (wrong output, no crash), hint at the mistaken assumption.
- Relate to the DSP/engineering context when courseContext is provided."""


def _code_clean(text: str | None) -> str:
    """Program text keeps its numbers and identifiers; student emails / roll numbers are removed."""
    from src.safety.guard import scrub_pii

    return scrub_pii(text or "", kinds=("email", "roll"))[0]


async def explain_error(body: CodeExplainRequest) -> CodeExplainResponse:
    try:
        client = async_openai()
        context_line = f"\nCourse context: {body.courseContext}" if body.courseContext else ""
        user_prompt = (
            f"Language: {body.language}{context_line}\n\n"
            f"Code:\n```{body.language}\n{_code_clean(body.code)[:3000]}\n```\n\n"
            f"Error (exit code {body.exitCode}):\n{_code_clean(body.stderr)[:1500]}"
        )
        # The fast model is enough for this and answers in seconds. The token cap must leave
        # room for "thinking" models (Gemini 3.x): at 600 the JSON came back cut off.
        response = await client.chat.completions.create(
            model=chat_model_name(fast=True),
            messages=[
                {"role": "system", "content": _EXPLAIN_SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.3,
            max_tokens=2048,
            response_format={"type": "json_object"},
        )
        data = json.loads(response.choices[0].message.content or "{}")
        return CodeExplainResponse(
            explanation=data.get("explanation", "An error occurred in your code."),
            suggestions=data.get("suggestions", []),
        )
    except Exception as e:
        logger.exception("AI error explanation failed: %s", e)
        return CodeExplainResponse(
            explanation="Your code encountered an error. Check the stderr output above for details.",
            suggestions=["Review the error message carefully", "Check for syntax errors", "Verify variable names and types"],
        )


# ── SSE streaming explanation ─────────────────────────────────────────────────
_EXPLAIN_STREAM_SYSTEM = """You are a programming tutor for engineering students.

If the code FAILED (exit code != 0 or stderr present):
- Explain what the error message means in friendly plain English, naming the line if visible.
- Then give 1-2 Socratic hints (what to check, or a guiding question). Do NOT write the fix.
- Under 150 words. No code blocks.

If the code SUCCEEDED (exit code 0, no errors):
- Briefly explain what the output means and one thing worth improving.
- Under 120 words. Encouraging but precise. No code blocks."""


async def stream_explain_error(body: CodeExplainRequest) -> AsyncGenerator[str, None]:
    """Stream the AI explanation/insight token-by-token via SSE."""
    try:
        client = async_openai()
        context_line = f" (course: {body.courseContext})" if body.courseContext else ""
        is_success = body.exitCode == 0 and not body.stderr

        if is_success:
            user_prompt = (
                f"Language: {body.language}{context_line}\n"
                f"The code ran successfully.\n\n"
                f"Output:\n{_code_clean(body.stdout)[:600]}\n\n"
                f"Code:\n{_code_clean(body.code)[:1500]}"
            )
        else:
            user_prompt = (
                f"Language: {body.language}{context_line}\n"
                f"Exit code: {body.exitCode}\n"
                f"Error:\n{_code_clean(body.stderr)[:800]}\n\n"
                f"Code snippet:\n{_code_clean(body.code)[:1500]}"
            )

        stream = await client.chat.completions.create(
            model=chat_model_name(fast=True),
            messages=[
                {"role": "system", "content": _EXPLAIN_STREAM_SYSTEM},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.3,
            max_tokens=2048,  # room for "thinking" models; the prompt keeps answers short
            stream=True,
        )
        async for chunk in stream:
            delta = chunk.choices[0].delta.content
            if delta:
                yield f"data: {delta.replace(chr(10), chr(92) + 'n')}\n\n"
        yield "data: [DONE]\n\n"
    except Exception as e:
        logger.exception("Stream explain failed: %s", e)
        yield "data: Unable to generate explanation.\n\n"
        yield "data: [DONE]\n\n"


# ── Runtime list ──────────────────────────────────────────────────────────────
async def list_runtimes() -> list[dict]:
    """Read runtime availability from the process that executes Code Lab submissions."""
    return await asyncio.to_thread(runtimes)
