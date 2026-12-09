import asyncio

from backend.app.review.agents import build_specialist_reviewers
from backend.app.review.graph import review_diff
from backend.app.review.models import (
    AgentFinding,
    AgentType,
    Severity,
    SpecialistReview,
)


def make_diff(lines: int = 3, *, path: str = "src/app.py") -> str:
    body = "\n".join(f"+value_{line} = {line}" for line in range(1, lines + 1))
    return (
        f"diff --git a/{path} b/{path}\n"
        f"--- a/{path}\n+++ b/{path}\n"
        f"@@ -0,0 +1,{lines} @@\n{body}\n"
    )


def reviewer_map(responses: dict[AgentType, SpecialistReview]):
    return {
        agent: (lambda _request, response=responses[agent]: _return(response))
        for agent in AgentType
    }


async def _return(response: SpecialistReview) -> SpecialistReview:
    return response


def test_four_specialists_run_in_parallel_and_return_aggregated_findings() -> None:
    async def run() -> None:
        started: set[AgentType] = set()
        all_started = asyncio.Event()

        async def model(agent: AgentType, response: SpecialistReview):
            async def call(_request):
                started.add(agent)
                if len(started) == len(AgentType):
                    all_started.set()
                await asyncio.wait_for(all_started.wait(), timeout=2)
                return response

            return call

        responses = {
            AgentType.SECURITY: SpecialistReview(
                confidence=0.9,
                findings=(
                    AgentFinding(
                        severity=Severity.CRITICAL,
                        category="input-validation",
                        file="src/app.py",
                        line=1,
                        confidence=0.9,
                        rationale="Untrusted input reaches a sensitive operation.",
                    ),
                ),
            ),
            AgentType.QUALITY: SpecialistReview(
                confidence=0.7,
                findings=(
                    AgentFinding(
                        severity=Severity.MAJOR,
                        category="input-validation",
                        file="src/app.py",
                        line=1,
                        confidence=0.7,
                        rationale="Input validation is missing before use.",
                    ),
                ),
            ),
            AgentType.TESTS: SpecialistReview(
                confidence=0.8,
                findings=(
                    AgentFinding(
                        severity=Severity.MINOR,
                        category="test-coverage",
                        file="src/app.py",
                        line=2,
                        confidence=0.8,
                        rationale="Add a test for invalid input.",
                    ),
                ),
            ),
            AgentType.DOCS: SpecialistReview(confidence=1.0),
        }
        reviewers = {agent: await model(agent, response) for agent, response in responses.items()}

        result = await review_diff(make_diff(), reviewers)

        assert started == set(AgentType)
        assert result.global_confidence == 0.85
        assert len(result.findings) == 2
        merged = result.findings[0]
        assert merged.agent_type is AgentType.SECURITY
        assert merged.supporting_agents == (AgentType.QUALITY,)
        assert merged.severity is Severity.CRITICAL
        assert merged.confidence == 0.8
        assert "Untrusted input" in merged.rationale
        assert "Input validation" in merged.rationale

    asyncio.run(run())


def test_exactly_2000_changed_lines_are_accepted() -> None:
    reviewers = reviewer_map({agent: SpecialistReview(confidence=0.8) for agent in AgentType})

    result = asyncio.run(review_diff(make_diff(2_000), reviewers))

    assert result.global_confidence == 0.8
    assert result.findings == ()


def test_diff_over_2000_lines_is_rejected_before_calling_reviewers() -> None:
    called = False

    async def should_not_run(_request):
        nonlocal called
        called = True
        return SpecialistReview(confidence=1.0)

    reviewers = {agent: should_not_run for agent in AgentType}

    try:
        asyncio.run(review_diff(make_diff(2_001), reviewers))
    except ValueError as error:
        assert "2000-line limit" in str(error)
    else:
        raise AssertionError("oversized diff should be rejected")

    assert called is False


def test_unsupported_language_is_rejected_before_calling_reviewers() -> None:
    called = False

    async def should_not_run(_request):
        nonlocal called
        called = True
        return SpecialistReview(confidence=1.0)

    reviewers = {agent: should_not_run for agent in AgentType}

    try:
        asyncio.run(review_diff(make_diff(path="src/app.go"), reviewers))
    except ValueError as error:
        assert "Unsupported file type" in str(error)
    else:
        raise AssertionError("unsupported language should be rejected")

    assert called is False


def test_specialist_adapters_use_role_prompts_and_parse_mock_model_responses() -> None:
    async def run() -> None:
        prompts: list[str] = []

        async def mock_model(prompt: str):
            prompts.append(prompt)
            return '{"confidence":0.75,"findings":[]}'

        result = await review_diff(make_diff(1), build_specialist_reviewers(mock_model))

        assert len(prompts) == 4
        assert {prompt.splitlines()[0] for prompt in prompts} == {
            "Specialist role: security.",
            "Specialist role: quality.",
            "Specialist role: tests.",
            "Specialist role: docs.",
        }
        assert result.global_confidence == 0.75

    asyncio.run(run())
