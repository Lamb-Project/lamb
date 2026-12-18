"""
Analytics Router for Creator Interface
Provides endpoints for chat analytics and usage insights.

Endpoints:
- GET /creator/analytics/assistant/{id}/chats - List chats for an assistant
- GET /creator/analytics/assistant/{id}/chats/export - Download filtered message rows
- GET /creator/analytics/assistant/{id}/chats/{chat_id} - Get chat detail
- GET /creator/analytics/assistant/{id}/stats - Get usage statistics
- GET /creator/analytics/assistant/{id}/timeline - Get activity timeline

Privacy:
- Organization configuration determines if user data is anonymized (default: yes)
- Activity instructors read the activities they teach. Aggregate access excludes transcripts.

Created: December 27, 2025
"""

from fastapi import APIRouter, HTTPException, Request, Query, Depends, Response
from fastapi.security import HTTPBearer
from pydantic import BaseModel, Field
import sqlite3
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta
import json

from lamb.services.chat_analytics_service import ChatAnalyticsService
from lamb.services.assistant_service import AssistantService
from lamb.database_manager import LambDatabaseManager
from lamb.auth_context import AuthContext, get_auth_context
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="API")

router = APIRouter(tags=["Analytics"])
security = HTTPBearer()

# Initialize services
analytics_service = ChatAnalyticsService()
assistant_service = AssistantService()
db_manager = LambDatabaseManager()


def _date_range(start_date: Optional[str], end_date: Optional[str]):
    """The bounds of an analytics date filter. A bare date as the end bound means the whole of that day,
    as in the activity analysis (lamb.services.activity_analysis.period): "until 2026-12-14" includes the
    14th. Until 14 December 2026 these routes read it as midnight at its start, so a one-day range was
    always empty and LEGATUS reported "none" for conversations that exist (JAP PAG-05)."""
    try:
        start = datetime.fromisoformat(start_date.replace('Z', '+00:00')) if start_date else None
        end = datetime.fromisoformat(end_date.replace('Z', '+00:00')) if end_date else None
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Invalid date format: {e}")
    if end is not None and len(end_date.strip()) == 10:
        end += timedelta(days=1, microseconds=-1)
    return start, end


# --- Pydantic Models ---

class ChatSummary(BaseModel):
    id: str
    title: str
    user_id: Optional[str] = None
    user_name: Optional[str] = None
    user_email: Optional[str] = None
    message_count: int
    created_at: str
    updated_at: str
    source: str = 'unknown'


class ChatListResponse(BaseModel):
    chats: List[ChatSummary]
    total: int
    page: int
    per_page: int
    total_pages: int


class ChatUser(BaseModel):
    id: Optional[str] = None
    name: Optional[str] = None
    email: Optional[str] = None


class ChatMessage(BaseModel):
    id: str
    role: str
    content: str
    timestamp: Optional[str] = None
    interrupted: bool = False
    attachment_count: int = 0


class ChatDetailResponse(BaseModel):
    id: str
    title: str
    user: ChatUser
    created_at: str
    updated_at: str
    messages: List[ChatMessage]


class AnalyticsPeriod(BaseModel):
    start: Optional[str] = None
    end: Optional[str] = None


class AnalyticsStats(BaseModel):
    total_chats: int
    unique_users: int
    total_messages: int
    avg_messages_per_chat: float


class AnalyticsStatsResponse(BaseModel):
    assistant_id: int
    period: AnalyticsPeriod
    stats: AnalyticsStats


class TimelineDataPoint(BaseModel):
    date: str
    chat_count: int
    message_count: int


class AnalyticsTimelineResponse(BaseModel):
    assistant_id: int
    period: str
    data: List[TimelineDataPoint]


# --- Helper Functions ---

def check_assistant_access_for_analytics(auth: AuthContext, assistant_id: int) -> str:
    """The reader's access to an assistant's conversations (lamb.teacher_access):

    'full' (owner or system administrator), 'activity' (a teacher of an activity that uses the
    assistant: those activities' conversations only), 'aggregate' (organization administrator:
    counts only), 'none'."""
    from lamb.teacher_access import level
    return level(auth, assistant_id)


def _require_chat_access(auth, assistant_id):
    level = check_assistant_access_for_analytics(auth, assistant_id)
    if level == 'aggregate':
        raise HTTPException(403, "Chat content is not available. Use the stats or timeline endpoints for aggregate data.")
    if level not in ('full', 'activity'):
        raise HTTPException(403, "You don't have access to this assistant's analytics")


def get_anonymize_setting(org: Dict[str, Any]) -> bool:
    """
    Get anonymization setting from organization config.
    Default: True (anonymize user data)
    """
    try:
        config = org.get('config', {})
        
        # Check if config is a string (JSON) and parse it
        if isinstance(config, str):
            config = json.loads(config)
        
        # Look for analytics settings in org config
        analytics_config = config.get('analytics', {})
        
        # Default to anonymized (privacy first)
        return analytics_config.get('anonymize_users') is not False
        
    except Exception as e:
        logger.warning(f"Error getting anonymize setting: {e}")
        return True  # Default to anonymized


