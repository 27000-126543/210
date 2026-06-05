import asyncio
import hashlib
import random
import time
from datetime import timedelta
from typing import List, Dict, Optional, Tuple
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession
from loguru import logger

from .database import get_session
from .models import (
    ContentTranslation,
    SourceContent,
    TaskStatus,
    TaskPriority,
    ContentStatus,
    OperationLog,
    Notification,
)
from .config import get_config
from .utils import utc_now, run_concurrently, send_email, send_sms, http_post, http_get


class TranslationManager:
    def __init__(self):
        self.config = get_config()
        self.translation_config = self.config.translation
    
    async def get_pending_tasks(self, limit: int = 100) -> List[ContentTranslation]:
        async with get_session() as session:
            result = await session.execute(
                select(ContentTranslation)
                .where(ContentTranslation.status == TaskStatus.PENDING.value)
                .order_by(
                    ContentTranslation.priority.desc(),
                    ContentTranslation.created_at.asc()
                )
                .limit(limit)
            )
            return list(result.scalars().all())
    
    async def process_machine_translation(self, translation: ContentTranslation) -> bool:
        try:
            async with get_session() as session:
                result = await session.execute(
                    select(ContentTranslation).where(ContentTranslation.id == translation.id)
                )
                trans = result.scalar_one_or_none()
                
                if not trans:
                    return False
                
                trans.status = TaskStatus.IN_PROGRESS.value
                await session.commit()
            
            source_content = await self._get_source_content(translation.source_content_id)
            if not source_content:
                return False
            
            translated_text = await self._call_translation_engine(
                source_content.content,
                source_content.source_language,
                translation.target_language
            )
            
            translated_title = await self._call_translation_engine(
                source_content.title,
                source_content.source_language,
                translation.target_language
            )
            
            async with get_session() as session:
                result = await session.execute(
                    select(ContentTranslation).where(ContentTranslation.id == translation.id)
                )
                trans = result.scalar_one_or_none()
                
                if trans:
                    trans.machine_translation = translated_text
                    trans.translated_content = translated_text
                    trans.translated_title = translated_title
                    trans.translation_engine = self.translation_config.engine
                    trans.status = TaskStatus.COMPLETED.value
                    trans.completed_at = utc_now()
                    
                    await self._log_operation(
                        session,
                        "machine_translation_completed",
                        "content_translation",
                        trans.id,
                        {
                            "language": trans.target_language,
                            "engine": trans.translation_engine,
                        }
                    )
                    
                    await session.commit()
                    
                    await self._create_human_review_task(trans, source_content)
                    
                    logger.info(f"Machine translation completed for task {translation.id}")
                    return True
            
            return False
        except Exception as e:
            logger.error(f"Machine translation failed for task {translation.id}: {e}")
            await self._mark_task_failed(translation.id, str(e))
            return False
    
    async def _call_translation_engine(self, text: str, source_lang: str, target_lang: str) -> str:
        engine = self.translation_config.engine.lower()
        
        if engine == "baidu":
            return await self._call_baidu_translate(text, source_lang, target_lang)
        elif engine == "google":
            return await self._call_google_translate(text, source_lang, target_lang)
        else:
            return f"[TRANSLATED] {text} (simulated - {source_lang} -> {target_lang})"
    
    async def _call_baidu_translate(self, text: str, source_lang: str, target_lang: str) -> str:
        if not self.translation_config.app_id or not self.translation_config.secret_key:
            logger.warning("Baidu Translate app_id or secret_key not configured, using fallback")
            return f"[TRANSLATED] {text} (simulated - {source_lang} -> {target_lang})"
        
        try:
            salt = str(random.randint(32768, 65536))
            sign_str = f"{self.translation_config.app_id}{text}{salt}{self.translation_config.secret_key}"
            sign = hashlib.md5(sign_str.encode('utf-8')).hexdigest()
            
            from_lang = self._map_language_code(source_lang, "baidu")
            to_lang = self._map_language_code(target_lang, "baidu")
            
            params = {
                "q": text,
                "from": from_lang,
                "to": to_lang,
                "appid": self.translation_config.app_id,
                "salt": salt,
                "sign": sign,
            }
            
            response = await http_get(
                self.translation_config.api_endpoint,
                params=params,
                timeout=self.translation_config.timeout_seconds
            )
            
            if "trans_result" in response and response["trans_result"]:
                translated_text = "\n".join([item["dst"] for item in response["trans_result"]])
                return translated_text
            
            logger.warning(f"Baidu Translate returned unexpected format: {response}")
            return f"[TRANSLATED] {text} (simulated - {source_lang} -> {target_lang})"
        except Exception as e:
            logger.warning(f"Baidu Translate API failed, using fallback: {e}")
            return f"[TRANSLATED] {text} (simulated - {source_lang} -> {target_lang})"
    
    async def _call_google_translate(self, text: str, source_lang: str, target_lang: str) -> str:
        if not self.translation_config.api_key:
            return f"[TRANSLATED] {text} (simulated - {source_lang} -> {target_lang})"
        
        try:
            payload = {
                "q": text,
                "source": source_lang,
                "target": target_lang,
                "format": "text",
            }
            headers = {
                "Authorization": f"Bearer {self.translation_config.api_key}",
                "Content-Type": "application/json",
            }
            
            response = await http_post(
                self.translation_config.api_endpoint,
                payload,
                headers,
                timeout=self.translation_config.timeout_seconds
            )
            
            return response.get("translatedText", text)
        except Exception as e:
            logger.warning(f"Google Translate API failed, using fallback: {e}")
            return f"[TRANSLATED] {text} (simulated - {source_lang} -> {target_lang})"
    
    def _map_language_code(self, lang_code: str, engine: str) -> str:
        lang_map = {
            "baidu": {
                "zh-CN": "zh",
                "zh-TW": "cht",
                "en-US": "en",
                "en-GB": "en",
                "ja-JP": "jp",
                "ko-KR": "kor",
                "de-DE": "de",
                "fr-FR": "fra",
                "es-ES": "spa",
                "pt-BR": "pt",
                "ru-RU": "ru",
                "ar-SA": "ara",
            }
        }
        return lang_map.get(engine, {}).get(lang_code, lang_code.split("-")[0])
    
    async def _get_source_content(self, content_id: str) -> Optional[SourceContent]:
        async with get_session() as session:
            result = await session.execute(
                select(SourceContent).where(SourceContent.id == content_id)
            )
            return result.scalar_one_or_none()
    
    async def _create_human_review_task(self, translation: ContentTranslation, source_content: SourceContent) -> None:
        assigned_translator = self._assign_translator(translation.target_language)
        
        if assigned_translator:
            async with get_session() as session:
                result = await session.execute(
                    select(ContentTranslation).where(ContentTranslation.id == translation.id)
                )
                trans = result.scalar_one_or_none()
                
                if trans:
                    trans.assigned_translator_id = assigned_translator.id
                    trans.status = TaskStatus.PENDING.value
                    await session.commit()
                    
                    await self._notify_translator(assigned_translator, trans, source_content)
    
    def _assign_translator(self, target_language: str) -> Optional[object]:
        for translator in self.translation_config.translator_pool:
            if target_language in translator.languages:
                return translator
        return None
    
    async def _notify_translator(self, translator: object, translation: ContentTranslation, source_content: SourceContent) -> None:
        message = (
            f"New translation review task assigned:\n"
            f"Content: {source_content.title}\n"
            f"Language: {translation.target_language}\n"
            f"Priority: {translation.priority}\n"
            f"Task ID: {translation.id}"
        )
        
        async with get_session() as session:
            notification = Notification(
                notification_type="translation_assignment",
                recipient_id=translator.id,
                recipient_email=translator.email,
                recipient_phone=translator.phone,
                subject="New Translation Review Task",
                message=message,
                channel="email",
                related_entity_type="content_translation",
                related_entity_id=translation.id,
            )
            session.add(notification)
            await session.commit()
        
        await send_email(translator.email, "New Translation Review Task", message)
    
    async def check_overdue_tasks(self) -> List[ContentTranslation]:
        threshold = utc_now() - timedelta(hours=self.translation_config.priority_threshold_hours)
        
        async with get_session() as session:
            result = await session.execute(
                select(ContentTranslation).where(
                    and_(
                        ContentTranslation.status.in_([TaskStatus.PENDING.value, TaskStatus.IN_PROGRESS.value]),
                        ContentTranslation.created_at <= threshold,
                    )
                )
            )
            return list(result.scalars().all())
    
    async def escalate_overdue_task(self, translation: ContentTranslation) -> bool:
        try:
            async with get_session() as session:
                result = await session.execute(
                    select(ContentTranslation).where(ContentTranslation.id == translation.id)
                )
                trans = result.scalar_one_or_none()
                
                if not trans:
                    return False
                
                priority_order = [TaskPriority.LOW.value, TaskPriority.MEDIUM.value, TaskPriority.HIGH.value, TaskPriority.URGENT.value]
                current_index = priority_order.index(trans.priority) if trans.priority in priority_order else 1
                if current_index < len(priority_order) - 1:
                    trans.priority = priority_order[current_index + 1]
                
                trans.escalation_count += 1
                trans.status = TaskStatus.ESCALATED.value
                
                await self._log_operation(
                    session,
                    "translation_task_escalated",
                    "content_translation",
                    trans.id,
                    {
                        "new_priority": trans.priority,
                        "escalation_count": trans.escalation_count,
                    }
                )
                
                await session.commit()
                
                await self._notify_escalation(trans)
                
                logger.info(f"Escalated translation task {trans.id} to priority {trans.priority}")
                return True
        except Exception as e:
            logger.error(f"Failed to escalate task {translation.id}: {e}")
            return False
    
    async def _notify_escalation(self, translation: ContentTranslation) -> None:
        source_content = await self._get_source_content(translation.source_content_id)
        if not source_content:
            return
        
        for translator in self.translation_config.translator_pool:
            if translation.target_language in translator.languages:
                message = (
                    f"URGENT: Translation task escalated\n"
                    f"Content: {source_content.title}\n"
                    f"Language: {translation.target_language}\n"
                    f"Priority: {translation.priority}\n"
                    f"Escalation count: {translation.escalation_count}\n"
                    f"Please complete as soon as possible."
                )
                
                await send_email(translator.email, "URGENT: Translation Task Escalated", message)
                if translator.phone:
                    await send_sms(translator.phone, message)
    
    async def _mark_task_failed(self, task_id: str, error: str) -> None:
        async with get_session() as session:
            result = await session.execute(
                select(ContentTranslation).where(ContentTranslation.id == task_id)
            )
            trans = result.scalar_one_or_none()
            
            if trans:
                trans.status = TaskStatus.FAILED.value
                trans.comments = error
                await session.commit()
    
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
    
    async def run_translation_cycle(self) -> Dict:
        logger.info("Starting translation processing cycle")
        
        results = {
            "machine_translations_completed": 0,
            "tasks_escalated": 0,
            "errors": [],
        }
        
        pending_tasks = await self.get_pending_tasks(limit=self.config.system.max_concurrent_tasks)
        
        if pending_tasks:
            tasks = [lambda t=task: self.process_machine_translation(t) for task in pending_tasks]
            processed = await run_concurrently(tasks, max_concurrent=self.config.system.batch_size)
            results["machine_translations_completed"] = sum(1 for p in processed if p)
        
        overdue_tasks = await self.check_overdue_tasks()
        if overdue_tasks and self.translation_config.auto_escalate:
            tasks = [lambda t=task: self.escalate_overdue_task(t) for task in overdue_tasks]
            escalated = await run_concurrently(tasks, max_concurrent=20)
            results["tasks_escalated"] = sum(1 for e in escalated if e)
        
        logger.info(f"Translation cycle completed: {results}")
        return results
    
    async def update_content_status(self, content_id: str) -> None:
        async with get_session() as session:
            result = await session.execute(
                select(ContentTranslation).where(
                    ContentTranslation.source_content_id == content_id
                )
            )
            translations = list(result.scalars().all())
            
            if not translations:
                return
            
            all_completed = all(t.status == TaskStatus.COMPLETED.value for t in translations)
            
            if all_completed:
                result = await session.execute(
                    select(SourceContent).where(SourceContent.id == content_id)
                )
                content = result.scalar_one_or_none()
                
                if content and content.status == ContentStatus.TRANSLATING.value:
                    content.status = ContentStatus.TRANSLATED.value
                    await session.commit()
                    logger.info(f"Content {content_id} moved to TRANSLATED status")
