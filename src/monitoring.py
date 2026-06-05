from datetime import timedelta
from typing import List, Dict, Optional, Tuple
from sqlalchemy import select, and_, func
from sqlalchemy.ext.asyncio import AsyncSession
from loguru import logger

from .database import get_session
from .models import (
    Complaint,
    SourceContent,
    ContentStatus,
    RiskLevel,
    OperationLog,
    WorkItem,
    TaskPriority,
)
from .config import get_config
from .utils import utc_now, run_concurrently, save_json_file, ensure_directory
from pathlib import Path


class ContentMonitor:
    def __init__(self):
        self.config = get_config()
        self.monitoring_config = self.config.monitoring
    
    async def ingest_complaint(self, complaint_data: Dict) -> Optional[Complaint]:
        try:
            async with get_session() as session:
                complaint = Complaint(
                    source_content_id=complaint_data["source_content_id"],
                    content_version=complaint_data.get("content_version", 1),
                    language=complaint_data.get("language"),
                    region=complaint_data.get("region"),
                    source=complaint_data.get("source", "user_feedback"),
                    complaint_type=complaint_data.get("complaint_type"),
                    description=complaint_data["description"],
                    severity=complaint_data.get("severity", RiskLevel.MEDIUM.value),
                    reporter_contact=complaint_data.get("reporter_contact"),
                    metadata=complaint_data.get("metadata", {}),
                )
                session.add(complaint)
                await session.flush()
                
                await self._log_operation(
                    session,
                    "complaint_ingested",
                    "complaint",
                    complaint.id,
                    {
                        "content_id": complaint.source_content_id,
                        "severity": complaint.severity,
                        "source": complaint.source,
                    }
                )
                
                await session.commit()
                
                logger.info(f"Complaint {complaint.id} ingested for content {complaint.source_content_id}")
                
                await self._check_complaint_threshold(complaint.source_content_id)
                
                return complaint
        except Exception as e:
            logger.error(f"Failed to ingest complaint: {e}")
            return None
    
    async def _check_complaint_threshold(self, content_id: str) -> None:
        window_start = utc_now() - timedelta(hours=self.monitoring_config.monitoring_window_hours)
        
        async with get_session() as session:
            result = await session.execute(
                select(func.count(Complaint.id)).where(
                    and_(
                        Complaint.source_content_id == content_id,
                        Complaint.created_at >= window_start,
                    )
                )
            )
            complaint_count = result.scalar_one() or 0
            
            logger.info(f"Content {content_id} has {complaint_count} complaints in the last {self.monitoring_config.monitoring_window_hours} hours")
            
            if complaint_count >= self.monitoring_config.complaint_threshold:
                if self.monitoring_config.auto_withdraw:
                    await self._withdraw_content(content_id, complaint_count)
                else:
                    await self._create_alert_work_item(content_id, complaint_count)
    
    async def _withdraw_content(self, content_id: str, complaint_count: int) -> bool:
        try:
            async with get_session() as session:
                result = await session.execute(
                    select(SourceContent).where(SourceContent.id == content_id)
                )
                content = result.scalar_one_or_none()
                
                if not content or content.status != ContentStatus.PUBLISHED.value:
                    return False
                
                content.status = ContentStatus.WITHDRAWN.value
                content.updated_at = utc_now()
                
                await self._log_operation(
                    session,
                    "content_auto_withdrawn",
                    "source_content",
                    content.id,
                    {
                        "reason": "complaint_threshold_exceeded",
                        "complaint_count": complaint_count,
                        "threshold": self.monitoring_config.complaint_threshold,
                    }
                )
                
                await session.commit()
                
                await self._generate_incident_report(content, complaint_count)
                
                logger.warning(f"Content {content_id} automatically withdrawn due to {complaint_count} complaints")
                return True
        except Exception as e:
            logger.error(f"Failed to withdraw content {content_id}: {e}")
            return False
    
    async def _create_alert_work_item(self, content_id: str, complaint_count: int) -> None:
        async with get_session() as session:
            result = await session.execute(
                select(SourceContent).where(SourceContent.id == content_id)
            )
            content = result.scalar_one_or_none()
            
            if not content:
                return
            
            work_item = WorkItem(
                work_type="complaint_alert",
                title=f"Complaint Alert: {content.title[:50]}",
                description=f"Content has received {complaint_count} complaints within {self.monitoring_config.monitoring_window_hours} hours. Threshold: {self.monitoring_config.complaint_threshold}. Review required.",
                priority=TaskPriority.URGENT.value,
                status="pending",
                related_content_id=content_id,
                due_date=utc_now() + timedelta(hours=4),
                metadata={
                    "complaint_count": complaint_count,
                    "threshold": self.monitoring_config.complaint_threshold,
                },
            )
            session.add(work_item)
            await session.commit()
            
            logger.info(f"Created complaint alert work item for content {content_id}")
    
    async def _generate_incident_report(self, content: SourceContent, complaint_count: int) -> Optional[str]:
        try:
            report_dir = Path(self.config.reporting.output_dir) / "incidents"
            ensure_directory(str(report_dir))
            
            report_data = {
                "incident_id": f"INC_{content.id}_{int(utc_now().timestamp())}",
                "generated_at": utc_now().isoformat(),
                "content_id": content.id,
                "content_title": content.title,
                "content_type": content.content_type,
                "withdrawal_reason": "complaint_threshold_exceeded",
                "complaint_count": complaint_count,
                "threshold": self.monitoring_config.complaint_threshold,
                "monitoring_window_hours": self.monitoring_config.monitoring_window_hours,
                "recommended_actions": [
                    "Review all complaints and identify root cause",
                    "Assess content for compliance issues",
                    "Revise content if needed before re-publishing",
                    "Notify stakeholders and legal team",
                ],
            }
            
            report_path = report_dir / f"incident_report_{content.id}.json"
            save_json_file(report_data, str(report_path))
            
            logger.info(f"Incident report generated: {report_path}")
            return str(report_path)
        except Exception as e:
            logger.error(f"Failed to generate incident report: {e}")
            return None
    
    async def get_complaints_for_content(
        self,
        content_id: str,
        hours: Optional[int] = None
    ) -> List[Complaint]:
        query = select(Complaint).where(Complaint.source_content_id == content_id)
        
        if hours:
            window_start = utc_now() - timedelta(hours=hours)
            query = query.where(Complaint.created_at >= window_start)
        
        query = query.order_by(Complaint.created_at.desc())
        
        async with get_session() as session:
            result = await session.execute(query)
            return list(result.scalars().all())
    
    async def get_complaint_summary(self, hours: int = 24) -> Dict:
        window_start = utc_now() - timedelta(hours=hours)
        
        async with get_session() as session:
            result = await session.execute(
                select(Complaint).where(Complaint.created_at >= window_start)
            )
            complaints = list(result.scalars().all())
            
            by_severity = {}
            by_region = {}
            by_source = {}
            content_complaint_counts = {}
            
            for c in complaints:
                by_severity[c.severity] = by_severity.get(c.severity, 0) + 1
                
                if c.region:
                    by_region[c.region] = by_region.get(c.region, 0) + 1
                
                by_source[c.source] = by_source.get(c.source, 0) + 1
                
                content_complaint_counts[c.source_content_id] = content_complaint_counts.get(c.source_content_id, 0) + 1
            
            top_contents = sorted(
                content_complaint_counts.items(),
                key=lambda x: x[1],
                reverse=True
            )[:10]
            
            return {
                "total_complaints": len(complaints),
                "time_window_hours": hours,
                "by_severity": by_severity,
                "by_region": by_region,
                "by_source": by_source,
                "top_affected_contents": top_contents,
            }
    
    async def resolve_complaint(self, complaint_id: str, resolution: str) -> bool:
        try:
            async with get_session() as session:
                result = await session.execute(
                    select(Complaint).where(Complaint.id == complaint_id)
                )
                complaint = result.scalar_one_or_none()
                
                if not complaint:
                    return False
                
                complaint.status = "resolved"
                complaint.resolution_notes = resolution
                complaint.resolved_at = utc_now()
                
                await self._log_operation(
                    session,
                    "complaint_resolved",
                    "complaint",
                    complaint.id,
                    {"resolution": resolution}
                )
                
                await session.commit()
                
                logger.info(f"Complaint {complaint_id} resolved")
                return True
        except Exception as e:
            logger.error(f"Failed to resolve complaint {complaint_id}: {e}")
            return False
    
    async def _log_operation(
        self,
        session: AsyncSession,
        operation_type: str,
        entity_type: str,
        entity_id: str,
        details: Dict
    ) -> None:
        log = OperationLog(
            operation_type=operation_type,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details,
        )
        session.add(log)
    
    async def run_monitoring_cycle(self) -> Dict:
        logger.info("Starting monitoring cycle")
        
        results = {
            "complaints_checked": 0,
            "contents_withdrawn": 0,
            "alerts_created": 0,
        }
        
        window_start = utc_now() - timedelta(hours=self.monitoring_config.monitoring_window_hours)
        
        async with get_session() as session:
            result = await session.execute(
                select(Complaint.source_content_id, func.count(Complaint.id))
                .where(Complaint.created_at >= window_start)
                .group_by(Complaint.source_content_id)
            )
            content_complaints = result.all()
            
            for content_id, count in content_complaints:
                results["complaints_checked"] += count
                if count >= self.monitoring_config.complaint_threshold:
                    result_content = await session.execute(
                        select(SourceContent).where(SourceContent.id == content_id)
                    )
                    content = result_content.scalar_one_or_none()
                    
                    if content and content.status == ContentStatus.PUBLISHED.value:
                        if self.monitoring_config.auto_withdraw:
                            if await self._withdraw_content(content_id, count):
                                results["contents_withdrawn"] += 1
                        else:
                            await self._create_alert_work_item(content_id, count)
                            results["alerts_created"] += 1
        
        logger.info(f"Monitoring cycle completed: {results}")
        return results