# --- Endpoints ---

def require_analysis_access(auth, assistant_id):
    if check_assistant_access_for_analytics(auth, assistant_id) not in ('full', 'activity'):
        raise HTTPException(403, 'Analysis reports require access to conversation content')


def require_report_activity_access(auth, assistant_id, report):
    service = analytics_service.for_auth(auth)
    try:
        visible = service.can_read_references(assistant_id, report.get('evidence'))
    except sqlite3.Error:
        raise HTTPException(503, 'Unable to verify report sources. Try again later.') from None
    if not visible:
        raise HTTPException(403, 'This report includes conversations you can no longer access')


class AnalysisReportInput(BaseModel):
    title: str = Field(min_length=1, max_length=250)
    content: str = Field(min_length=1, max_length=100000)
    reviewed_chat_ids: List[str]


@router.get('/assistant/{assistant_id}/analysis-context')
def analysis_context(assistant_id: int, response: Response, start_date: Optional[str] = None,
                     end_date: Optional[str] = None, dimensions: str = 'full',
                     limit: int = Query(20, ge=1, le=50), scenario_id: Optional[str] = None,
                     auth: AuthContext = Depends(get_auth_context)):
    from lamb.services.activity_analysis import AnalysisStore, DIMENSIONS
    from lamb.aac.learning_scenarios import ScenarioStore
    require_analysis_access(auth, assistant_id)
    scenario = ScenarioStore(auth).get(scenario_id) if scenario_id else None
    response.headers['Cache-Control'] = 'private, no-store'
    return AnalysisStore().prepare(auth, assistant_id, analytics_service.for_auth(auth), start=start_date, end=end_date,
        dimensions=DIMENSIONS if dimensions == 'full' else dimensions.split(','), limit=limit, scenario=scenario)


@router.get('/assistant/{assistant_id}/analysis-reports')
def analysis_reports(assistant_id: int, response: Response, auth: AuthContext = Depends(get_auth_context)):
    from lamb.services.activity_analysis import AnalysisStore
    require_analysis_access(auth, assistant_id)
    response.headers['Cache-Control'] = 'private, no-store'
    store = AnalysisStore()
    visible = []
    for summary in store.list(auth, assistant_id):
        try:
            require_report_activity_access(auth, assistant_id, store.get(auth, assistant_id, summary['id']))
            visible.append(summary)
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
    return visible


@router.get('/assistant/{assistant_id}/analysis-reports/{report_id}')
def analysis_report(assistant_id: int, report_id: str, response: Response, draft: bool = False,
                    auth: AuthContext = Depends(get_auth_context)):
    from lamb.services.activity_analysis import AnalysisStore
    require_analysis_access(auth, assistant_id)
    response.headers['Cache-Control'] = 'private, no-store'
    report = AnalysisStore().get(auth, assistant_id, report_id, draft=draft)
    require_report_activity_access(auth, assistant_id, report)
    return report


@router.post('/assistant/{assistant_id}/analysis-reports/{report_id}')
def save_analysis_report(assistant_id: int, report_id: str, body: AnalysisReportInput, response: Response,
                         auth: AuthContext = Depends(get_auth_context)):
    from lamb.services.activity_analysis import AnalysisStore
    require_analysis_access(auth, assistant_id)
    response.headers['Cache-Control'] = 'private, no-store'
    store = AnalysisStore()
    require_report_activity_access(auth, assistant_id, store.get(auth, assistant_id, report_id, draft=True))
    return store.save_report(auth, assistant_id, report_id, body.title, body.content, body.reviewed_chat_ids)

@router.get(
    "/assistant/{assistant_id}/chats",
    response_model=ChatListResponse,
    summary="List chats for an assistant",
    description="Get paginated list of chat conversations for a specific assistant"
)
async def list_assistant_chats(
    request: Request,
    assistant_id: int,
    start_date: Optional[str] = Query(None, description="Filter from date (ISO format)"),
    end_date: Optional[str] = Query(None, description="Filter until date (ISO format)"),
    user_id: Optional[str] = Query(None, description="Filter by user ID"),
    search_content: Optional[str] = Query(None, description="Search for content in chat messages (supports SQLite wildcards % and _)"),
    page: int = Query(1, ge=1, description="Page number"),
    per_page: int = Query(20, ge=1, le=100, description="Items per page"),
    auth: AuthContext = Depends(get_auth_context)
):
    """List all chats for an assistant with optional date and user filtering"""
    
    _require_chat_access(auth, assistant_id)
    
    # Parse dates (a bare end date covers that whole day)
    start_dt, end_dt = _date_range(start_date, end_date)
    
    # Get anonymization setting
    anonymize = get_anonymize_setting(auth.organization)
    
    # Get chats
    result = analytics_service.for_auth(auth).get_chats_for_assistant(
        assistant_id=assistant_id,
        start_date=start_dt,
        end_date=end_dt,
        user_id=user_id,
        search_content=search_content,
        page=page,
        per_page=per_page,
        anonymize_users=anonymize
    )
    
    if "error" in result:
        raise HTTPException(status_code=500, detail=result["error"])
    
    return result


