import re
from datetime import timedelta
from typing import List, Dict, Optional, Set
from sqlalchemy import select, and_, func
from sqlalchemy.ext.asyncio import AsyncSession
from loguru import logger

from .database import get_session
from .models import (
    ComplianceRule,
    SourceContent,
    ContentTranslation,
    RegulationUpdate,
    WorkItem,
    TaskPriority,
    TaskStatus,
    ContentStatus,
    OperationLog,
    RiskLevel,
)
from .config import get_config
from .utils import utc_now, run_concurrently, load_json_file


class RegulationUpdater:
    def __init__(self):
        self.config = get_config()
    
    async def register_regulation_update(
        self,
        region: str,
        category: str,
        title: str,
        description: str,
        effective_date: Optional[str] = None,
        new_rules: Optional[List[Dict]] = None,
    ) -> Optional[RegulationUpdate]:
        try:
            async with get_session() as session:
                effective_dt = None
                if effective_date:
                    effective_dt = utc_now()
                
                update = RegulationUpdate(
                    region=region,
                    category=category,
                    update_title=title,
                    description=description,
                    effective_date=effective_dt,
                    status="pending_review",
                    metadata={"new_rules_count": len(new_rules) if new_rules else 0},
                )
                session.add(update)
                await session.flush()
                
                if new_rules:
                    for rule_data in new_rules:
                        rule = ComplianceRule(
                            region=region,
                            category=rule_data.get("category", category),
                            rule_name=rule_data.get("name", ""),
                            rule_description=rule_data.get("description", ""),
                            keywords=rule_data.get("keywords", []),
                            regex_patterns=rule_data.get("regex_patterns", []),
                            risk_level=rule_data.get("risk_level", RiskLevel.MEDIUM.value),
                            version=rule_data.get("version", "1.0"),
                            effective_date=effective_dt,
                        )
                        session.add(rule)
                
                await self._log_operation(
                    session,
                    "regulation_update_registered",
                    "regulation_update",
                    update.id,
                    {"region": region, "category": category, "title": title}
                )
                
                await session.commit()
                
                logger.info(f"Registered regulation update: {update.id} - {title}")
                
                await self._trigger_rescan(update.id)
                
                return update
        except Exception as e:
            logger.error(f"Failed to register regulation update: {e}")
            return None
    
    async def _trigger_rescan(self, update_id: str) -> None:
        async with get_session() as session:
            result = await session.execute(
                select(RegulationUpdate).where(RegulationUpdate.id == update_id)
            )
            update = result.scalar_one_or_none()
            
            if not update:
                return
            
            affected_contents = await self._scan_affected_contents(update.region)
            update.affected_content_count = len(affected_contents)
            update.status = "scan_in_progress"
            await session.commit()
            
            for content_id in affected_contents:
                await self._create_update_work_item(content_id, update)
            
            update.scan_completed = True
            update.status = "scan_completed"
            update.completed_at = utc_now()
            await session.commit()
            
            logger.info(f"Rescan completed for update {update_id}: {len(affected_contents)} affected contents")
    
    async def _scan_affected_contents(self, region: str) -> List[str]:
        async with get_session() as session:
            result = await session.execute(
                select(ComplianceRule).where(
                    and_(
                        ComplianceRule.region == region,
                        ComplianceRule.is_active == True,
                    )
                )
            )
            rules = list(result.scalars().all())
            
            if not rules:
                return []
            
            result = await session.execute(
                select(SourceContent).where(
                    and_(
                        SourceContent.status == ContentStatus.PUBLISHED.value,
                        SourceContent.target_regions.op('->>')('$').like(f'%{region}%'),
                    )
                )
            )
            contents = list(result.scalars().all())
            
            affected_ids = []
            
            for content in contents:
                is_affected = await self._check_content_against_rules(content, rules)
                if is_affected:
                    affected_ids.append(content.id)
            
            return affected_ids
    
    async def _check_content_against_rules(
        self,
        content: SourceContent,
        rules: List[ComplianceRule]
    ) -> bool:
        text_to_check = f"{content.title}\n\n{content.content}"
        
        async with get_session() as session:
            result = await session.execute(
                select(ContentTranslation).where(
                    and_(
                        ContentTranslation.source_content_id == content.id,
                        ContentTranslation.status == TaskStatus.COMPLETED.value,
                    )
                )
            )
            translations = list(result.scalars().all())
            
            for translation in translations:
                if translation.translated_content:
                    text_to_check += f"\n\n{translation.translated_title}\n{translation.translated_content}"
        
        for rule in rules:
            for keyword in rule.keywords:
                if keyword.lower() in text_to_check.lower():
                    return True
            
            for pattern in rule.regex_patterns:
                try:
                    if re.search(pattern, text_to_check, re.IGNORECASE):
                        return True
                except re.error:
                    continue
        
        return False
    
    async def _create_update_work_item(self, content_id: str, update: RegulationUpdate) -> None:
        async with get_session() as session:
            result = await session.execute(
                select(SourceContent).where(SourceContent.id == content_id)
            )
            content = result.scalar_one_or_none()
            
            if not content:
                return
            
            work_item = WorkItem(
                work_type="regulation_update_review",
                title=f"Regulation Update Review: {content.title[:50]}",
                description=f"Content may be affected by regulation update: {update.update_title}. Region: {update.region}. Category: {update.category}.",
                priority=TaskPriority.HIGH.value,
                status=TaskStatus.PENDING.value,
                related_content_id=content_id,
                due_date=utc_now() + timedelta(days=7),
                metadata={
                    "update_id": update.id,
                    "region": update.region,
                    "category": update.category,
                    "update_title": update.update_title,
                },
            )
            session.add(work_item)
            
            await self._log_operation(
                session,
                "content_affected_by_regulation",
                "source_content",
                content_id,
                {
                    "update_id": update.id,
                    "update_title": update.update_title,
                    "region": update.region,
                }
            )
            
            await session.commit()
    
    async def get_active_updates(self, region: Optional[str] = None) -> List[Dict]:
        async with get_session() as session:
            query = select(RegulationUpdate)
            
            if region:
                query = query.where(RegulationUpdate.region == region)
            
            query = query.order_by(RegulationUpdate.created_at.desc())
            
            result = await session.execute(query)
            updates = list(result.scalars().all())
            
            return [{
                "id": u.id,
                "region": u.region,
                "category": u.category,
                "title": u.update_title,
                "description": u.description,
                "status": u.status,
                "affected_content_count": u.affected_content_count,
                "scan_completed": u.scan_completed,
                "created_at": u.created_at.isoformat() if u.created_at else None,
                "completed_at": u.completed_at.isoformat() if u.completed_at else None,
                "effective_date": u.effective_date.isoformat() if u.effective_date else None,
            } for u in updates]
    
    async def get_affected_contents(self, update_id: str) -> List[Dict]:
        async with get_session() as session:
            result = await session.execute(
                select(WorkItem).where(
                    and_(
                        WorkItem.work_type == "regulation_update_review",
                        WorkItem.metadata.op('->>')('$.update_id') == update_id,
                    )
                )
            )
            work_items = list(result.scalars().all())
            
            content_ids = [wi.related_content_id for wi in work_items if wi.related_content_id]
            
            if not content_ids:
                return []
            
            result = await session.execute(
                select(SourceContent).where(SourceContent.id.in_(content_ids))
            )
            contents = list(result.scalars().all())
            
            return [{
                "id": c.id,
                "title": c.title,
                "content_type": c.content_type,
                "status": c.status,
                "version": c.version,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            } for c in contents]
    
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
    
    async def run_regulation_scan_cycle(self) -> Dict:
        logger.info("Starting regulation update scan cycle")
        
        results = {
            "updates_checked": 0,
            "affected_contents_found": 0,
            "work_items_created": 0,
        }
        
        async with get_session() as session:
            result = await session.execute(
                select(RegulationUpdate).where(
                    RegulationUpdate.scan_completed == False
                )
            )
            pending_updates = list(result.scalars().all())
            
            results["updates_checked"] = len(pending_updates)
            
            for update in pending_updates:
                await self._trigger_rescan(update.id)
                
                affected = await self.get_affected_contents(update.id)
                results["affected_contents_found"] += len(affected)
                results["work_items_created"] += len(affected)
        
        logger.info(f"Regulation scan cycle completed: {results}")
        return results
