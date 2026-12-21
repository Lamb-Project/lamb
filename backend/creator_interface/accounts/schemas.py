"""Creator account, sharing and file request and response models."""

from typing import Optional, List
from creator_interface.list_page import ListPage
from pydantic import BaseModel, EmailStr, StrictInt


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class LoginSuccessResponse(BaseModel):
    success: bool = True
    data: dict


class LoginErrorResponse(BaseModel):
    success: bool = False
    error: str


class SignupRequest(BaseModel):
    email: EmailStr
    name: str
    password: str
    secret_key: str


class SignupSuccessResponse(BaseModel):
    success: bool = True
    message: str


class SignupErrorResponse(BaseModel):
    success: bool = False
    error: str


class UserResponse(BaseModel):
    id: int
    # Plain str, not EmailStr: response models must be able to serialise every
    # address the write path accepted. EmailStr rejects reserved TLDs (.test,
    # .local), which turned a stored address into an unhandled 500 (#460).
    email: str
    name: str
    role: str
    user_config: dict


class ListUsersResponse(BaseModel):
    success: bool = True
    data: list[UserResponse]


class CreateUserAdminRequest(BaseModel):
    email: EmailStr
    name: str
    password: str
    role: str = "user"
    user_type: str = "creator"  # 'creator' or 'end_user'
    organization_id: Optional[int] = None


class CreateUserAdminResponse(BaseModel):
    success: bool = True
    message: str


class UpdatePasswordAdminRequest(BaseModel):
    email: EmailStr
    new_password: str


class UpdatePasswordAdminResponse(BaseModel):
    success: bool = True
    message: str


class FileInfo(BaseModel):
    name: str
    path: str


class ListFilesResponse(BaseModel):
    files: list[FileInfo]


class UploadFileResponse(BaseModel):
    path: str
    name: str


class DeleteFileResponse(BaseModel):
    success: bool = True
    message: str


class LambHelperRequest(BaseModel):
    question: str


class LambHelperResponse(BaseModel):
    success: bool = True
    response: str


class EmailRoleUpdateRequest(BaseModel):
    email: EmailStr
    role: str


class EmailRoleUpdateResponse(BaseModel):
    success: bool = True
    message: str
    data: dict


class RoleUpdateRequest(BaseModel):
    role: str


class RoleUpdateResponse(BaseModel):
    success: bool = True
    message: str
    data: dict


class CurrentUserResponse(BaseModel):
    id: int
    email: str  # see UserResponse.email — #460
    name: str


class ErrorResponse(BaseModel):
    # FastAPI qualifies this name because another module also has an ErrorResponse.
    # Preserve the existing component name for generated clients of /creator/news.
    __module__ = "creator_interface.main"
    success: bool = False
    error: str


class NewsResponse(BaseModel):
    success: bool = True
    content: str
    lang: str


class UpdateSharesRequest(BaseModel):
    """Request body for updating assistant shares"""
    user_emails: List[str]
    expected_user_ids: Optional[List[StrictInt]] = None


class ShareUserResponse(BaseModel):
    """Response model for a shared user"""
    user_id: int
    user_email: str
    user_name: str
    shared_at: int
    shared_by_name: str


class OrganizationUserResponse(BaseModel):
    """Response model for organization user in sharing UI"""
    email: str
    name: str
    user_type: str


class SharingPermissionResponse(BaseModel):
    """Response model for sharing permission check"""
    can_share: bool
    message: str = ""


class AdminUserPage(ListPage[dict]):
    unfiltered_total: int


class QuestionRequest(BaseModel):
    question: str


class EmailRoleUpdate(BaseModel):
    email: EmailStr
    role: str
