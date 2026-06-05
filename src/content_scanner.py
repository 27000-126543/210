import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict, Optional, Tuple
import asyncio
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession
from loguru import logger

from .database import get_session
from .models import (
    SourceContent,
    ContentTranslation,
    ContentStatus,
    TaskStatus,
    TaskPriority,
    OperationLog,
)
from .config import get_config
from .utils import (
    calculate_hash,
    utc_now,
    determine_priority,
    match_region_to_languages,
    load_json_file,
    run_concurrently,
)


class ContentScanner:
    def __init__(self):
        self.config = get_config()
        self.source_dir = Path(self.config.content.source_dir)
        self.supported_languages = set(self.config.content.supported_languages)
    
    async def scan_source_directory(self) -> List[Dict]:
        logger.info(f"Scanning source directory: {self.source_dir}")
        
        if not self.source_dir.exists():
            self.source_dir.mkdir(parents=True, exist_ok=True)
            logger.info(f"Created source directory: {self.source_dir}")
            return []
        
        content_files = []
        for file_path in self.source_dir.rglob("*.json"):
            try:
                content_data = load_json_file(str(file_path))
                if content_data and self._validate_content(content_data):
                    content_data["_file_path"] = str(file_path)
                    content_files.append(content_data)
            except Exception as e:
                logger.error(f"Error reading file {file_path}: {e}")
        
        logger.info(f"Found {len(content_files)} valid content files")
        return content_files
    
    def _validate_content(self, content: Dict) -> bool:
        required_fields = ["title", "content", "content_type", "source_language"]
        return all(field in content for field in required_fields)
    
    async def check_for_updates(self) -> Tuple[List[Dict], List[Dict]]:
        new_contents = []
        updated_contents = []
        
        content_files = await self.scan_source_directory()
        
        async with get_session() as session:
            for content_data in content_files:
                file_path = content_data.pop("_file_path")
                content_str = json.dumps(content_data, sort_keys=True, ensure_ascii=False)
                content_hash = calculate_hash(content_str)
                
                result = await session.execute(
                    select(SourceContent).where(
                        SourceContent.source_file_path == file_path
                    )
                )
                existing = result.scalar_one_or_none()
                
                if existing is None:
                    content_data["source_file_path"] = file_path
                    content_data["source_hash"] = content_hash
                    new_contents.append(content_data)
                elif existing.source_hash != content_hash:
                    content_data["source_file_path"] = file_path
                    content_data["source_hash"] = content_hash
                    content_data["_existing_id"] = existing.id
                    updated_contents.append(content_data)
        
        logger.info(f"Found {len(new_contents)} new and {len(updated_contents)} updated contents")
        return new_contents, updated_contents
    
    async def process_new_content(self, content_data: Dict) -> Optional[SourceContent]:
        try:
            async with get_session() as session:
                content = SourceContent(
                    title=content_data["title"],
                    content=content_data["content"],
                    content_type=content_data["content_type"],
                    source_language=content_data["source_language"],
                    target_regions=content_data.get("target_regions", self.config.content.regions),
                    target_languages=content_data.get("target_languages", []),
                    topic_tags=content_data.get("topic_tags", []),
                    metadata=content_data.get("metadata", {}),
                    status=ContentStatus.PENDING_TRANSLATION.value,
                    source_file_path=content_data.get("source_file_path"),
                    source_hash=content_data.get("source_hash"),
                    created_by=content_data.get("created_by", "system"),
                )
                session.add(content)
                await session.flush()
                
                await self._log_operation(
                    session,
                    "content_created",
                    "source_content",
                    content.id,
                    {"title": content.title, "content_type": content.content_type}
                )
                
                await self._create_translation_tasks(session, content)
                
                content.status = ContentStatus.TRANSLATING.value
                await session.commit()
                
                logger.info(f"Created content {content.id}: {content.title}")
                return content
        except Exception as e:
            logger.error(f"Failed to process new content: {e}")
            return None
    
    async def process_updated_content(self, content_data: Dict) -> Optional[SourceContent]:
        try:
            existing_id = content_data.pop("_existing_id")
            
            async with get_session() as session:
                result = await session.execute(
                    select(SourceContent).where(SourceContent.id == existing_id)
                )
                content = result.scalar_one_or_none()
                
                if content is None:
                    return None
                
                content.title = content_data["title"]
                content.content = content_data["content"]
                content.content_type = content_data["content_type"]
                content.source_language = content_data["source_language"]
                content.target_regions = content_data.get("target_regions", content.target_regions)
                content.target_languages = content_data.get("target_languages", content.target_languages)
                content.topic_tags = content_data.get("topic_tags", content.topic_tags)
                content.metadata = {**content.metadata, **content_data.get("metadata", {})}
                content.source_hash = content_data.get("source_hash")
                content.version += 1
                content.status = ContentStatus.PENDING_TRANSLATION.value
                
                await self._log_operation(
                    session,
                    "content_updated",
                    "source_content",
                    content.id,
                    {"version": content.version, "title": content.title}
                )
                
                await self._create_translation_tasks(session, content, is_update=True)
                
                content.status = ContentStatus.TRANSLATING.value
                await session.commit()
                
                logger.info(f"Updated content {content.id} to version {content.version}")
                return content
        except Exception as e:
            logger.error(f"Failed to process updated content: {e}")
            return None
    
    async def _create_translation_tasks(
        self,
        session: AsyncSession,
        content: SourceContent,
        is_update: bool = False
    ) -> List[ContentTranslation]:
        tasks = []
        
        target_languages = set(content.target_languages)
        for region in content.target_regions:
            region_languages = match_region_to_languages(region)
            target_languages.update(region_languages)
        
        target_languages = target_languages & self.supported_languages
        target_languages.discard(content.source_language)
        
        priority = determine_priority(
            content.content_type,
            content.topic_tags,
            content.target_regions
        )
        
        for lang in target_languages:
            if is_update:
                result = await session.execute(
                    select(ContentTranslation).where(
                        and_(
                            ContentTranslation.source_content_id == content.id,
                            ContentTranslation.target_language == lang,
                        )
                    )
                )
                existing = result.scalar_one_or_none()
                
                if existing:
                    existing.status = TaskStatus.PENDING.value
                    existing.priority = priority
                    existing.completed_at = None
                    existing.escalation_count = 0
                    existing.updated_at = utc_now()
                    tasks.append(existing)
                    continue
            
            translation = ContentTranslation(
                source_content_id=content.id,
                target_language=lang,
                priority=priority,
                status=TaskStatus.PENDING.value,
                deadline_at=utc_now() + timedelta(hours=self.config.translation.priority_threshold_hours),
            )
            session.add(translation)
            tasks.append(translation)
        
        await session.flush()
        
        for task in tasks:
            await self._log_operation(
                session,
                "translation_task_created",
                "content_translation",
                task.id,
                {
                    "content_id": content.id,
                    "language": task.target_language,
                    "priority": task.priority,
                }
            )
        
        logger.info(f"Created {len(tasks)} translation tasks for content {content.id}")
        return tasks
    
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
    
    async def run_scan_cycle(self) -> Dict:
        logger.info("Starting content scan cycle")
        
        new_contents, updated_contents = await self.check_for_updates()
        
        results = {
            "new_contents_processed": 0,
            "updated_contents_processed": 0,
            "translation_tasks_created": 0,
            "errors": [],
        }
        
        if new_contents:
            tasks = [lambda c=content: self.process_new_content(c) for content in new_contents]
            processed = await run_concurrently(tasks, max_concurrent=self.config.system.batch_size)
            results["new_contents_processed"] = sum(1 for p in processed if p is not None)
            results["errors"].extend([f"Failed to process: {c.get('title', 'unknown')}" for c, p in zip(new_contents, processed) if p is None])
        
        if updated_contents:
            tasks = [lambda c=content: self.process_updated_content(c) for content in updated_contents]
            processed = await run_concurrently(tasks, max_concurrent=self.config.system.batch_size)
            results["updated_contents_processed"] = sum(1 for p in processed if p is not None)
        
        async with get_session() as session:
            result = await session.execute(
                select(ContentTranslation).where(
                    ContentTranslation.status == TaskStatus.PENDING.value
                )
            )
            results["translation_tasks_created"] = len(result.scalars().all())
        
        logger.info(f"Scan cycle completed: {results}")
        return results
