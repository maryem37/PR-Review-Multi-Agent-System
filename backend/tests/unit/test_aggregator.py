import pytest

from backend.app.review.aggregator import aggregate_reviews
from backend.app.review.diffs import parse_review_input
from backend.app.review.models import AgentFinding, AgentType, Severity, SpecialistReview


def request():
    diff = "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -0,0 +1 @@\n+value = 1\n"
    return parse_review_input(diff)


def test_equivalent_findings_merge_and_global_confidence_averages_four_agents() -> None:
    reviews = {
        AgentType.SECURITY: SpecialistReview(
            0.9,
            (AgentFinding(Severity.CRITICAL, "injection", "app.py", 1, 0.9, "Unsafe input."),),
        ),
        AgentType.QUALITY: SpecialistReview(
            0.7,
            (AgentFinding(Severity.MAJOR, "Injection", "app.py", 1, 0.7, "Missing validation."),),
        ),
        AgentType.TESTS: SpecialistReview(0.8),
        AgentType.DOCS: SpecialistReview(1.0),
    }

    result = aggregate_reviews(reviews, request())

    assert result.global_confidence == 0.85
    assert len(result.findings) == 1
    assert result.findings[0].severity is Severity.CRITICAL
    assert result.findings[0].supporting_agents == (AgentType.QUALITY,)
    assert result.findings[0].confidence == 0.8


def test_all_four_specialist_results_are_required() -> None:
    with pytest.raises(ValueError, match="All four specialist results"):
        aggregate_reviews({AgentType.SECURITY: SpecialistReview(0.8)}, request())


@pytest.mark.parametrize("confidence", [-0.1, 1.1, float("nan"), float("inf")])
def test_specialist_confidence_must_be_finite_and_between_zero_and_one(confidence: float) -> None:
    reviews = {agent: SpecialistReview(0.8) for agent in AgentType}
    reviews[AgentType.SECURITY] = SpecialistReview(confidence)

    with pytest.raises(ValueError, match="between 0 and 1"):
        aggregate_reviews(reviews, request())
