import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional, Dict, Any
from fastapi import FastAPI, HTTPException, Query, Depends, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, func, and_
from pydantic import BaseModel, Field
from loguru import logger

from ..config import get_config
from ..database import get_session
from ..models import (
    SourceContent,
    ContentTranslation,
    ComplianceScan,
    ApprovalTask,
    Complaint,
    DailyMetric,
    ContentStatus,
    TaskStatus,
    ApprovalStatus,
    ContentType,
)
from ..content_scanner import ContentScanner
from ..translation_manager import TranslationManager
from ..compliance_scanner import ComplianceScanner
from ..task_queue import get_task_queue

config = get_config()

app = FastAPI(
    title="Global Content Publishing & Compliance System API",
    description="API for managing multi-language content publishing and compliance",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

web_dir = Path(__file__).parent.parent.parent / "web"
if web_dir.exists():
    app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")


class ContentCreateRequest(BaseModel):
    title: str = Field(..., description="Content title")
    content: str = Field(..., description="Content body text")
    source_language: str = Field(default="zh-CN", description="Source language code")
    content_type: str = Field(default="news", description="Content type")
    topic_tags: List[str] = Field(default_factory=list, description="Topic tags")
    target_regions: List[str] = Field(default_factory=list, description="Target regions")
    priority: Optional[str] = Field(default=None, description="Priority override")


class ContentResponse(BaseModel):
    id: str
    title: str
    content_type: str
    source_language: str
    status: str
    topic_tags: List[str]
    target_regions: List[str]
    created_at: datetime
    updated_at: Optional[datetime]
    published_at: Optional[datetime]
    version: int


class TranslationResponse(BaseModel):
    id: str
    source_content_id: str
    target_language: str
    status: str
    priority: str
    translated_title: Optional[str]
    translated_content: Optional[str]
    machine_translation: Optional[str]
    assigned_translator_id: Optional[str]
    created_at: datetime
    completed_at: Optional[datetime]


class ComplianceResponse(BaseModel):
    id: str
    source_content_id: str
    language: str
    region: str
    overall_risk_level: str
    violation_count: int
    scan_time: datetime
    violations: List[Dict[str, Any]] = Field(default_factory=list)


class StatsResponse(BaseModel):
    total_contents: int
    contents_by_status: Dict[str, int]
    total_translations: int
    translations_by_status: Dict[str, int]
    compliance_pass_rate: float
    average_complaints_per_content: float


@app.get("/api/health")
async def health_check():
    return {"status": "ok", "timestamp": datetime.now().isoformat()}


@app.get("/api/stats", response_model=StatsResponse)
async def get_statistics():
    async with get_session() as session:
        contents_result = await session.execute(
            select(SourceContent.status, func.count(SourceContent.id))
            .group_by(SourceContent.status)
        )
        contents_by_status = {row[0]: row[1] for row in contents_result.all()}
        total_contents = sum(contents_by_status.values())
        
        translations_result = await session.execute(
            select(ContentTranslation.status, func.count(ContentTranslation.id))
            .group_by(ContentTranslation.status)
        )
        translations_by_status = {row[0]: row[1] for row in translations_result.all()}
        total_translations = sum(translations_by_status.values())
        
        compliance_result = await session.execute(
            select(
                func.count(ComplianceScan.id),
                func.sum(ComplianceScan.violation_count == 0)
            )
        )
        total_scans, passed_scans = compliance_result.one()
        compliance_pass_rate = (passed_scans / total_scans * 100) if total_scans > 0 else 100.0
        
        complaints_result = await session.execute(
            select(func.count(Complaint.id))
        )
        total_complaints = complaints_result.scalar() or 0
        avg_complaints = (total_complaints / total_contents) if total_contents > 0 else 0
        
        return StatsResponse(
            total_contents=total_contents,
            contents_by_status=contents_by_status,
            total_translations=total_translations,
            translations_by_status=translations_by_status,
            compliance_pass_rate=round(compliance_pass_rate, 2),
            average_complaints_per_content=round(avg_complaints, 4),
        )


@app.get("/api/contents", response_model=List[ContentResponse])
async def list_contents(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    status: Optional[str] = None,
    content_type: Optional[str] = None,
    source_language: Optional[str] = None,
    region: Optional[str] = None,
):
    async with get_session() as session:
        query = select(SourceContent)
        
        if status:
            query = query.where(SourceContent.status == status)
        if content_type:
            query = query.where(SourceContent.content_type == content_type)
        if source_language:
            query = query.where(SourceContent.source_language == source_language)
        
        query = query.order_by(SourceContent.created_at.desc()).offset(skip).limit(limit)
        result = await session.execute(query)
        contents = list(result.scalars().all())
        
        return [
            ContentResponse(
                id=c.id,
                title=c.title,
                content_type=c.content_type,
                source_language=c.source_language,
                status=c.status,
                topic_tags=c.topic_tags or [],
                target_regions=c.target_regions or [],
                created_at=c.created_at,
                updated_at=c.updated_at,
                published_at=c.published_at,
                version=c.version,
            )
            for c in contents
        ]


@app.get("/api/contents/{content_id}", response_model=ContentResponse)
async def get_content(content_id: str):
    async with get_session() as session:
        result = await session.execute(
            select(SourceContent).where(SourceContent.id == content_id)
        )
        content = result.scalar_one_or_none()
        
        if not content:
            raise HTTPException(status_code=404, detail="Content not found")
        
        return ContentResponse(
            id=content.id,
            title=content.title,
            content_type=content.content_type,
            source_language=content.source_language,
            status=content.status,
            topic_tags=content.topic_tags or [],
            target_regions=content.target_regions or [],
            created_at=content.created_at,
            updated_at=content.updated_at,
            published_at=content.published_at,
            version=content.version,
        )


@app.post("/api/contents", response_model=ContentResponse)
async def create_content(request: ContentCreateRequest):
    try:
        content_id = f"cnt_{int(datetime.now().timestamp())}_{abs(hash(request.title)) % 10000}"
        
        async with get_session() as session:
            content = SourceContent(
                id=content_id,
                title=request.title,
                content=request.content,
                source_language=request.source_language,
                content_type=request.content_type,
                topic_tags=request.topic_tags,
                target_regions=request.target_regions or ["EU", "NA", "APAC"],
                status=ContentStatus.DRAFT.value,
                version=1,
            )
            session.add(content)
            await session.commit()
            await session.refresh(content)
            
            scanner = ContentScanner()
            await scanner.process_new_content(content)
            
            return ContentResponse(
                id=content.id,
                title=content.title,
                content_type=content.content_type,
                source_language=content.source_language,
                status=content.status,
                topic_tags=content.topic_tags or [],
                target_regions=content.target_regions or [],
                created_at=content.created_at,
                updated_at=content.updated_at,
                published_at=content.published_at,
                version=content.version,
            )
    except Exception as e:
        logger.error(f"Failed to create content: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/contents/{content_id}/translations", response_model=List[TranslationResponse])
async def get_content_translations(content_id: str):
    async with get_session() as session:
        result = await session.execute(
            select(ContentTranslation)
            .where(ContentTranslation.source_content_id == content_id)
            .order_by(ContentTranslation.target_language)
        )
        translations = list(result.scalars().all())
        
        return [
            TranslationResponse(
                id=t.id,
                source_content_id=t.source_content_id,
                target_language=t.target_language,
                status=t.status,
                priority=t.priority,
                translated_title=t.translated_title,
                translated_content=t.translated_content,
                machine_translation=t.machine_translation,
                assigned_translator_id=t.assigned_translator_id,
                created_at=t.created_at,
                completed_at=t.completed_at,
            )
            for t in translations
        ]


@app.get("/api/contents/{content_id}/compliance", response_model=List[ComplianceResponse])
async def get_content_compliance(content_id: str):
    async with get_session() as session:
        result = await session.execute(
            select(ComplianceScan)
            .where(ComplianceScan.source_content_id == content_id)
            .order_by(ComplianceScan.scan_time.desc())
        )
        scans = list(result.scalars().all())
        
        return [
            ComplianceResponse(
                id=s.id,
                source_content_id=s.source_content_id,
                language=s.language,
                region=s.region,
                overall_risk_level=s.overall_risk_level,
                violation_count=s.violation_count,
                scan_time=s.scan_time,
                violations=s.violations or [],
            )
            for s in scans
        ]


@app.get("/api/translations", response_model=List[TranslationResponse])
async def list_translations(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    status: Optional[str] = None,
    target_language: Optional[str] = None,
    priority: Optional[str] = None,
):
    async with get_session() as session:
        query = select(ContentTranslation)
        
        if status:
            query = query.where(ContentTranslation.status == status)
        if target_language:
            query = query.where(ContentTranslation.target_language == target_language)
        if priority:
            query = query.where(ContentTranslation.priority == priority)
        
        query = query.order_by(
            ContentTranslation.priority.desc(),
            ContentTranslation.created_at.desc()
        ).offset(skip).limit(limit)
        
        result = await session.execute(query)
        translations = list(result.scalars().all())
        
        return [
            TranslationResponse(
                id=t.id,
                source_content_id=t.source_content_id,
                target_language=t.target_language,
                status=t.status,
                priority=t.priority,
                translated_title=t.translated_title,
                translated_content=t.translated_content,
                machine_translation=t.machine_translation,
                assigned_translator_id=t.assigned_translator_id,
                created_at=t.created_at,
                completed_at=t.completed_at,
            )
            for t in translations
        ]


@app.post("/api/scan/trigger")
async def trigger_scan():
    try:
        scanner = ContentScanner()
        result = await scanner.run_scan_cycle()
        return {"status": "success", "result": result}
    except Exception as e:
        logger.error(f"Failed to trigger scan: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/translation/process")
async def process_translations():
    try:
        manager = TranslationManager()
        result = await manager.run_translation_cycle()
        return {"status": "success", "result": result}
    except Exception as e:
        logger.error(f"Failed to process translations: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/compliance/scan")
async def run_compliance_scan():
    try:
        scanner = ComplianceScanner()
        result = await scanner.run_compliance_cycle()
        return {"status": "success", "result": result}
    except Exception as e:
        logger.error(f"Failed to run compliance scan: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/queue/stats")
async def get_queue_stats():
    queue = get_task_queue()
    return queue.get_queue_stats()


@app.get("/api/metrics/daily")
async def get_daily_metrics(
    days: int = Query(7, ge=1, le=90),
):
    since = datetime.now() - timedelta(days=days)
    async with get_session() as session:
        result = await session.execute(
            select(DailyMetric)
            .where(DailyMetric.date >= since.date())
            .order_by(DailyMetric.date.desc())
        )
        metrics = list(result.scalars().all())
        
        return [
            {
                "date": m.date.isoformat() if hasattr(m.date, 'isoformat') else str(m.date),
                "region": m.region,
                "language": m.language,
                "total_contents": m.total_contents,
                "translated_contents": m.translated_contents,
                "translation_timeliness_rate": m.translation_timeliness_rate,
                "compliance_pass_rate": m.compliance_pass_rate,
                "complaint_count": m.complaint_count,
                "content_coverage": m.content_coverage,
            }
            for m in metrics
        ]


@app.get("/api/config")
async def get_config_info():
    return {
        "supported_languages": config.content.supported_languages,
        "regions": config.content.regions,
        "content_types": config.content.content_types,
        "translation_engine": config.translation.engine,
        "max_concurrent_tasks": config.system.max_concurrent_tasks,
    }


def run_api_server():
    import uvicorn
    uvicorn.run(
        app,
        host=config.system.api_host,
        port=config.system.api_port,
        log_level="info",
    )
