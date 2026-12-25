"""Controlled async Bash tool for the Slow Planner/Verifier model.

Lets the slow model inspect archived session memory (`history.txt`, `events.jsonl`, `frames/`),
check local files/processes/clipboard, or run quick shell helpers directly while blocking
catastrophic destructive commands and bounding execution time & output size.
"""
from __future__ import annotations

import asyncio
import locale
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

_DANGEROUS_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\brm\s+-[^\s]*r[^\s]*\s+(?:/\s*$|/\*|\~/?\s*$|~/?\*|\$HOME\b)", re.IGNORECASE), "destructive recursive delete on root/home"),
    (re.compile(r"\b(?:mkfs|diskutil\s+erase|dd\s+if=.*of=/dev/)", re.IGNORECASE), "disk formatting / raw device overwrite"),
    (re.compile(r"\b(?:shutdown|reboot|halt|poweroff)\b", re.IGNORECASE), "system power command"),
    (re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"), "fork bomb"),
)

# ---------------------------------------------------------------------------
# Windows-only handling. `run_safe_bash` runs through `cmd.exe` on Windows hosts, so the helpers
# below only act when the host is Windows (pass `platform="win32"` to exercise them elsewhere).
# ---------------------------------------------------------------------------


def _is_windows(platform: str | None = None) -> bool:
    return (platform or sys.platform) == "win32"


# One command segment (stops at cmd/PowerShell separators) and the protected targets: a drive root,
# `C:\Users` or one user profile directly under it, `~`, and profile/drive variables.
_WIN_SEG = r"[^\n;&|]*"
_WIN_TARGET = (
    r"[\s\"'](?:"
    r"[a-z]:[\\/]?(?:users(?:[\\/][^\\/\s\"'*;&|]+)?[\\/]?)?"
    r"|~[\\/]?"
    r"|\$(?:env:)?(?:userprofile|home)[\\/]?"
    r"|%(?:userprofile|homedrive|systemdrive)%[\\/]?"
    r"|%homedrive%%homepath%[\\/]?"
    r")(?=[\s\"'*;&|)}]|$)"
)
_WIN_START = r"(?:^|[;&|({]\s*)"

# Windows cmd.exe / PowerShell destructive equivalents; switches and the target may appear in any order.
_WINDOWS_DANGEROUS_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(_WIN_START + rf"(?:rd|rmdir)\b(?={_WIN_SEG}/s\b)(?={_WIN_SEG}{_WIN_TARGET})", re.IGNORECASE),
        "recursive delete on a drive root / user profile",
    ),
    (
        re.compile(_WIN_START + rf"(?:del|erase)\b(?={_WIN_SEG}/s\b)(?={_WIN_SEG}{_WIN_TARGET})", re.IGNORECASE),
        "recursive delete on a drive root / user profile",
    ),
    (
        re.compile(_WIN_START + r"format(?:\.com)?\s+(?:/\S+\s+)*[a-z]:", re.IGNORECASE),
        "disk formatting",
    ),
    (
        # PowerShell Remove-Item and its aliases; `-r`, `-rec`, `-Recurse` are all accepted by PowerShell.
        re.compile(
            _WIN_START + rf"(?:remove-item|ri|rm|rmdir|rd|del|erase)\b(?={_WIN_SEG}\s-r[a-z]*\b)(?={_WIN_SEG}{_WIN_TARGET})",
            re.IGNORECASE,
        ),
        "recursive delete on a drive root / user profile",
    ),
)

# Turning quotes into separators exposes commands nested in `powershell -Command "..."`,
# `pwsh -c '...'` or `cmd /c "..."` to the anchored patterns above.
_QUOTE_CHARS_RE = re.compile(r"[\"'`]")

_CMD_WRAPPER_RE = re.compile(r"^cmd(?:\.exe)?\s+(?:(?:/[a-z0-9]+)\s+)*/[ck]\s+", re.IGNORECASE)


def normalize_bash_command(command: str, *, platform: str | None = None) -> str:
    """Normalize a model-supplied shell command for the host shell (Windows only).

    On Windows `run_safe_bash` already executes through `cmd.exe`, so a `cmd /c ...`
    prefix written by the model becomes a nested `cmd.exe /c "cmd /c ..."` and fails
    with a cmd parsing error. Strip leading `cmd`/`cmd.exe` `/c`/`/k` wrappers (and an
    outer quote pair around the remaining command, e.g. `cmd /c "dir /b"`).
    Other hosts get the command back unchanged.
    """
    if not _is_windows(platform):
        return command
    original = (command or "").strip()
    cmd = original
    while cmd:
        m = _CMD_WRAPPER_RE.match(cmd)
        if not m:
            break
        rest = cmd[m.end() :].strip()
        if len(rest) >= 2 and rest[0] == '"' and rest[-1] == '"' and '"' not in rest[1:-1]:
            rest = rest[1:-1].strip()
        cmd = rest
    return cmd or original


