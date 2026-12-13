"""V2 offline planner. Never discovers credentials or connects to a model provider."""
from vpass.workflow.service import resolve_query

def plan_question(query: str) -> dict:
    return resolve_query(query)
