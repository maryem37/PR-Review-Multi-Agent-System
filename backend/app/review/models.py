"""Typed inputs and outputs shared by review agents and the aggregator."""

from dataclasses import dataclass
from enum import Enum


class AgentType(str, Enum):
    SECURITY = "security"
    QUALITY = "quality"
    TESTS = "tests"
    DOCS = "docs"


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    MAJOR = "MAJOR"
    MINOR = "MINOR"
    INFO = "INFO"


@dataclass(frozen=True)
class ReviewInput:
    diff: str
    files: tuple[str, ...]
    changed_line_count: int


@dataclass(frozen=True)
class AgentFinding:
    severity: Severity | str
    category: str
    file: str
    line: int
    confidence: float
    rationale: str


@dataclass(frozen=True)
class SpecialistReview:
    confidence: float
    findings: tuple[AgentFinding, ...] = ()


@dataclass(frozen=True)
class Finding:
    agent_type: AgentType
    severity: Severity
    category: str
    file: str
    line: int
    confidence: float
    rationale: str
    supporting_agents: tuple[AgentType, ...] = ()


@dataclass(frozen=True)
class ReviewResult:
    global_confidence: float
    findings: tuple[Finding, ...]
    specialist_confidences: dict[AgentType, float]
