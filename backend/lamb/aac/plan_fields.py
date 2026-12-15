"""Shared validation for new LEGATUS proposals, before any approval or resource lookup."""
import re
import uuid
from collections.abc import Container

STEP_ID = re.compile(r'[a-z][a-z0-9_]{0,39}')
Problem = tuple[str, str]


def dependency_problem(after, when, previous: Container[str]) -> Problem | None:
    if when not in ('success', 'failure', 'always'):
        return 'when', 'Use success, failure or always.'
    if after is None:
        if when == 'failure':
            return 'after', 'Name the earlier step whose failure triggers this step.'
        return None
    if not isinstance(after, str) or not STEP_ID.fullmatch(after):
        return 'after', 'Give the id of one earlier step as text.'
    if after not in previous:
        return 'after', f'"{after}" is not an earlier step of this plan.'
    return None


def report_problem(report) -> Problem | None:
    """An absent analysis id means a QA report. A malformed one must never choose that destination."""
    if report is None:
        return None
    if not isinstance(report, dict) or set(report) - {'title', 'assistant_id', 'analysis_id'}:
        return 'report', 'Give a title, an assistant_id, and only for an activity analysis its analysis_id.'
    title = report.get('title')
    if not isinstance(title, str) or not title.strip() or len(title) > 250:
        return 'report.title', 'Give a report title of 1 to 250 characters.'
    assistant = report.get('assistant_id')
    if not ((isinstance(assistant, str) and assistant.strip()) or (type(assistant) is int and assistant > 0)):
        return 'report.assistant_id', 'Give an assistant id or name.'
    analysis = report.get('analysis_id')
    if analysis is not None:
        if isinstance(analysis, str):
            try:
                uuid.UUID(analysis)
                return None
            except ValueError:
                pass
        return 'report.analysis_id', 'Give the UUID of an existing activity analysis draft, or omit this field for a QA report.'
    return None
