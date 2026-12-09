"""Specialist prompts and a provider-neutral model response adapter."""

import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from backend.app.review.models import AgentFinding, AgentType, ReviewInput, SpecialistReview


ModelOutput = str | Mapping[str, Any]
ModelInvoker = Callable[[str], Awaitable[ModelOutput]]

_SPECIALIST_INSTRUCTIONS = {
    AgentType.SECURITY: "Find security vulnerabilities, including unsafe input handling, authorization gaps, injection, and secret exposure.",
    AgentType.QUALITY: "Find correctness defects, fragile edge cases, and maintainability problems that can cause user-visible failures.",
    AgentType.TESTS: "Find missing or inadequate tests for changed behavior, regressions, boundaries, and failure cases.",
    AgentType.DOCS: "Find documentation that is missing, misleading, or inconsistent with the changed behavior.",
}


class ModelOutputError(ValueError):
    """A model response cannot be used as a structured specialist review."""


def _parse_output(response: ModelOutput) -> SpecialistReview:
    if isinstance(response, str):
        try:
            response = json.loads(response)
        except json.JSONDecodeError:
            raise ModelOutputError("Model response must be a JSON object") from None
    if not isinstance(response, Mapping):
        raise ModelOutputError("Model response must be a JSON object")

    raw_findings = response.get("findings", [])
    if not isinstance(raw_findings, list):
        raise ModelOutputError("Model findings must be a list")
    findings: list[AgentFinding] = []
    try:
        for raw in raw_findings:
            if not isinstance(raw, Mapping):
                raise ModelOutputError("Each model finding must be an object")
            findings.append(
                AgentFinding(
                    severity=raw["severity"],
                    category=raw["category"],
                    file=raw["file"],
                    line=raw["line"],
                    confidence=raw["confidence"],
                    rationale=raw["rationale"],
                )
            )
        confidence = response["confidence"]
    except KeyError:
        raise ModelOutputError("Model output is missing a required field") from None
    return SpecialistReview(confidence=confidence, findings=tuple(findings))


def build_specialist_reviewers(invoke_model: ModelInvoker) -> dict[AgentType, Callable]:
    """Create the security, quality, tests, and docs model adapters."""
    reviewers: dict[AgentType, Callable] = {}
    for agent, instructions in _SPECIALIST_INSTRUCTIONS.items():
        async def review(request: ReviewInput, *, _agent: AgentType = agent, _instructions: str = instructions):
            prompt = (
                f"Specialist role: {_agent.value}.\n"
                f"Task: {_instructions}\n"
                "Review only the supplied diff. Do not invent files, lines, or behavior. "
                "Return one JSON object with confidence (0..1) and findings. Each finding "
                "must contain severity (CRITICAL, MAJOR, MINOR, or INFO), category, file, "
                "line, confidence (0..1), and rationale. Return an empty findings list "
                "when no actionable issue is supported by the diff.\n\n"
                f"Files in this diff: {', '.join(request.files)}\n"
                f"Diff:\n{request.diff}"
            )
            return _parse_output(await invoke_model(prompt))

        reviewers[agent] = review
    return reviewers
