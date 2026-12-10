"""P2-35: built-in standing reviewer skills (Phase 2 plan, Part 12).

One ships: "security review", a defensive checklist that a code node's aura-review
answers whenever the node's diff touches risky paths or content (see
aura.executor.review_triggers). Defensive review only: it asks whether the change
protects itself; it never asks for attacks or exploit code.
"""

from __future__ import annotations

from typing import Any

SECURITY_SKILL_NAME = "security review"

SECURITY_WHEN_TO_USE = (
    "Reviewing a code change that touches authentication, authorisation, secrets, user input, "
    "database queries, shell commands, deserialisation, file paths or uploads, or dependencies."
)

SECURITY_CHECKLIST = [
    "Input validation: every value from outside (requests, files, environment, CLI, model output) "
    "is checked for type, length and range before use, and bad input is rejected, not repaired.",
    "Secrets in code: no keys, tokens, passwords or private URLs in code, tests, fixtures or logs; "
    "secrets come from configuration and are never printed or logged.",
    "Injection: queries use parameters (never string formatting), commands use argument lists "
    "without a shell, and output into HTML or templates is escaped.",
    "Unsafe deserialisation: no pickle, marshal, yaml.load without a safe loader, eval or exec on "
    "data that can come from outside; parsed data is validated.",
    "Path traversal: file paths built from input are resolved and checked to stay inside the allowed "
    "root; uploaded files get names chosen by the server.",
    "Authorisation checks: every new endpoint, tool or action checks on the server side who is asking "
    "and what they may do, and fails closed.",
    "Dependency risk: new or changed dependencies are needed, pinned, maintained and from the expected "
    "source; lock files match the change.",
]

# Path globs (matched against the changed path or any trailing part of it; a trailing
# "/" means "anything below a directory with this name").
SECURITY_PATHS = [
    "auth/", "security/", "crypto/", "*auth*", "*login*", "*password*", "*secret*",
    "*upload*", "*permission*", "requirements*.txt", "pyproject.toml", "package.json",
    "package-lock.json", "poetry.lock", "uv.lock", "Dockerfile", ".github/workflows/",
]

# Content patterns: case-insensitive regular expressions run on added lines only.
SECURITY_PATTERNS = [
    r"\b(password|passwd|secret|api[_-]?key|private[_-]?key)\b",
    r"\b(access|auth|bearer|refresh)[_-]?token\b",
    r"\bsubprocess\b|\bos\.(system|popen)\b|shell\s*=\s*True",
    r"\beval\s*\(|\bexec\s*\(",
    r"\bpickle\.loads?\b|\byaml\.load\s*\(|\bmarshal\.loads?\b|\bshelve\.open\b",
    r"\b(select|update)\b.+\b(from|where|set)\b|\binsert\s+into\b|\bdelete\s+from\b",
    r"\bhashlib\.(md5|sha1)\b|\bjwt\b|\bcipher\b|\bcrypto",
    r"\bupload|\bmultipart\b|\bsend_file\b",
    r"\bverify\s*=\s*False\b|\ballow_origins\b",
    r"\b(authori[sz]e|is_admin|has_permission|check_permission)\b",
]

SECURITY_CARDS = ["tag:security"]

SECURITY_BODY = (
    "Standing security review (defensive). When a code change touches risky paths or content, "
    "review it against each checklist item and answer every item: OK (checked, fine), ISSUE "
    "(what is wrong, where, and the fix) or N/A (why it does not apply).\n\n"
    + "\n".join(f"{i}. {item}" for i, item in enumerate(SECURITY_CHECKLIST, 1))
    + "\n\nThis is a review of whether the change protects itself. Do not write attacks or "
    "exploit code; any practice of attacks belongs only in sandboxes the owner owns."
)


def security_trigger() -> dict[str, list[str]]:
    return {
        "review_paths": list(SECURITY_PATHS),
        "review_patterns": list(SECURITY_PATTERNS),
        "review_checklist": list(SECURITY_CHECKLIST),
        "review_cards": list(SECURITY_CARDS),
    }


async def seed_security_review_skill(store: Any) -> Any:
    """Create the security review skill (trusted, approved by the system) unless it exists.

    An existing document without a checklist gets the trigger fields; one that has a
    checklist is left as the owner may have edited it.
    """
    existing = await store.get_doc(SECURITY_SKILL_NAME)
    if existing is not None:
        if not existing.review_checklist:
            await store.set_review_trigger(existing.id, security_trigger())
            return await store.get_doc(SECURITY_SKILL_NAME)
        return existing
    doc = await store.create_doc(
        SECURITY_SKILL_NAME, SECURITY_WHEN_TO_USE, tags=["code-review", "security"],
        review_trigger=security_trigger(),
    )
    version = await store.add_version(
        doc.id, SECURITY_BODY, source="imported", change_note="built in (P2-35)",
        approved=True, approved_by="system",
    )
    await store.approve(doc.id, version.version, by="system", trusted=True)
    return await store.get_doc(SECURITY_SKILL_NAME)
