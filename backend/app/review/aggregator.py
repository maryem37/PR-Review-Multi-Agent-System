"""Validate specialist outputs, deduplicate findings, and score the review."""

from collections import defaultdict
from math import isfinite
from pathlib import PurePosixPath
from statistics import fmean
from typing import Mapping

from backend.app.review.models import (
    AgentFinding,
    AgentType,
    Finding,
    ReviewInput,
    ReviewResult,
    Severity,
    SpecialistReview,
)


_SEVERITY_ORDER = {
    Severity.INFO: 0,
    Severity.MINOR: 1,
    Severity.MAJOR: 2,
    Severity.CRITICAL: 3,
}
_AGENT_ORDER = {agent: index for index, agent in enumerate(AgentType)}


def _confidence(value: float, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number between 0 and 1")
    score = float(value)
    if not isfinite(score) or not 0 <= score <= 1:
        raise ValueError(f"{label} must be a number between 0 and 1")
    return score


def validate_specialist_review(
    agent: AgentType,
    review: SpecialistReview,
    request: ReviewInput,
) -> SpecialistReview:
    if not isinstance(review, SpecialistReview):
        raise ValueError(f"{agent.value} reviewer returned an invalid result")
    confidence = _confidence(review.confidence, label="specialist confidence")
    findings: list[AgentFinding] = []
    allowed_files = set(request.files)

    for finding in review.findings:
        try:
            severity = Severity(finding.severity)
        except (TypeError, ValueError):
            raise ValueError("Finding severity must be CRITICAL, MAJOR, MINOR, or INFO") from None

        path = finding.file.replace("\\", "/") if isinstance(finding.file, str) else ""
        if (
            not path
            or path.startswith("/")
            or ".." in PurePosixPath(path).parts
            or path not in allowed_files
        ):
            raise ValueError("Finding file must refer to a file in the pull request diff")
        if type(finding.line) is not int or finding.line < 1:
            raise ValueError("Finding line must be a positive integer")
        category = finding.category.strip() if isinstance(finding.category, str) else ""
        rationale = finding.rationale.strip() if isinstance(finding.rationale, str) else ""
        if not category or not rationale:
            raise ValueError("Finding category and rationale are required")

        findings.append(
            AgentFinding(
                severity=severity,
                category=category,
                file=path,
                line=finding.line,
                confidence=_confidence(finding.confidence, label="finding confidence"),
                rationale=rationale,
            )
        )

    return SpecialistReview(confidence=confidence, findings=tuple(findings))


def aggregate_reviews(
    reviews: Mapping[AgentType, SpecialistReview],
    request: ReviewInput,
) -> ReviewResult:
    """Average specialist scores and merge equivalent file/line/category findings."""
    if set(reviews) != set(AgentType):
        raise ValueError("All four specialist results are required")

    validated = {
        agent: validate_specialist_review(agent, reviews[agent], request)
        for agent in AgentType
    }
    grouped: dict[tuple[str, int, str], list[tuple[AgentType, AgentFinding]]] = defaultdict(list)
    for agent in AgentType:
        for finding in validated[agent].findings:
            key = (finding.file, finding.line, finding.category.casefold())
            grouped[key].append((agent, finding))

    merged: list[Finding] = []
    for entries in grouped.values():
        ordered = sorted(
            entries,
            key=lambda entry: (
                -_SEVERITY_ORDER[Severity(entry[1].severity)],
                -entry[1].confidence,
                _AGENT_ORDER[entry[0]],
            ),
        )
        primary_agent, primary = ordered[0]
        agents = tuple(dict.fromkeys(agent for agent, _ in entries))
        rationales = tuple(dict.fromkeys(item.rationale for _, item in entries))
        merged.append(
            Finding(
                agent_type=primary_agent,
                severity=Severity(primary.severity),
                category=primary.category,
                file=primary.file,
                line=primary.line,
                confidence=round(fmean(item.confidence for _, item in entries), 4),
                rationale="\n".join(rationales),
                supporting_agents=tuple(agent for agent in agents if agent is not primary_agent),
            )
        )

    findings = tuple(
        sorted(
            merged,
            key=lambda finding: (
                finding.file,
                finding.line,
                -_SEVERITY_ORDER[finding.severity],
                finding.category.casefold(),
            ),
        )
    )
    specialist_confidences = {agent: validated[agent].confidence for agent in AgentType}
    return ReviewResult(
        global_confidence=round(fmean(specialist_confidences.values()), 4),
        findings=findings,
        specialist_confidences=specialist_confidences,
    )