@router.get("/assistant/{assistant_id}/chats/export", summary="Download the filtered chat history as CSV")
def export_assistant_chats(
    assistant_id: int,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    user_id: Optional[str] = None,
    search_content: Optional[str] = None,
    format: str = Query("csv", pattern="^csv$"),
    auth: AuthContext = Depends(get_auth_context),
):
    from lamb.services.chat_csv import ChatCSV

    _require_chat_access(auth, assistant_id)
    assistant = db_manager.get_assistant_by_id(assistant_id)
    if not assistant:
        raise HTTPException(404, "Assistant not found")
    start, end = _date_range(start_date, end_date)
    anonymize = get_anonymize_setting(auth.organization)
    chats, params = analytics_service.for_auth(auth).chat_query(
        assistant_id, start, end, user_id, search_content, anonymize)
    selection = f"""SELECT id, title, created_at, updated_at, chat, ? AS assistant_id,
                       ? AS assistant_name, COALESCE(NULLIF(user_name, ''), 'Anonymous') AS user_label
                     FROM ({chats})"""
    return ChatCSV(db_manager, selection, [assistant_id, assistant.name, *params],
                   name=assistant.name, organization_id=assistant.organization_id, actor_id=auth.user["id"],
                   target_type="assistant", target_id=assistant_id,
                   filters={"start_date": start_date, "end_date": end_date, "user_id": user_id,
                            "search_content": search_content, "anonymize_users": anonymize})


@router.get(
    "/assistant/{assistant_id}/chats/{chat_id}",
    response_model=ChatDetailResponse,
    summary="Get chat details",
    description="Get detailed chat conversation with all messages"
)
async def get_chat_detail(
    request: Request,
    assistant_id: int,
    chat_id: str,
    auth: AuthContext = Depends(get_auth_context)
):
    """Get detailed chat conversation including all messages"""
    
    _require_chat_access(auth, assistant_id)
    
    # Get anonymization setting
    anonymize = get_anonymize_setting(auth.organization)
    
    # Get chat detail
    result = analytics_service.for_auth(auth).get_chat_detail(
        chat_id=chat_id,
        assistant_id=assistant_id,
        anonymize_users=anonymize
    )
    
    if not result:
        raise HTTPException(status_code=404, detail="Chat not found or not associated with this assistant")
    if anonymize and result.get("user", {}).get("id") is None:
        result["user"] = {"id": None, "name": None, "email": None}
    
    return result


@router.get(
    "/assistant/{assistant_id}/stats",
    response_model=AnalyticsStatsResponse,
    summary="Get assistant statistics",
    description="Get usage statistics for an assistant"
)
async def get_assistant_stats(
    request: Request,
    assistant_id: int,
    start_date: Optional[str] = Query(None, description="Stats from date (ISO format)"),
    end_date: Optional[str] = Query(None, description="Stats until date (ISO format)"),
    auth: AuthContext = Depends(get_auth_context)
):
    """Get usage statistics for an assistant"""
    
    
    # Check access - stats are available to 'full' and 'aggregate' access levels
    access_level = check_assistant_access_for_analytics(auth, assistant_id)
    if access_level == 'none':
        raise HTTPException(status_code=403, detail="You don't have access to this assistant's analytics")
    
    # Parse dates (a bare end date covers that whole day)
    start_dt, end_dt = _date_range(start_date, end_date)
    
    # Get stats
    result = analytics_service.for_auth(auth).get_assistant_stats(
        assistant_id=assistant_id,
        start_date=start_dt,
        end_date=end_dt
    )
    
    if "error" in result:
        raise HTTPException(status_code=500, detail=result["error"])
    
    return result


@router.get(
    "/assistant/{assistant_id}/timeline",
    response_model=AnalyticsTimelineResponse,
    summary="Get activity timeline",
    description="Get chat activity over time for an assistant"
)
async def get_assistant_timeline(
    request: Request,
    assistant_id: int,
    period: str = Query("day", description="Aggregation period: day, week, or month"),
    start_date: Optional[str] = Query(None, description="Timeline from date (ISO format)"),
    end_date: Optional[str] = Query(None, description="Timeline until date (ISO format)"),
    auth: AuthContext = Depends(get_auth_context)
):
    """Get chat activity timeline for an assistant"""
    
    
    # Check access - timeline is available to 'full' and 'aggregate' access levels
    access_level = check_assistant_access_for_analytics(auth, assistant_id)
    if access_level == 'none':
        raise HTTPException(status_code=403, detail="You don't have access to this assistant's analytics")
    
    # Validate period
    if period not in ["day", "week", "month"]:
        raise HTTPException(status_code=400, detail="Period must be 'day', 'week', or 'month'")
    
    # Parse dates (a bare end date covers that whole day)
    start_dt, end_dt = _date_range(start_date, end_date)
    
    # Get timeline
    result = analytics_service.for_auth(auth).get_assistant_timeline(
        assistant_id=assistant_id,
        period=period,
        start_date=start_dt,
        end_date=end_dt
    )
    
    if "error" in result:
        raise HTTPException(status_code=500, detail=result["error"])
    
    return result
