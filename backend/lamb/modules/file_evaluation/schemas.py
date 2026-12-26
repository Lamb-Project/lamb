"""
Pydantic schemas for the file_evaluation module API.

Only module-specific models live here. Core LAMB models (users, activities,
organisations) are defined elsewhere.
"""
import math
from typing import Annotated, Optional, List, Literal

from fastapi import HTTPException
from pydantic import BaseModel, BeforeValidator, Field, field_validator, model_validator


# ── Grades ─────────────────────────────────────────────────────────────────

def _finite_input(value):
    # A huge JSON exponent becomes infinity. FastAPI's default validation response
    # would echo it back as a JSON number and fail while encoding the error.
    if isinstance(value, float) and not math.isfinite(value):
        raise HTTPException(422, "Enter a grade from 0 to 10.")
    return value


Score = Annotated[float, Field(strict=True, ge=0, le=10, allow_inf_nan=False), BeforeValidator(_finite_input)]


class GradeRequest(BaseModel):
    file_submission_id: str
    score: Score
    comment: Optional[str] = None


class SeenGrade(BaseModel):
    score: Optional[float] = None
    comment: Optional[str] = None


class GradeUpdate(BaseModel):
    score: Score
    comment: Optional[str] = None
    # The final grade on the teacher's screen. Leave it out if there was none.
    seen: Optional[SeenGrade] = None
    acknowledged_failure: bool = Field(default=False, strict=True)


class GradeProposal(BaseModel):
    file_submission_id: str = Field(min_length=1)
    ai_score: Score
    ai_comment: Optional[str]
    acknowledged_failure: bool = Field(default=False, strict=True)


class AcceptGrades(BaseModel):
    proposals: List[GradeProposal] = Field(min_length=1, max_length=50)

    @field_validator("proposals")
    @classmethod
    def once_per_submission(cls, proposals):
        if len({item.file_submission_id for item in proposals}) != len(proposals):
            raise ValueError("Select each submission only once.")
        if any(p.ai_score < 5 and not p.acknowledged_failure for p in proposals):
            raise ValueError("Acknowledge each proposed grade below 5/10 before confirming this page.")
        return proposals


class GradeResponse(BaseModel):
    id: str
    file_submission_id: str
    ai_score: Optional[float] = None
    ai_comment: Optional[str] = None
    ai_evaluated_at: Optional[int] = None
    score: Optional[float] = None
    comment: Optional[str] = None
    created_at: Optional[int] = None
    updated_at: Optional[int] = None


# ── File Submissions ───────────────────────────────────────────────────────

class FileSubmissionResponse(BaseModel):
    id: str
    activity_id: int
    file_name: str
    file_size: Optional[int] = None
    file_type: Optional[str] = None
    uploaded_by: str
    uploaded_at: Optional[int] = None
    group_code: Optional[str] = None
    group_display_name: Optional[str] = None
    max_group_members: int = 1
    student_note: Optional[str] = None
    evaluation_status: Optional[str] = None
    evaluation_started_at: Optional[int] = None
    evaluation_error: Optional[str] = None
    grade: Optional[GradeResponse] = None


# ── Student Submissions ────────────────────────────────────────────────────

class StudentSubmissionResponse(BaseModel):
    id: str
    file_submission_id: str
    student_id: str
    activity_id: int
    joined_at: Optional[int] = None
    sent_to_moodle: bool = False
    sent_to_moodle_at: Optional[int] = None
    student_name: Optional[str] = None


# ── Combined views ─────────────────────────────────────────────────────────

class SubmissionView(BaseModel):
    file_submission: FileSubmissionResponse
    student_submission: StudentSubmissionResponse
    student_name: Optional[str] = None
    student_email: Optional[str] = None
    is_group_leader: bool = False
    group_member_count: Optional[int] = None


# ── Group join flow ────────────────────────────────────────────────────────

class GroupCodeSubmission(BaseModel):
    group_code: str

class GroupCodeResponse(BaseModel):
    success: bool
    message: str
    submission: Optional[SubmissionView] = None


# ── Activity setup config (stored in lti_activities.setup_config JSON) ─────

class FileEvalSetupConfig(BaseModel):
    title: Optional[str] = None
    evaluator_id: Optional[str] = None
    submission_type: Literal["individual", "group"] = "individual"
    max_group_size: Optional[int] = None
    deadline: Optional[str] = None
    language: str = "en"

    @model_validator(mode='before')
    @classmethod
    def legacy_submission_type(cls, data):
        if isinstance(data, dict) and data.get('submission_type') is None and 'activity_type' in data:
            return {**data, 'submission_type': data.get('activity_type') or 'individual'}
        return data

    @model_validator(mode='after')
    def validate_group_size(self):
        if self.submission_type == 'group':
            if self.max_group_size is None:
                raise ValueError('max_group_size is required for group submissions')
            if not (2 <= self.max_group_size <= 20):
                raise ValueError('max_group_size must be between 2 and 20')
        else:
            self.max_group_size = None
        return self

    @field_validator('language', mode='before')
    @classmethod
    def normalize_language(cls, v):
        if isinstance(v, str):
            v = v.lower()
            if v not in ('en', 'es', 'ca', 'eu'):
                return 'en'
        return v


# ── Evaluation control ─────────────────────────────────────────────────────

class StartEvaluationRequest(BaseModel):
    file_submission_ids: List[str]
    resume_only: bool = False

class EvaluationStatusResponse(BaseModel):
    overall_status: str
    counts: dict
    submissions: list


# ── Activity view (student portal) ────────────────────────────────────────

class StudentActivityViewResponse(BaseModel):
    activity_id: int
    activity_name: Optional[str] = None
    setup_config: Optional[FileEvalSetupConfig] = None
    submission: Optional[SubmissionView] = None
    can_submit: bool = True
