"""Run Python in a short-lived Vercel Sandbox."""

import io
import os
from importlib.util import find_spec
from threading import BoundedSemaphore

OUTPUT_LIMIT = 64 * 1024
_SOURCE_FILE = "/vercel/sandbox/main.py"
_slots = BoundedSemaphore(4)


def configured() -> bool:
    has_credentials = os.getenv("VERCEL_OIDC_TOKEN") or all(
        os.getenv(name) for name in ("VERCEL_TOKEN", "VERCEL_PROJECT_ID", "VERCEL_TEAM_ID")
    )
    return bool(has_credentials and find_spec("vercel") and find_spec("vercel.sandbox"))


class SandboxBusy(RuntimeError):
    pass


class _CappedOutput(io.StringIO):
    def __init__(self) -> None:
        super().__init__()
        self.truncated = False

    def write(self, text: str) -> int:
        remaining = OUTPUT_LIMIT - self.tell()
        super().write(text[:remaining])
        if len(text) > remaining:
            self.truncated = True
        return len(text)

    def getvalue(self) -> str:
        return super().getvalue() + ("\n[Output truncated]\n" if self.truncated else "")


def run_python(code: str, stdin: str, timeout: int) -> tuple[str, str, int]:
    from vercel.api import session
    from vercel.sandbox import sync as sdk

    if not _slots.acquire(blocking=False):
        raise SandboxBusy
    try:
        with _CappedOutput() as stdout, _CappedOutput() as stderr, session():
            with sdk.create_sandbox(
                persistent=False,
                network_policy=sdk.NetworkPolicy.deny_all(),
                resources=sdk.SandboxResources(vcpus=1),
                execution_time_limit=timeout + 15,
            ) as box:
                box.fs.write_text(_SOURCE_FILE, code)
                result = box.run_process(
                    "timeout",
                    ["--kill-after=1s", f"{timeout}s", "python3", "-u", _SOURCE_FILE],
                    input=stdin or None,
                    stdout=stdout,
                    stderr=stderr,
                    kill_after=timeout + 3,
                )
                exit_code = result.returncode
                error_output = stderr.getvalue()
                if exit_code == 124:
                    error_output += f"\nTimed out after {timeout}s."
                elif exit_code in (137, -9):
                    error_output += "\nThe sandbox stopped the program. It may have reached a time or resource limit."
                return stdout.getvalue(), error_output, exit_code
    finally:
        _slots.release()
