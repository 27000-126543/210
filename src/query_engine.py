import csv
import json
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Any
from pathlib import Path
from sqlalchemy import select, and_, or_, func
from sqlalchemy.ext.asyncio import AsyncSession
from loguru import logger
import pandas as pd

from .database import get_session
from .models import (
    SourceContent,
    ContentTranslation,
    ComplianceScan,
    ApprovalTask,
    OperationLog,
    ContentStatus,
    TaskStatus,
)
from .config import get_config
from .utils import ensure_directory, save_json_file


class QueryEngine:
    def __init__(self):
        self.config = get_config()
    
    async def query_content(
        self,
        content_id: Optional[str] = None,
        language: Optional[str] = None,
        region: Optional[str] = None,
        status: Optional[str] = None,
        content_type: Optional[str] = None,
        published_from: Optional[datetime] = None,
        published_to: Optional[datetime] = None,
        created_from: Optional[datetime] = None,
        created_to: Optional[datetime] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Dict:
        async with get_session() as session:
            query = select(SourceContent)
            
            conditions = []
            if content_id:
                conditions.append(SourceContent.id == content_id)
            if status:
                conditions.append(SourceContent.status == status)
            if content_type:
                conditions.append(SourceContent.content_type == content_type)
            if published_from:
                conditions.append(SourceContent.updated_at >= published_from)
            if published_to:
                conditions.append(SourceContent.updated_at <= published_to)
            if created_from:
                conditions.append(SourceContent.created_at >= created_from)
            if created_to:
                conditions.append(SourceContent.created_at <= created_to)
            
            if conditions:
                query = query.where(and_(*conditions))
            
            query = query.order_by(SourceContent.created_at.desc()).limit(limit).offset(offset)
            
            result = await session.execute(query)
            contents = list(result.scalars().all())
            
            count_query = select(func.count(SourceContent.id))
            if conditions:
                count_query = count_query.where(and_(*conditions))
            count_result = await session.execute(count_query)
            total = count_result.scalar_one() or 0
            
            content_list = []
            for content in contents:
                content_data = {
                    "id": content.id,
                    "title": content.title,
                    "content_type": content.content_type,
                    "source_language": content.source_language,
                    "target_regions": content.target_regions,
                    "target_languages": content.target_languages,
                    "topic_tags": content.topic_tags,
                    "status": content.status,
                    "version": content.version,
                    "created_at": content.created_at.isoformat() if content.created_at else None,
                    "updated_at": content.updated_at.isoformat() if content.updated_at else None,
                }
                
                if language or region:
                    trans_query = select(ContentTranslation).where(
                        ContentTranslation.source_content_id == content.id
                    )
                    trans_conditions = []
                    if language:
                        trans_conditions.append(ContentTranslation.target_language == language)
                    if region:
                        trans_conditions.append(ContentTranslation.target_region == region)
                    if trans_conditions:
                        trans_query = trans_query.where(and_(*trans_conditions))
                    
                    trans_result = await session.execute(trans_query)
                    translations = list(trans_result.scalars().all())
                    
                    content_data["translations"] = [{
                        "id": t.id,
                        "language": t.target_language,
                        "region": t.target_region,
                        "status": t.status,
                        "priority": t.priority,
                        "translated_title": t.translated_title,
                        "created_at": t.created_at.isoformat() if t.created_at else None,
                        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
                    } for t in translations]
                
                content_list.append(content_data)
            
            return {
                "total": total,
                "limit": limit,
                "offset": offset,
                "results": content_list,
            }
    
    async def get_content_history(self, content_id: str) -> Dict:
        async with get_session() as session:
            result = await session.execute(
                select(SourceContent).where(SourceContent.id == content_id)
            )
            content = result.scalar_one_or_none()
            
            if not content:
                return {"error": "Content not found"}
            
            result = await session.execute(
                select(ContentTranslation).where(
                    ContentTranslation.source_content_id == content_id
                ).order_by(ContentTranslation.created_at.asc())
            )
            translations = list(result.scalars().all())
            
            result = await session.execute(
                select(ComplianceScan).where(
                    ComplianceScan.source_content_id == content_id
                ).order_by(ComplianceScan.created_at.asc())
            )
            compliance_scans = list(result.scalars().all())
            
            result = await session.execute(
                select(ApprovalTask).where(
                    ApprovalTask.source_content_id == content_id
                ).order_by(ApprovalTask.created_at.asc())
            )
            approvals = list(result.scalars().all())
            
            result = await session.execute(
                select(OperationLog).where(
                    and_(
                        OperationLog.entity_type == "source_content",
                        OperationLog.entity_id == content_id,
                    )
                ).order_by(OperationLog.created_at.asc())
            )
            logs = list(result.scalars().all())
            
            return {
                "content": {
                    "id": content.id,
                    "title": content.title,
                    "content_type": content.content_type,
                    "status": content.status,
                    "version": content.version,
                    "created_at": content.created_at.isoformat() if content.created_at else None,
                    "updated_at": content.updated_at.isoformat() if content.updated_at else None,
                },
                "translations": [{
                    "id": t.id,
                    "language": t.target_language,
                    "region": t.target_region,
                    "status": t.status,
                    "priority": t.priority,
                    "created_at": t.created_at.isoformat() if t.created_at else None,
                    "completed_at": t.completed_at.isoformat() if t.completed_at else None,
                    "escalation_count": t.escalation_count,
                } for t in translations],
                "compliance_scans": [{
                    "id": s.id,
                    "region": s.region,
                    "language": s.language,
                    "overall_risk": s.overall_risk_level,
                    "flagged_items": s.flagged_items_count,
                    "scanned_at": s.scan_completed_at.isoformat() if s.scan_completed_at else None,
                } for s in compliance_scans],
                "approvals": [{
                    "id": a.id,
                    "region": a.region,
                    "approver_id": a.approver_id,
                    "status": a.status,
                    "step": f"{a.current_step + 1}/{a.total_steps}",
                    "created_at": a.created_at.isoformat() if a.created_at else None,
                    "completed_at": a.completed_at.isoformat() if a.completed_at else None,
                    "escalation_count": a.escalation_count,
                    "comments": a.comments,
                } for a in approvals],
                "operation_logs": [{
                    "id": l.id,
                    "operation_type": l.operation_type,
                    "details": l.details,
                    "created_at": l.created_at.isoformat() if l.created_at else None,
                } for l in logs],
            }
    
    async def query_approval_records(
        self,
        content_id: Optional[str] = None,
        approver_id: Optional[str] = None,
        region: Optional[str] = None,
        status: Optional[str] = None,
        workflow_type: Optional[str] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Dict:
        async with get_session() as session:
            query = select(ApprovalTask)
            
            conditions = []
            if content_id:
                conditions.append(ApprovalTask.source_content_id == content_id)
            if approver_id:
                conditions.append(ApprovalTask.approver_id == approver_id)
            if region:
                conditions.append(ApprovalTask.region == region)
            if status:
                conditions.append(ApprovalTask.status == status)
            if workflow_type:
                conditions.append(ApprovalTask.workflow_type == workflow_type)
            if date_from:
                conditions.append(ApprovalTask.created_at >= date_from)
            if date_to:
                conditions.append(ApprovalTask.created_at <= date_to)
            
            if conditions:
                query = query.where(and_(*conditions))
            
            query = query.order_by(ApprovalTask.created_at.desc()).limit(limit).offset(offset)
            
            result = await session.execute(query)
            approvals = list(result.scalars().all())
            
            count_query = select(func.count(ApprovalTask.id))
            if conditions:
                count_query = count_query.where(and_(*conditions))
            count_result = await session.execute(count_query)
            total = count_result.scalar_one() or 0
            
            return {
                "total": total,
                "limit": limit,
                "offset": offset,
                "results": [{
                    "id": a.id,
                    "content_id": a.source_content_id,
                    "workflow_type": a.workflow_type,
                    "region": a.region,
                    "approver_id": a.approver_id,
                    "status": a.status,
                    "step": f"{a.current_step + 1}/{a.total_steps}",
                    "comments": a.comments,
                    "created_at": a.created_at.isoformat() if a.created_at else None,
                    "completed_at": a.completed_at.isoformat() if a.completed_at else None,
                    "deadline_at": a.deadline_at.isoformat() if a.deadline_at else None,
                    "escalation_count": a.escalation_count,
                } for a in approvals],
            }
    
    async def query_operation_logs(
        self,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        operation_type: Optional[str] = None,
        user_id: Optional[str] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        limit: int = 1000,
        offset: int = 0,
    ) -> Dict:
        async with get_session() as session:
            query = select(OperationLog)
            
            conditions = []
            if entity_type:
                conditions.append(OperationLog.entity_type == entity_type)
            if entity_id:
                conditions.append(OperationLog.entity_id == entity_id)
            if operation_type:
                conditions.append(OperationLog.operation_type == operation_type)
            if user_id:
                conditions.append(OperationLog.user_id == user_id)
            if date_from:
                conditions.append(OperationLog.created_at >= date_from)
            if date_to:
                conditions.append(OperationLog.created_at <= date_to)
            
            if conditions:
                query = query.where(and_(*conditions))
            
            query = query.order_by(OperationLog.created_at.desc()).limit(limit).offset(offset)
            
            result = await session.execute(query)
            logs = list(result.scalars().all())
            
            count_query = select(func.count(OperationLog.id))
            if conditions:
                count_query = count_query.where(and_(*conditions))
            count_result = await session.execute(count_query)
            total = count_result.scalar_one() or 0
            
            return {
                "total": total,
                "limit": limit,
                "offset": offset,
                "results": [{
                    "id": l.id,
                    "operation_type": l.operation_type,
                    "entity_type": l.entity_type,
                    "entity_id": l.entity_id,
                    "user_id": l.user_id,
                    "details": l.details,
                    "ip_address": l.ip_address,
                    "created_at": l.created_at.isoformat() if l.created_at else None,
                } for l in logs],
            }
    
    async def export_logs(
        self,
        output_format: str = "csv",
        output_dir: Optional[str] = None,
        **query_params
    ) -> Optional[str]:
        query_params["limit"] = 100000
        logs_data = await self.query_operation_logs(**query_params)
        
        if not logs_data["results"]:
            return None
        
        if output_dir is None:
            output_dir = Path(self.config.reporting.output_dir) / "exports"
        else:
            output_dir = Path(output_dir)
        
        ensure_directory(str(output_dir))
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"operation_logs_{timestamp}"
        
        if output_format.lower() == "csv":
            filepath = output_dir / f"{filename}.csv"
            df = pd.DataFrame(logs_data["results"])
            df.to_csv(str(filepath), index=False, encoding='utf-8-sig')
        elif output_format.lower() == "excel":
            filepath = output_dir / f"{filename}.xlsx"
            df = pd.DataFrame(logs_data["results"])
            df.to_excel(str(filepath), index=False, engine='openpyxl')
        elif output_format.lower() == "json":
            filepath = output_dir / f"{filename}.json"
            save_json_file(logs_data, str(filepath))
        else:
            raise ValueError(f"Unsupported export format: {output_format}")
        
        logger.info(f"Exported {len(logs_data['results'])} logs to {filepath}")
        return str(filepath)
    
    async def batch_export_content(
        self,
        content_ids: List[str],
        include_translations: bool = True,
        include_approvals: bool = True,
        include_compliance: bool = True,
        output_format: str = "json",
        output_dir: Optional[str] = None,
    ) -> Optional[str]:
        results = []
        
        for content_id in content_ids:
            history = await self.get_content_history(content_id)
            results.append(history)
        
        if output_dir is None:
            output_dir = Path(self.config.reporting.output_dir) / "exports"
        else:
            output_dir = Path(output_dir)
        
        ensure_directory(str(output_dir))
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"content_batch_{timestamp}"
        
        if output_format.lower() == "json":
            filepath = output_dir / f"{filename}.json"
            save_json_file({"contents": results}, str(filepath))
        elif output_format.lower() == "excel":
            filepath = output_dir / f"{filename}.xlsx"
            content_rows = []
            for item in results:
                c = item.get("content", {})
                content_rows.append({
                    "id": c.get("id"),
                    "title": c.get("title"),
                    "content_type": c.get("content_type"),
                    "status": c.get("status"),
                    "version": c.get("version"),
                    "translation_count": len(item.get("translations", [])),
                    "compliance_scan_count": len(item.get("compliance_scans", [])),
                    "approval_count": len(item.get("approvals", [])),
                })
            df = pd.DataFrame(content_rows)
            df.to_excel(str(filepath), index=False, engine='openpyxl')
        else:
            raise ValueError(f"Unsupported export format: {output_format}")
        
        logger.info(f"Exported {len(results)} content records to {filepath}")
        return str(filepath)
