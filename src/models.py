import uuid
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from sqlalchemy import (
    Column,
    String,
    Text,
    Integer,
    DateTime,
    Boolean,
    ForeignKey,
    JSON,
    Float,
    Enum,
    Index,
)
from sqlalchemy.orm import relationship
import enum

from .database import Base


def generate_uuid() -> str:
    return str(uuid.uuid4())


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ContentStatus(str, enum.Enum):
    DRAFT = "draft"
    PENDING_TRANSLATION = "pending_translation"
    TRANSLATING = "translating"
    TRANSLATED = "translated"
    PENDING_COMPLIANCE = "pending_compliance"
    COMPLIANCE_CHECKED = "compliance_checked"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    PUBLISHED = "published"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    ARCHIVED = "archived"


class TaskPriority(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    URGENT = "urgent"


class TaskStatus(str, enum.Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    ESCALATED = "escalated"


class RiskLevel(str, enum.Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ApprovalStatus(str, enum.Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    ESCALATED = "escalated"


class ContentType(str, enum.Enum):
    NEWS = "news"
    PRODUCT_DESCRIPTION = "product_description"
    COMPLIANCE_STATEMENT = "compliance_statement"
    MARKETING = "marketing"
    TECHNICAL_DOCUMENT = "technical_document"


class SourceContent(Base):
    __tablename__ = "source_content"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    title = Column(String(500), nullable=False)
    content = Column(Text, nullable=False)
    content_type = Column(String(50), nullable=False, index=True)
    source_language = Column(String(10), nullable=False)
    target_regions = Column(JSON, nullable=False, default=list)
    target_languages = Column(JSON, nullable=False, default=list)
    topic_tags = Column(JSON, nullable=False, default=list)
    extra_data = Column(JSON, nullable=False, default=dict)
    status = Column(String(50), nullable=False, default=ContentStatus.DRAFT.value, index=True)
    created_by = Column(String(100), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    source_file_path = Column(String(500), nullable=True)
    source_hash = Column(String(64), nullable=True, index=True)
    version = Column(Integer, nullable=False, default=1)
    
    translations = relationship("ContentTranslation", back_populates="source_content", cascade="all, delete-orphan")
    compliance_scans = relationship("ComplianceScan", back_populates="source_content", cascade="all, delete-orphan")
    approvals = relationship("ApprovalTask", back_populates="source_content", cascade="all, delete-orphan")
    complaints = relationship("Complaint", back_populates="source_content", cascade="all, delete-orphan")
    
    __table_args__ = (
        Index("idx_source_status_type", "status", "content_type"),
        Index("idx_source_created_at", "created_at"),
    )


class ContentTranslation(Base):
    __tablename__ = "content_translations"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    source_content_id = Column(String(36), ForeignKey("source_content.id"), nullable=False, index=True)
    target_language = Column(String(10), nullable=False, index=True)
    target_region = Column(String(10), nullable=True, index=True)
    translated_title = Column(String(500), nullable=True)
    translated_content = Column(Text, nullable=True)
    priority = Column(String(20), nullable=False, default=TaskPriority.MEDIUM.value, index=True)
    status = Column(String(50), nullable=False, default=TaskStatus.PENDING.value, index=True)
    translation_engine = Column(String(50), nullable=True)
    assigned_translator_id = Column(String(36), nullable=True, index=True)
    machine_translation = Column(Text, nullable=True)
    human_translation = Column(Text, nullable=True)
    translation_quality_score = Column(Float, nullable=True)
    comments = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    completed_at = Column(DateTime, nullable=True)
    deadline_at = Column(DateTime, nullable=True)
    escalation_count = Column(Integer, nullable=False, default=0)
    
    source_content = relationship("SourceContent", back_populates="translations")
    compliance_scans = relationship("ComplianceScan", back_populates="translation", cascade="all, delete-orphan")
    
    __table_args__ = (
        Index("idx_trans_status_priority", "status", "priority"),
        Index("idx_trans_source_lang", "source_content_id", "target_language"),
    )


class ComplianceRule(Base):
    __tablename__ = "compliance_rules"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    region = Column(String(10), nullable=False, index=True)
    category = Column(String(100), nullable=False, index=True)
    rule_name = Column(String(200), nullable=False)
    rule_description = Column(Text, nullable=True)
    keywords = Column(JSON, nullable=False, default=list)
    regex_patterns = Column(JSON, nullable=False, default=list)
    risk_level = Column(String(20), nullable=False, default=RiskLevel.MEDIUM.value)
    is_active = Column(Boolean, nullable=False, default=True)
    version = Column(String(20), nullable=False, default="1.0")
    effective_date = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    extra_data = Column(JSON, nullable=False, default=dict)


class ComplianceScan(Base):
    __tablename__ = "compliance_scans"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    source_content_id = Column(String(36), ForeignKey("source_content.id"), nullable=False, index=True)
    translation_id = Column(String(36), ForeignKey("content_translations.id"), nullable=True, index=True)
    language = Column(String(10), nullable=False)
    region = Column(String(10), nullable=False, index=True)
    overall_risk_level = Column(String(20), nullable=False, default=RiskLevel.LOW.value, index=True)
    scan_results = Column(JSON, nullable=False, default=list)
    flagged_items_count = Column(Integer, nullable=False, default=0)
    scan_status = Column(String(50), nullable=False, default=TaskStatus.PENDING.value, index=True)
    scanned_by = Column(String(100), nullable=True)
    scan_started_at = Column(DateTime, nullable=True)
    scan_completed_at = Column(DateTime, nullable=True)
    report_generated = Column(Boolean, nullable=False, default=False)
    report_path = Column(String(500), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    
    source_content = relationship("SourceContent", back_populates="compliance_scans")
    translation = relationship("ContentTranslation", back_populates="compliance_scans")
    review_tasks = relationship("ComplianceReview", back_populates="scan", cascade="all, delete-orphan")


class ComplianceReview(Base):
    __tablename__ = "compliance_reviews"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    scan_id = Column(String(36), ForeignKey("compliance_scans.id"), nullable=False, index=True)
    reviewer_id = Column(String(100), nullable=True, index=True)
    reviewer_comments = Column(Text, nullable=True)
    review_status = Column(String(50), nullable=False, default=TaskStatus.PENDING.value, index=True)
    risk_overridden = Column(Boolean, nullable=False, default=False)
    final_risk_level = Column(String(20), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    completed_at = Column(DateTime, nullable=True)
    
    scan = relationship("ComplianceScan", back_populates="review_tasks")


class ApprovalTask(Base):
    __tablename__ = "approval_tasks"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    source_content_id = Column(String(36), ForeignKey("source_content.id"), nullable=False, index=True)
    workflow_type = Column(String(50), nullable=False)
    region = Column(String(10), nullable=False, index=True)
    current_step = Column(Integer, nullable=False, default=0)
    total_steps = Column(Integer, nullable=False, default=1)
    approver_id = Column(String(100), nullable=False, index=True)
    approver_role = Column(String(100), nullable=True)
    status = Column(String(50), nullable=False, default=ApprovalStatus.PENDING.value, index=True)
    comments = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    completed_at = Column(DateTime, nullable=True)
    deadline_at = Column(DateTime, nullable=True)
    escalation_count = Column(Integer, nullable=False, default=0)
    
    source_content = relationship("SourceContent", back_populates="approvals")


class Complaint(Base):
    __tablename__ = "complaints"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    source_content_id = Column(String(36), ForeignKey("source_content.id"), nullable=False, index=True)
    content_version = Column(Integer, nullable=False, default=1)
    language = Column(String(10), nullable=True)
    region = Column(String(10), nullable=True, index=True)
    source = Column(String(50), nullable=False, index=True)
    complaint_type = Column(String(100), nullable=True)
    description = Column(Text, nullable=False)
    severity = Column(String(20), nullable=False, default=RiskLevel.MEDIUM.value)
    reporter_contact = Column(String(200), nullable=True)
    status = Column(String(50), nullable=False, default="open", index=True)
    resolution_notes = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    resolved_at = Column(DateTime, nullable=True)
    extra_data = Column(JSON, nullable=False, default=dict)
    
    source_content = relationship("SourceContent", back_populates="complaints")


class OperationLog(Base):
    __tablename__ = "operation_logs"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    operation_type = Column(String(100), nullable=False, index=True)
    entity_type = Column(String(50), nullable=False)
    entity_id = Column(String(36), nullable=True, index=True)
    user_id = Column(String(100), nullable=True, index=True)
    details = Column(JSON, nullable=False, default=dict)
    ip_address = Column(String(50), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    
    __table_args__ = (
        Index("idx_log_entity", "entity_type", "entity_id"),
        Index("idx_log_operation_time", "operation_type", "created_at"),
    )


class Notification(Base):
    __tablename__ = "notifications"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    notification_type = Column(String(50), nullable=False, index=True)
    recipient_id = Column(String(100), nullable=True, index=True)
    recipient_email = Column(String(200), nullable=True)
    recipient_phone = Column(String(50), nullable=True)
    subject = Column(String(500), nullable=True)
    message = Column(Text, nullable=False)
    channel = Column(String(20), nullable=False)
    status = Column(String(20), nullable=False, default="pending", index=True)
    sent_at = Column(DateTime, nullable=True)
    error_message = Column(Text, nullable=True)
    related_entity_type = Column(String(50), nullable=True)
    related_entity_id = Column(String(36), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)


class RegulationUpdate(Base):
    __tablename__ = "regulation_updates"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    region = Column(String(10), nullable=False, index=True)
    category = Column(String(100), nullable=False)
    update_title = Column(String(500), nullable=False)
    description = Column(Text, nullable=True)
    effective_date = Column(DateTime, nullable=False)
    status = Column(String(50), nullable=False, default="pending_review")
    scan_completed = Column(Boolean, nullable=False, default=False)
    affected_content_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    completed_at = Column(DateTime, nullable=True)
    extra_data = Column(JSON, nullable=False, default=dict)


class DailyMetric(Base):
    __tablename__ = "daily_metrics"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    report_date = Column(String(10), nullable=False, index=True)
    region = Column(String(10), nullable=False, index=True)
    language = Column(String(10), nullable=False, index=True)
    content_coverage = Column(Float, nullable=False, default=0.0)
    translation_timeliness_rate = Column(Float, nullable=False, default=0.0)
    compliance_pass_rate = Column(Float, nullable=False, default=0.0)
    complaint_rate = Column(Float, nullable=False, default=0.0)
    approval_efficiency = Column(Float, nullable=False, default=0.0)
    total_contents = Column(Integer, nullable=False, default=0)
    translated_contents = Column(Integer, nullable=False, default=0)
    published_contents = Column(Integer, nullable=False, default=0)
    complaint_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    
    __table_args__ = (
        Index("idx_metric_date_region_lang", "report_date", "region", "language", unique=True),
    )


class WorkItem(Base):
    __tablename__ = "work_items"
    
    id = Column(String(36), primary_key=True, default=generate_uuid)
    work_type = Column(String(50), nullable=False, index=True)
    title = Column(String(500), nullable=False)
    description = Column(Text, nullable=True)
    assigned_to = Column(String(100), nullable=True, index=True)
    priority = Column(String(20), nullable=False, default=TaskPriority.MEDIUM.value)
    status = Column(String(50), nullable=False, default=TaskStatus.PENDING.value, index=True)
    related_content_id = Column(String(36), nullable=True)
    due_date = Column(DateTime, nullable=True)
    extra_data = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    completed_at = Column(DateTime, nullable=True)
