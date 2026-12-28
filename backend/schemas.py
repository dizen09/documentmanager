"""Request and response models for the public REST API."""

from datetime import date
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _validate_iso(value: str) -> str:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Дата должна быть реальной датой в формате ГГГГ-ММ-ДД") from exc
    if parsed.isoformat() != value:
        raise ValueError("Используйте формат ГГГГ-ММ-ДД")
    return value


class DocumentFields(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=250)
    category: str = Field(min_length=1, max_length=100)
    date: str
    description: str = Field(default="", max_length=5000)
    status: str = Field(min_length=1, max_length=50)
    document_type: str = Field(default="Общее", min_length=1, max_length=50)
    branch_id: Optional[int] = Field(default=None, ge=1)
    department_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("date")
    @classmethod
    def validate_iso_date(cls, value: str) -> str:
        return _validate_iso(value)


class DocumentCreate(DocumentFields):
    pass


class DocumentUpdate(BaseModel):
    """Partial update: omitted fields keep their current values."""

    model_config = ConfigDict(str_strip_whitespace=True)
    title: Optional[str] = Field(default=None, min_length=1, max_length=250)
    category: Optional[str] = Field(default=None, min_length=1, max_length=100)
    date: Optional[str] = None
    description: Optional[str] = Field(default=None, max_length=5000)
    status: Optional[str] = Field(default=None, min_length=1, max_length=50)
    document_type: Optional[str] = Field(default=None, min_length=1, max_length=50)
    branch_id: Optional[int] = Field(default=None, ge=1)
    department_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("date")
    @classmethod
    def validate_iso_date(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return _validate_iso(value)


class DocumentRead(DocumentFields):
    id: int
    created_by: Optional[str] = None
    created_at: Optional[str] = None
    updated_by: Optional[str] = None
    updated_at: Optional[str] = None
    branch_name: Optional[str] = None
    department_name: Optional[str] = None
    archived_at: Optional[str] = None
    archived_by: Optional[str] = None

    model_config = ConfigDict(from_attributes=True, str_strip_whitespace=True)


class DocumentList(BaseModel):
    items: list[DocumentRead]
    total: int
    limit: int
    offset: int


class StatusCount(BaseModel):
    value: str
    count: int


class DocumentStats(BaseModel):
    total: int
    status_counts: list[StatusCount]
    categories: list[str]
    statuses: list[str]


class DocumentHistoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    document_id: int
    action: str
    actor: Optional[str] = None
    details: str = ""
    created_at: str


class HealthRead(BaseModel):
    status: str
    service: str
    version: str


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    role: str


class UserProfileRead(UserRead):
    full_name: str = ""
    display_name: str = ""
    position: str = ""
    branch_id: Optional[int] = None
    department_id: Optional[int] = None
    branch_name: Optional[str] = None
    department_name: Optional[str] = None
    is_branch_head: bool = False
    is_department_head: bool = False


class AttachmentRead(BaseModel):
    """Public attachment metadata; the internal stored_name is never exposed."""

    model_config = ConfigDict(from_attributes=True)
    id: int
    document_id: int
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    uploaded_by: Optional[str] = None
    uploaded_at: str
    ocr_status: str = "pending"
    ocr_chars: int = 0


class AttachmentOcrRead(BaseModel):
    """Recognized text of an attachment (OCR or embedded PDF text)."""

    attachment_id: int
    status: str
    chars: int
    text: str


class UserCreate(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=8, max_length=200)
    role: str = Field(pattern="^(admin|editor|viewer)$")
    full_name: str = Field(default="", max_length=200)
    position: str = Field(default="", max_length=150)
    branch_id: Optional[int] = Field(default=None, ge=1)
    department_id: Optional[int] = Field(default=None, ge=1)


class RoleUpdate(BaseModel):
    role: str = Field(pattern="^(admin|editor|viewer)$")


class UserUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    full_name: Optional[str] = Field(default=None, max_length=200)
    position: Optional[str] = Field(default=None, max_length=150)
    branch_id: Optional[int] = Field(default=None, ge=1)
    department_id: Optional[int] = Field(default=None, ge=1)
    role: Optional[str] = Field(default=None, pattern="^(admin|editor|viewer)$")


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=8, max_length=200)


# ---------------------------------------------------------------------------
# Organization
# ---------------------------------------------------------------------------

class BranchCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=150)
    code: str = Field(default="", max_length=50)
    city: str = Field(default="", max_length=100)
    address: str = Field(default="", max_length=300)
    head_user_id: Optional[int] = Field(default=None, ge=1)


class BranchUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: Optional[str] = Field(default=None, min_length=1, max_length=150)
    code: Optional[str] = Field(default=None, max_length=50)
    city: Optional[str] = Field(default=None, max_length=100)
    address: Optional[str] = Field(default=None, max_length=300)
    head_user_id: Optional[int] = Field(default=None, ge=1)


class DepartmentCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=150)
    head_user_id: Optional[int] = Field(default=None, ge=1)


class DepartmentUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: Optional[str] = Field(default=None, min_length=1, max_length=150)
    head_user_id: Optional[int] = Field(default=None, ge=1)


# ---------------------------------------------------------------------------
# Correspondence
# ---------------------------------------------------------------------------

class CorrespondenceCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    kind: str = Field(pattern="^(incoming|outgoing)$")
    subject: str = Field(min_length=1, max_length=500)
    sender: str = Field(default="", max_length=250)
    recipient: str = Field(default="", max_length=250)
    summary: str = Field(default="", max_length=5000)
    received_date: Optional[str] = None
    sent_date: Optional[str] = None
    assignee: str = Field(default="", max_length=150)
    due_date: Optional[str] = None
    status: str = Field(default="", max_length=50)
    branch_id: Optional[int] = Field(default=None, ge=1)
    department_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("received_date", "sent_date", "due_date")
    @classmethod
    def validate_optional_date(cls, value: Optional[str]) -> Optional[str]:
        if value in (None, ""):
            return None
        return _validate_iso(value)


class CorrespondenceUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    subject: Optional[str] = Field(default=None, min_length=1, max_length=500)
    sender: Optional[str] = Field(default=None, max_length=250)
    recipient: Optional[str] = Field(default=None, max_length=250)
    summary: Optional[str] = Field(default=None, max_length=5000)
    received_date: Optional[str] = None
    sent_date: Optional[str] = None
    assignee: Optional[str] = Field(default=None, max_length=150)
    due_date: Optional[str] = None
    branch_id: Optional[int] = Field(default=None, ge=1)
    department_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("received_date", "sent_date", "due_date")
    @classmethod
    def validate_optional_date(cls, value: Optional[str]) -> Optional[str]:
        if value in (None, ""):
            return None
        return _validate_iso(value)


class CorrespondenceStatusUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    status: str = Field(min_length=1, max_length=50)
    comment: str = Field(default="", max_length=1000)


# ---------------------------------------------------------------------------
# Contracts
# ---------------------------------------------------------------------------

class ContractCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    number: str = Field(default="", max_length=100)
    title: str = Field(min_length=1, max_length=500)
    counterparty: str = Field(min_length=1, max_length=250)
    signed_date: Optional[str] = None
    end_date: Optional[str] = None
    amount: Optional[float] = Field(default=None, ge=0)
    currency: str = Field(default="KZT", max_length=10)
    responsible: str = Field(default="", max_length=150)
    status: str = Field(default="Действует", max_length=50)
    description: str = Field(default="", max_length=5000)
    branch_id: Optional[int] = Field(default=None, ge=1)
    department_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("signed_date", "end_date")
    @classmethod
    def validate_optional_date(cls, value: Optional[str]) -> Optional[str]:
        if value in (None, ""):
            return None
        return _validate_iso(value)


class ContractUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    number: Optional[str] = Field(default=None, max_length=100)
    title: Optional[str] = Field(default=None, min_length=1, max_length=500)
    counterparty: Optional[str] = Field(default=None, min_length=1, max_length=250)
    signed_date: Optional[str] = None
    end_date: Optional[str] = None
    amount: Optional[float] = Field(default=None, ge=0)
    currency: Optional[str] = Field(default=None, max_length=10)
    responsible: Optional[str] = Field(default=None, max_length=150)
    status: Optional[str] = Field(default=None, max_length=50)
    description: Optional[str] = Field(default=None, max_length=5000)
    branch_id: Optional[int] = Field(default=None, ge=1)
    department_id: Optional[int] = Field(default=None, ge=1)

    @field_validator("signed_date", "end_date")
    @classmethod
    def validate_optional_date(cls, value: Optional[str]) -> Optional[str]:
        if value in (None, ""):
            return None
        return _validate_iso(value)


# ---------------------------------------------------------------------------
# Approvals and notifications
# ---------------------------------------------------------------------------

class ApprovalCreate(BaseModel):
    approver_ids: list[int] = Field(min_length=1, max_length=20)
    mode: str = Field(default="sequential", pattern="^(sequential|parallel)$")
    comment: str = Field(default="", max_length=1000)


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    decision: str = Field(pattern="^(approve|reject|return)$")
    comment: str = Field(default="", max_length=2000)


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    kind: str
    title: str
    message: str = ""
    link: str = ""
    created_at: str
    read_at: Optional[str] = None
    is_read: bool = False


class NotificationList(BaseModel):
    items: list[NotificationRead]
    unread: int


class AnalyticsQuery(BaseModel):
    date_from: Optional[str] = None
    date_to: Optional[str] = None
    branch_id: Optional[int] = None
    department_id: Optional[int] = None


class MessageResponse(BaseModel):
    status: str = "ok"
    detail: Any = None
