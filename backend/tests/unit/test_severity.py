import pytest

from backend.app.review.aggregator import aggregate_reviews
from backend.app.review.diffs import parse_review_input
from backend.app.review.models import AgentFinding, AgentType, Severity, SpecialistReview


def test_severity_enum_contains_only_the_four_specified_values() -> None:
    assert {severity.value for severity in Severity} == {"CRITICAL", "MAJOR", "MINOR", "INFO"}


@pytest.mark.parametrize("severity", ["BLOCKER", "critical", "HIGH"])
def test_invalid_severity_is_rejected(severity: str) -> None:
    diff = "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -0,0 +1 @@\n+value = 1\n"
    request = parse_review_input(diff)
    reviews = {agent: SpecialistReview(0.8) for agent in AgentType}
    reviews[AgentType.SECURITY] = SpecialistReview(
        0.8,
        (AgentFinding(severity, "test", "app.py", 1, 0.8, "Invalid severity."),),
    )

    with pytest.raises(ValueError, match="CRITICAL, MAJOR, MINOR, or INFO"):
        aggregate_reviews(reviews, request)
