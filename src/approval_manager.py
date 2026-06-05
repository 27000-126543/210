from datetime import timedelta
from typing import List, Dict, Optional
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession
from loguru import logger

from .database import get_session
from .models import (
    ApprovalTask,
    SourceContent,
    ContentStatus,
    ApprovalStatus,
    TaskStatus,
    OperationLog,
    Notification,
)
from .config import get_config
from .utils import utc_now, run_concurrently, send_email, send_sms


class ApprovalManager:
    def __init__(self):
        self.config = get_config()
        self.approval_config = self.config.approval
    
    async def get_contents_for_approval(self) -> List[SourceContent]:
        async with get_session() as session:
            result = await session.execute(
                select(SourceContent).where(
                    SourceContent.status == ContentStatus.COMPLIANCE_CHECKED.value
                )
            )
            return list(result.scalars().all())
    
    async def create_approval_workflow(self, content: SourceContent) -> List[ApprovalTask]:
        tasks = []
        
        content_type = content.content_type
        if content_type not in self.approval_config.workflows:
            logger.warning(f"No approval workflow defined for content type: {content_type}")
            return tasks
        
        for region in content.target_regions:
            workflow = self.approval_config.workflows.get(content_type, {})
            approver_ids = workflow.get(region, [])
            
            if not approver_ids:
                continue
            
            for step_idx, approver_id in enumerate(approver_ids):
                task = await self._create_approval_task(
                    content,
                    region,
                    approver_id,
                    step_idx,
                    len(approver_ids)
                )
                if task:
                    tasks.append(task)
        
        return tasks
    
    async def _create_approval_task(
        self,
        content: SourceContent,
        region: str,
        approver_id: str,
        step: int,
        total_steps: int
    ) -> Optional[ApprovalTask]:
        try:
            async with get_session() as session:
                existing = await session.execute(
                    select(ApprovalTask).where(
                        and_(
                            ApprovalTask.source_content_id == content.id,
                            ApprovalTask.region == region,
                            ApprovalTask.approver_id == approver_id,
                            ApprovalTask.status.in_([
                                ApprovalStatus.PENDING.value,
                                ApprovalStatus.ESCALATED.value
                            ])
                        )
                    )
                )
                if existing.scalar_one_or_none():
                    return None
                
                task = ApprovalTask(
                    source_content_id=content.id,
                    workflow_type=content.content_type,
                    region=region,
                    current_step=step,
                    total_steps=total_steps,
                    approver_id=approver_id,
                    status=ApprovalStatus.PENDING.value if step == 0 else ApprovalStatus.PENDING.value,
                    deadline_at=utc_now() + timedelta(hours=self.approval_config.escalation_hours),
                )
                session.add(task)
                await session.flush()
                
                await self._log_operation(
                    session,
                    "approval_task_created",
                    "approval_task",
                    task.id,
                    {
                        "content_id": content.id,
                        "region": region,
                        "approver_id": approver_id,
                        "step": step,
                    }
                )
                
                await session.commit()
                
                await self._notify_approver(task, content)
                
                logger.info(f"Created approval task {task.id} for content {content.id}, region {region}, step {step}")
                return task
        except Exception as e:
            logger.error(f"Failed to create approval task: {e}")
            return None
    
    async def _notify_approver(self, task: ApprovalTask, content: SourceContent) -> None:
        approver = self._get_approver(task.approver_id)
        if not approver:
            return
        
        message = (
            f"New approval task assigned:\n"
            f"Content: {content.title}\n"
            f"Type: {task.workflow_type}\n"
            f"Region: {task.region}\n"
            f"Step: {task.current_step + 1}/{task.total_steps}\n"
            f"Task ID: {task.id}\n"
            f"Deadline: {task.deadline_at.strftime('%Y-%m-%d %H:%M UTC') if task.deadline_at else 'N/A'}"
        )
        
        async with get_session() as session:
            notification = Notification(
                notification_type="approval_assignment",
                recipient_id=approver.id,
                recipient_email=approver.email,
                recipient_phone=approver.phone,
                subject="New Approval Task",
                message=message,
                channel="email",
                related_entity_type="approval_task",
                related_entity_id=task.id,
            )
            session.add(notification)
            await session.commit()
        
        await send_email(approver.email, "New Approval Task", message)
    
    def _get_approver(self, approver_id: str) -> Optional[object]:
        for approver in self.approval_config.approvers:
            if approver.id == approver_id:
                return approver
        return None
    
    async def check_overdue_approvals(self) -> List[ApprovalTask]:
        threshold = utc_now() - timedelta(hours=self.approval_config.escalation_hours)
        
        async with get_session() as session:
            result = await session.execute(
                select(ApprovalTask).where(
                    and_(
                        ApprovalTask.status.in_([
                            ApprovalStatus.PENDING.value,
                        ]),
                        ApprovalTask.created_at <= threshold,
                    )
                )
            )
            return list(result.scalars().all())
    
    async def escalate_approval(self, task: ApprovalTask) -> bool:
        try:
            async with get_session() as session:
                result = await session.execute(
                    select(ApprovalTask).where(ApprovalTask.id == task.id)
                )
                task_db = result.scalar_one_or_none()
                
                if not task_db:
                    return False
                
                task_db.status = ApprovalStatus.ESCALATED.value
                task_db.escalation_count += 1
                
                await self._log_operation(
                    session,
                    "approval_escalated",
                    "approval_task",
                    task_db.id,
                    {"escalation_count": task_db.escalation_count}
                )
                
                await session.commit()
                
                await self._notify_escalation(task_db)
                
                logger.info(f"Escalated approval task {task.id}")
                return True
        except Exception as e:
            logger.error(f"Failed to escalate approval task {task.id}: {e}")
            return False
    
    async def _notify_escalation(self, task: ApprovalTask) -> None:
        approver = self._get_approver(task.approver_id)
        if not approver:
            return
        
        content = await self._get_content(task.source_content_id)
        if not content:
            return
        
        message = (
            f"URGENT: Approval task escalated!\n"
            f"Content: {content.title}\n"
            f"Region: {task.region}\n"
            f"Step: {task.current_step + 1}/{task.total_steps}\n"
            f"Escalation count: {task.escalation_count}\n"
            f"Please approve immediately."
        )
        
        await send_email(approver.email, "URGENT: Approval Task Escalated", message)
        if approver.phone:
            await send_sms(approver.phone, message)
    
    async def _get_content(self, content_id: str) -> Optional[SourceContent]:
        async with get_session() as session:
            result = await session.execute(
                select(SourceContent).where(SourceContent.id == content_id)
            )
            return result.scalar_one_or_none()
    
    async def approve_task(self, task_id: str, approver_id: str, comments: str = "") -> bool:
        try:
            async with get_session() as session:
                result = await session.execute(
                    select(ApprovalTask).where(ApprovalTask.id == task_id)
                )
                task = result.scalar_one_or_none()
                
                if not task:
                    return False
                
                task.status = ApprovalStatus.APPROVED.value
                task.comments = comments
                task.completed_at = utc_now()
                
                await self._log_operation(
                    session,
                    "approval_completed",
                    "approval_task",
                    task.id,
                    {"approver_id": approver_id, "comments": comments}
                )
                
                await session.commit()
                
                await self._check_workflow_completion(task.source_content_id, task.region)
                
                logger.info(f"Approval task {task_id} approved by {approver_id}")
                return True
        except Exception as e:
            logger.error(f"Failed to approve task {task_id}: {e}")
            return False
    
    async def reject_task(self, task_id: str, approver_id: str, reason: str) -> bool:
        try:
            async with get_session() as session:
                result = await session.execute(
                    select(ApprovalTask).where(ApprovalTask.id == task_id)
                )
                task = result.scalar_one_or_none()
                
                if not task:
                    return False
                
                task.status = ApprovalStatus.REJECTED.value
                task.comments = reason
                task.completed_at = utc_now()
                
                result = await session.execute(
                    select(SourceContent).where(SourceContent.id == task.source_content_id)
                )
                content = result.scalar_one_or_none()
                if content:
                    content.status = ContentStatus.REJECTED.value
                
                await self._log_operation(
                    session,
                    "approval_rejected",
                    "approval_task",
                    task.id,
                    {"approver_id": approver_id, "reason": reason}
                )
                
                await session.commit()
                
                logger.info(f"Approval task {task_id} rejected by {approver_id}")
                return True
        except Exception as e:
            logger.error(f"Failed to reject task {task_id}: {e}")
            return False
    
    async def _check_workflow_completion(self, content_id: str, region: str) -> None:
        async with get_session() as session:
            result = await session.execute(
                select(ApprovalTask).where(
                    and_(
                        ApprovalTask.source_content_id == content_id,
                        ApprovalTask.region == region,
                    )
                )
            )
            tasks = list(result.scalars().all())
            
            if not tasks:
                return
            
            all_approved = all(t.status == ApprovalStatus.APPROVED.value for t in tasks)
            
            if all_approved:
                all_regions_approved = await self._check_all_regions_approved(content_id)
                
                if all_regions_approved:
                    result = await session.execute(
                        select(SourceContent).where(SourceContent.id == content_id)
                    )
                    content = result.scalar_one_or_none()
                    
                    if content and content.status != ContentStatus.PUBLISHED.value:
                        content.status = ContentStatus.APPROVED.value
                        await session.commit()
                        logger.info(f"Content {content_id} fully approved, ready for publication")
    
    async def _check_all_regions_approved(self, content_id: str) -> bool:
        async with get_session() as session:
            result = await session.execute(
                select(ApprovalTask).where(
                    ApprovalTask.source_content_id == content_id
                )
            )
            all_tasks = list(result.scalars().all())
            
            if not all_tasks:
                return False
            
            return all(t.status == ApprovalStatus.APPROVED.value for t in all_tasks)
    
    async def publish_content(self, content_id: str) -> bool:
        try:
            async with get_session() as session:
                result = await session.execute(
                    select(SourceContent).where(SourceContent.id == content_id)
                )
                content = result.scalar_one_or_none()
                
                if not content or content.status != ContentStatus.APPROVED.value:
                    return False
                
                content.status = ContentStatus.PUBLISHED.value
                content.updated_at = utc_now()
                
                await self._log_operation(
                    session,
                    "content_published",
                    "source_content",
                    content.id,
                    {"title": content.title, "regions": content.target_regions}
                )
                
                await session.commit()
                
                logger.info(f"Content {content_id} published successfully")
                return True
        except Exception as e:
            logger.error(f"Failed to publish content {content_id}: {e}")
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
    
    async def run_approval_cycle(self) -> Dict:
        logger.info("Starting approval workflow cycle")
        
        results = {
            "workflows_created": 0,
            "approvals_escalated": 0,
            "contents_published": 0,
            "errors": [],
        }
        
        contents = await self.get_contents_for_approval()
        
        if contents:
            tasks = [lambda c=content: self.create_approval_workflow(c) for content in contents]
            all_workflows = await run_concurrently(tasks, max_concurrent=20)
            results["workflows_created"] = sum(len(w) for w in all_workflows)
            
            for content in contents:
                async with get_session() as session:
                    result = await session.execute(
                        select(SourceContent).where(SourceContent.id == content.id)
                    )
                    content_db = result.scalar_one_or_none()
                    if content_db and content_db.status == ContentStatus.COMPLIANCE_CHECKED.value:
                        content_db.status = ContentStatus.PENDING_APPROVAL.value
                        await session.commit()
        
        overdue_approvals = await self.check_overdue_approvals()
        if overdue_approvals:
            tasks = [lambda t=task: self.escalate_approval(t) for task in overdue_approvals]
            escalated = await run_concurrently(tasks, max_concurrent=20)
            results["approvals_escalated"] = sum(1 for e in escalated if e)
        
        async with get_session() as session:
            result = await session.execute(
                select(SourceContent).where(
                    SourceContent.status == ContentStatus.APPROVED.value
                )
            )
            ready_to_publish = list(result.scalars().all())
            
            for content in ready_to_publish:
                if await self.publish_content(content.id):
                    results["contents_published"] += 1
        
        logger.info(f"Approval cycle completed: {results}")
        return results
