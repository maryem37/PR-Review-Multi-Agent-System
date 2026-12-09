"""Run the four specialist reviews concurrently with LangGraph."""

from collections.abc import Awaitable, Callable, Mapping
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.review.aggregator import aggregate_reviews, validate_specialist_review
from backend.app.review.diffs import parse_review_input
from backend.app.review.models import AgentType, ReviewInput, ReviewResult, SpecialistReview


Reviewer = Callable[[ReviewInput], Awaitable[SpecialistReview]]
_AGENTS = tuple(agent.value for agent in AgentType)


def _merge_reviews(
    existing: dict[str, SpecialistReview],
    update: dict[str, SpecialistReview],
) -> dict[str, SpecialistReview]:
    overlap = existing.keys() & update.keys()
    if overlap:
        raise ValueError(f"Duplicate specialist result: {', '.join(sorted(overlap))}")
    return {**existing, **update}


class _ReviewState(TypedDict):
    request: ReviewInput
    specialist_reviews: Annotated[dict[str, SpecialistReview], _merge_reviews]
    result: ReviewResult


def build_review_graph(reviewers: Mapping[AgentType | str, Reviewer]):
    """Build a graph with one independently injectable model adapter per agent."""
    normalized: dict[AgentType, Reviewer] = {}
    for key, reviewer in reviewers.items():
        try:
            agent = AgentType(key)
        except ValueError:
            raise ValueError(f"Unknown review specialist: {key}") from None
        normalized[agent] = reviewer
    if set(normalized) != set(AgentType):
        raise ValueError("Review graph requires security, quality, tests, and docs reviewers")

    workflow = StateGraph(_ReviewState)
    for agent in AgentType:
        reviewer = normalized[agent]

        async def run_specialist(state: _ReviewState, *, _agent: AgentType = agent, _reviewer: Reviewer = reviewer):
            request = state["request"]
            response = await _reviewer(request)
            validated = validate_specialist_review(_agent, response, request)
            return {"specialist_reviews": {_agent.value: validated}}

        workflow.add_node(agent.value, run_specialist)
        workflow.add_edge(START, agent.value)

    async def aggregate(state: _ReviewState):
        reviews = {
            AgentType(agent): result
            for agent, result in state["specialist_reviews"].items()
        }
        return {"result": aggregate_reviews(reviews, state["request"])}

    workflow.add_node("aggregate", aggregate)
    workflow.add_edge(_AGENTS, "aggregate")
    workflow.add_edge("aggregate", END)
    return workflow.compile()


async def review_diff(
    diff: str,
    reviewers: Mapping[AgentType | str, Reviewer],
) -> ReviewResult:
    """Reject unsupported or oversized diffs before building or running agents."""
    request = parse_review_input(diff)
    graph = build_review_graph(reviewers)
    result = await graph.ainvoke({"request": request, "specialist_reviews": {}})
    return result["result"]