def _windows_fallback_encodings() -> tuple[str, ...]:
    """Encodings to try after UTF-8 on Windows: console OEM code page first, then the ANSI code page.

    `cmd.exe` built-ins (dir / type / ...) write piped output in the console code page, which defaults
    to the OEM code page (cp936 on Chinese Windows, cp437/cp850 on Western Windows).
    """
    return ("oem", locale.getpreferredencoding(False) or "utf-8")


def decode_process_output(raw: bytes, *, platform: str | None = None) -> str:
    """Decode subprocess output bytes.

    Non-Windows hosts decode UTF-8 (replacing invalid bytes). On Windows, try strict UTF-8 first,
    then the console OEM and ANSI code pages, so GBK/cp936 output from `cmd.exe` is not mojibake.
    """
    if not raw:
        return ""
    if not _is_windows(platform):
        return raw.decode("utf-8", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    encodings = _windows_fallback_encodings()
    for enc in encodings:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    for enc in encodings:
        try:
            return raw.decode(enc, errors="replace")
        except LookupError:
            continue
    return raw.decode("utf-8", errors="replace")


@dataclass
class BashExecResult:
    command: str
    exit_code: int
    stdout: str
    stderr: str
    elapsed_ms: float
    timed_out: bool = False
    blocked: bool = False
    block_reason: str = ""

    def format_text(self, max_chars: int = 6000) -> str:
        if self.blocked:
            return (
                f"$ {self.command}\n"
                f"[BLOCKED by safety guardrail: {self.block_reason}]\n"
                "Ask the user for explicit confirmation or choose a safe alternative."
            )
        status = "TIMEOUT" if self.timed_out else f"exit_code={self.exit_code}"
        header = f"$ {self.command}\n[{status} | {self.elapsed_ms:.0f}ms]"
        out = self.stdout.strip()
        err = self.stderr.strip()
        parts = [header]
        if out:
            parts.append("STDOUT:\n" + out)
        if err:
            parts.append("STDERR:\n" + err)
        if not out and not err:
            parts.append("(no output)")
        joined = "\n".join(parts)
        if len(joined) > max_chars:
            joined = joined[: max_chars - 40] + "\n... (output truncated)"
        return joined


def parse_bash_directive(plan: str) -> str | None:
    """Parse `run_bash <cmd>` or `bash <cmd>` from the slow model's `next_action_plan`.

    Preserves multi-line shell scripts and heredocs (e.g. `cat <<'EOF' > app.py\\n...\\nEOF`).
    """
    text = (plan or "").strip()
    if not text:
        return None
    m = re.match(r"^(?:run_bash|bash)\s+(.+)$", text, re.IGNORECASE | re.DOTALL)
    if not m:
        return None
    cmd = m.group(1).strip()
    # Unwrap matching outer quotes only if the entire single-line command was wrapped in quotes
    if "\n" not in cmd and len(cmd) >= 2 and ((cmd[0] == '"' and cmd[-1] == '"') or (cmd[0] == "'" and cmd[-1] == "'")):
        inner = cmd[1:-1]
        if cmd[0] not in inner:
            cmd = inner
    return normalize_bash_command(cmd).strip() or None


def check_bash_safety(command: str, *, platform: str | None = None) -> str | None:
    for pat, reason in _DANGEROUS_PATTERNS:
        if pat.search(command):
            return reason
    if _is_windows(platform):
        for view in (command, _QUOTE_CHARS_RE.sub(";", command)):
            for pat, reason in _WINDOWS_DANGEROUS_PATTERNS:
                if pat.search(view):
                    return reason
    return None


async def run_safe_bash(
    command: str,
    *,
    cwd: str | Path,
    timeout_s: float = 30.0,
    max_output_chars: int = 6000,
) -> BashExecResult:
    """Execute a shell command asynchronously with safety checks, timeout, and bounded output."""
    t0 = time.perf_counter()
    command = normalize_bash_command(command)
    reason = check_bash_safety(command)
    if reason is not None:
        return BashExecResult(
            command=command,
            exit_code=-1,
            stdout="",
            stderr=reason,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            blocked=True,
            block_reason=reason,
        )

    proc = await asyncio.create_subprocess_shell(
        command,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        raw_out, raw_err = await asyncio.wait_for(proc.communicate(), timeout=max(1.0, timeout_s))
        elapsed = (time.perf_counter() - t0) * 1000.0
        out = decode_process_output(raw_out)[: max_output_chars * 2]
        err = decode_process_output(raw_err)[: max_output_chars * 2]
        return BashExecResult(
            command=command,
            exit_code=int(proc.returncode or 0),
            stdout=out,
            stderr=err,
            elapsed_ms=elapsed,
        )
    except TimeoutError:
        try:
            proc.kill()
            await proc.wait()
        except Exception:
            pass
        return BashExecResult(
            command=command,
            exit_code=-1,
            stdout="",
            stderr=f"Command timed out after {timeout_s:.1f}s",
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            timed_out=True,
        )
