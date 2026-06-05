import re
import json
from datetime import timedelta
from typing import List, Dict, Optional, Tuple
from pathlib import Path
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession
from loguru import logger

from .database import get_session
from .models import (
    ComplianceRule,
    ComplianceScan,
    ComplianceReview,
    ContentTranslation,
    SourceContent,
    RiskLevel,
    TaskStatus,
    ContentStatus,
    OperationLog,
    WorkItem,
    TaskPriority,
)
from .config import get_config
from .utils import utc_now, run_concurrently, load_json_file, save_json_file, ensure_directory


class ComplianceScanner:
    def __init__(self):
        self.config = get_config()
        self.compliance_config = self.config.compliance
        self._rules_cache: Dict[str, List[ComplianceRule]] = {}
    
    async def load_rules(self) -> Dict[str, List[ComplianceRule]]:
        if self._rules_cache:
            return self._rules_cache
        
        async with get_session() as session:
            result = await session.execute(
                select(ComplianceRule).where(ComplianceRule.is_active == True)
            )
            rules = list(result.scalars().all())
            
            for rule in rules:
                region = rule.region
                if region not in self._rules_cache:
                    self._rules_cache[region] = []
                self._rules_cache[region].append(rule)
        
        for region, file_path in self.compliance_config.rule_files.items():
            file_rules = self._load_rules_from_file(file_path)
            if file_rules:
                if region not in self._rules_cache:
                    self._rules_cache[region] = []
                self._rules_cache[region].extend(file_rules)
        
        logger.info(f"Loaded compliance rules for regions: {list(self._rules_cache.keys())}")
        return self._rules_cache
    
    def _load_rules_from_file(self, file_path: str) -> List[ComplianceRule]:
        data = load_json_file(file_path)
        if not data or "rules" not in data:
            return []
        
        rules = []
        for rule_data in data["rules"]:
            rule = ComplianceRule(
                region=rule_data.get("region", "GLOBAL"),
                category=rule_data.get("category", "general"),
                rule_name=rule_data.get("name", ""),
                rule_description=rule_data.get("description", ""),
                keywords=rule_data.get("keywords", []),
                regex_patterns=rule_data.get("regex_patterns", []),
                risk_level=rule_data.get("risk_level", RiskLevel.MEDIUM.value),
                version=rule_data.get("version", "1.0"),
            )
            rules.append(rule)
        
        return rules
    
    async def get_contents_for_scan(self) -> List[SourceContent]:
        async with get_session() as session:
            result = await session.execute(
                select(SourceContent).where(
                    SourceContent.status == ContentStatus.TRANSLATED.value
                )
            )
            return list(result.scalars().all())
    
    async def scan_content(self, content: SourceContent) -> List[ComplianceScan]:
        scans = []
        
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
        
        rules_by_region = await self.load_rules()
        
        for region in content.target_regions:
            region_rules = rules_by_region.get(region, [])
            if not region_rules:
                continue
            
            for translation in translations:
                if translation.target_language and translation.translated_content:
                    scan = await self._perform_scan(
                        content,
                        translation,
                        region,
                        region_rules
                    )
                    if scan:
                        scans.append(scan)
            
            source_scan = await self._perform_scan(
                content,
                None,
                region,
                region_rules
            )
            if source_scan:
                scans.append(source_scan)
        
        return scans
    
    async def _perform_scan(
        self,
        content: SourceContent,
        translation: Optional[ContentTranslation],
        region: str,
        rules: List[ComplianceRule]
    ) -> Optional[ComplianceScan]:
        try:
            text_to_scan = translation.translated_content if translation else content.content
            title_to_scan = translation.translated_title if translation else content.title
            language = translation.target_language if translation else content.source_language
            
            full_text = f"{title_to_scan}\n\n{text_to_scan}"
            
            scan_results = []
            flagged_count = 0
            highest_risk = RiskLevel.LOW.value
            
            for rule in rules:
                rule_matches = self._check_rule(full_text, rule)
                if rule_matches:
                    scan_results.append({
                        "rule_id": rule.id,
                        "rule_name": rule.rule_name,
                        "category": rule.category,
                        "risk_level": rule.risk_level,
                        "matches": rule_matches,
                        "description": rule.rule_description,
                    })
                    flagged_count += len(rule_matches)
                    
                    if self._is_higher_risk(rule.risk_level, highest_risk):
                        highest_risk = rule.risk_level
            
            async with get_session() as session:
                scan = ComplianceScan(
                    source_content_id=content.id,
                    translation_id=translation.id if translation else None,
                    language=language,
                    region=region,
                    overall_risk_level=highest_risk,
                    scan_results=scan_results,
                    flagged_items_count=flagged_count,
                    scan_status=TaskStatus.COMPLETED.value,
                    scan_started_at=utc_now(),
                    scan_completed_at=utc_now(),
                )
                session.add(scan)
                await session.flush()
                
                await self._log_operation(
                    session,
                    "compliance_scan_completed",
                    "compliance_scan",
                    scan.id,
                    {
                        "content_id": content.id,
                        "region": region,
                        "language": language,
                        "risk_level": highest_risk,
                        "flagged_count": flagged_count,
                    }
                )
                
                if flagged_count > 0:
                    await self._create_review_task(session, scan, content)
                
                await session.commit()
                
                logger.info(f"Compliance scan completed for content {content.id} in {region}: {highest_risk}, {flagged_count} flags")
                return scan
        except Exception as e:
            logger.error(f"Compliance scan failed for content {content.id}: {e}")
            return None
    
    def _check_rule(self, text: str, rule: ComplianceRule) -> List[Dict]:
        matches = []
        
        for keyword in rule.keywords:
            if keyword.lower() in text.lower():
                matches.append({
                    "type": "keyword",
                    "value": keyword,
                    "position": text.lower().find(keyword.lower()),
                })
        
        for pattern in rule.regex_patterns:
            try:
                regex = re.compile(pattern, re.IGNORECASE)
                for match in regex.finditer(text):
                    matches.append({
                        "type": "regex",
                        "value": match.group(),
                        "position": match.start(),
                        "pattern": pattern,
                    })
            except re.error:
                continue
        
        return matches
    
    def _is_higher_risk(self, risk1: str, risk2: str) -> bool:
        risk_order = {
            RiskLevel.LOW.value: 1,
            RiskLevel.MEDIUM.value: 2,
            RiskLevel.HIGH.value: 3,
            RiskLevel.CRITICAL.value: 4,
        }
        return risk_order.get(risk1, 0) > risk_order.get(risk2, 0)
    
    async def _create_review_task(self, session: AsyncSession, scan: ComplianceScan, content: SourceContent) -> None:
        review = ComplianceReview(
            scan_id=scan.id,
            review_status=TaskStatus.PENDING.value,
        )
        session.add(review)
        
        work_item = WorkItem(
            work_type="compliance_review",
            title=f"Compliance Review: {content.title[:50]}",
            description=f"Review compliance issues for content in {scan.region}. Risk level: {scan.overall_risk_level}. Flagged items: {scan.flagged_items_count}",
            priority=scan.overall_risk_level if scan.overall_risk_level in [p.value for p in TaskPriority] else TaskPriority.MEDIUM.value,
            status=TaskStatus.PENDING.value,
            related_content_id=content.id,
            due_date=utc_now() + timedelta(days=3),
            metadata={"scan_id": scan.id, "region": scan.region},
        )
        session.add(work_item)
    
    async def generate_compliance_report(self, scan: ComplianceScan) -> Optional[str]:
        try:
            report_dir = Path(self.config.reporting.output_dir) / "compliance"
            ensure_directory(str(report_dir))
            
            report_data = {
                "report_id": scan.id,
                "generated_at": utc_now().isoformat(),
                "content_id": scan.source_content_id,
                "region": scan.region,
                "language": scan.language,
                "overall_risk": scan.overall_risk_level,
                "flagged_items_count": scan.flagged_items_count,
                "scan_results": scan.scan_results,
                "recommendations": self._generate_recommendations(scan),
            }
            
            report_path = report_dir / f"compliance_report_{scan.id}.json"
            save_json_file(report_data, str(report_path))
            
            async with get_session() as session:
                result = await session.execute(
                    select(ComplianceScan).where(ComplianceScan.id == scan.id)
                )
                scan_db = result.scalar_one_or_none()
                if scan_db:
                    scan_db.report_generated = True
                    scan_db.report_path = str(report_path)
                    await session.commit()
            
            logger.info(f"Compliance report generated: {report_path}")
            return str(report_path)
        except Exception as e:
            logger.error(f"Failed to generate compliance report: {e}")
            return None
    
    def _generate_recommendations(self, scan: ComplianceScan) -> List[str]:
        recommendations = []
        
        if scan.overall_risk_level == RiskLevel.CRITICAL.value:
            recommendations.append("IMMEDIATE ACTION REQUIRED: Do not publish content until critical issues are resolved.")
        
        if scan.overall_risk_level in [RiskLevel.HIGH.value, RiskLevel.CRITICAL.value]:
            recommendations.append("Content requires legal review before publication.")
        
        for result in scan.scan_results:
            if result["risk_level"] in [RiskLevel.HIGH.value, RiskLevel.CRITICAL.value]:
                recommendations.append(f"Review rule '{result['rule_name']}' - {result['description']}")
        
        if not recommendations:
            recommendations.append("No critical issues found. Content may proceed to approval.")
        
        return recommendations
    
    async def update_content_status(self, content_id: str) -> None:
        async with get_session() as session:
            result = await session.execute(
                select(ComplianceScan).where(
                    ComplianceScan.source_content_id == content_id
                )
            )
            scans = list(result.scalars().all())
            
            if not scans:
                return
            
            all_completed = all(s.scan_status == TaskStatus.COMPLETED.value for s in scans)
            
            if all_completed:
                result = await session.execute(
                    select(SourceContent).where(SourceContent.id == content_id)
                )
                content = result.scalar_one_or_none()
                
                if content and content.status == ContentStatus.TRANSLATED.value:
                    content.status = ContentStatus.COMPLIANCE_CHECKED.value
                    await session.commit()
                    logger.info(f"Content {content_id} moved to COMPLIANCE_CHECKED status")
    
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
    
    async def run_compliance_cycle(self) -> Dict:
        logger.info("Starting compliance scan cycle")
        
        results = {
            "contents_scanned": 0,
            "scans_created": 0,
            "reports_generated": 0,
            "high_risk_found": 0,
            "errors": [],
        }
        
        contents = await self.get_contents_for_scan()
        
        if contents:
            tasks = [lambda c=content: self.scan_content(c) for content in contents]
            all_scans = await run_concurrently(tasks, max_concurrent=self.config.system.batch_size)
            
            flat_scans = [s for sublist in all_scans for s in sublist if s]
            results["scans_created"] = len(flat_scans)
            results["contents_scanned"] = len(contents)
            
            for scan in flat_scans:
                if scan.overall_risk_level in [RiskLevel.HIGH.value, RiskLevel.CRITICAL.value]:
                    results["high_risk_found"] += 1
                
                if scan.flagged_items_count > 0:
                    report_path = await self.generate_compliance_report(scan)
                    if report_path:
                        results["reports_generated"] += 1
            
            for content in contents:
                await self.update_content_status(content.id)
        
        logger.info(f"Compliance cycle completed: {results}")
        return results
