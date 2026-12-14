"""Append-only event writes and monthly cost aggregation reads."""

from datetime import datetime
from decimal import Decimal


def append_event(
    connection,
    *,
    repository: str,
    review_id: str,
    pull_request_number: int,
    event_type: str,
    agent_type: str | None = None,
    provider: str | None = None,
    model: str | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: Decimal = Decimal("0"),
    occurred_at: datetime | None = None,
) -> int:
    cursor = connection.cursor()
    try:
        cursor.execute(
            """INSERT INTO agent_events
                   (occurred_at, repository, review_id, pull_request_number,
                    event_type, agent_type, provider, model,
                    input_tokens, output_tokens, cost_usd)
               VALUES (COALESCE(%s::timestamptz, clock_timestamp()), %s, %s, %s,
                       %s, %s, %s, %s, %s, %s, %s)
               RETURNING event_id""",
            (
                occurred_at,
                repository,
                review_id,
                pull_request_number,
                event_type,
                agent_type,
                provider,
                model,
                input_tokens,
                output_tokens,
                cost_usd,
            ),
        )
        row = cursor.fetchone()
        connection.commit()
        return int(row[0])
    finally:
        cursor.close()


def monthly_cost(connection, *, repository: str, month_start: datetime) -> Decimal:
    cursor = connection.cursor()
    try:
        cursor.execute(
            """SELECT COALESCE(sum(total_cost_usd), 0)
               FROM agent_event_cost_monthly
               WHERE month_start = %s::timestamptz AND repository = %s""",
            (month_start, repository),
        )
        row = cursor.fetchone()
        return Decimal(row[0])
    finally:
        cursor.close()
