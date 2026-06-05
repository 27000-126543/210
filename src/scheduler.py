import asyncio
import signal
from datetime import datetime, timedelta
from typing import Dict, Optional, Callable
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger
from loguru import logger

from .config import get_config
from .database import create_tables, init_database
from .utils import setup_logging, utc_now
from .content_scanner import ContentScanner
from .translation_manager import TranslationManager
from .compliance_scanner import ComplianceScanner
from .approval_manager import ApprovalManager
from .monitoring import ContentMonitor
from .reporting import ReportGenerator
from .regulation_updater import RegulationUpdater


class SystemScheduler:
    def __init__(self):
        self.config = get_config()
        self.scheduler = AsyncIOScheduler(timezone=self.config.system.timezone)
        
        self.content_scanner = ContentScanner()
        self.translation_manager = TranslationManager()
        self.compliance_scanner = ComplianceScanner()
        self.approval_manager = ApprovalManager()
        self.content_monitor = ContentMonitor()
        self.report_generator = ReportGenerator()
        self.regulation_updater = RegulationUpdater()
        
        self._running = False
        self._shutdown_event = asyncio.Event()
    
    async def initialize(self) -> None:
        logger.info("Initializing Global Content Publishing & Compliance System")
        
        setup_logging()
        init_database()
        await create_tables()
        
        await self.compliance_scanner.load_rules()
        
        logger.info("System initialization completed")
    
    async def content_scan_job(self) -> None:
        try:
            logger.info("Executing content scan job")
            result = await self.content_scanner.run_scan_cycle()
            logger.info(f"Content scan job completed: {result}")
        except Exception as e:
            logger.error(f"Content scan job failed: {e}", exc_info=True)
    
    async def translation_job(self) -> None:
        try:
            logger.info("Executing translation job")
            result = await self.translation_manager.run_translation_cycle()
            logger.info(f"Translation job completed: {result}")
        except Exception as e:
            logger.error(f"Translation job failed: {e}", exc_info=True)
    
    async def compliance_job(self) -> None:
        try:
            logger.info("Executing compliance scan job")
            result = await self.compliance_scanner.run_compliance_cycle()
            logger.info(f"Compliance scan job completed: {result}")
        except Exception as e:
            logger.error(f"Compliance scan job failed: {e}", exc_info=True)
    
    async def approval_job(self) -> None:
        try:
            logger.info("Executing approval workflow job")
            result = await self.approval_manager.run_approval_cycle()
            logger.info(f"Approval workflow job completed: {result}")
        except Exception as e:
            logger.error(f"Approval workflow job failed: {e}", exc_info=True)
    
    async def monitoring_job(self) -> None:
        try:
            logger.info("Executing content monitoring job")
            result = await self.content_monitor.run_monitoring_cycle()
            logger.info(f"Content monitoring job completed: {result}")
        except Exception as e:
            logger.error(f"Content monitoring job failed: {e}", exc_info=True)
    
    async def reporting_job(self) -> None:
        try:
            logger.info("Executing daily reporting job")
            result = await self.report_generator.run_reporting_cycle()
            logger.info(f"Daily reporting job completed: {result}")
        except Exception as e:
            logger.error(f"Daily reporting job failed: {e}", exc_info=True)
    
    async def regulation_scan_job(self) -> None:
        try:
            logger.info("Executing regulation update scan job")
            result = await self.regulation_updater.run_regulation_scan_cycle()
            logger.info(f"Regulation update scan job completed: {result}")
        except Exception as e:
            logger.error(f"Regulation update scan job failed: {e}", exc_info=True)
    
    def _register_jobs(self) -> None:
        content_interval = self.config.content.scan_interval_minutes
        self.scheduler.add_job(
            self.content_scan_job,
            trigger=IntervalTrigger(minutes=content_interval),
            id="content_scan",
            name="Content Directory Scanner",
            replace_existing=True,
            max_instances=1,
        )
        
        self.scheduler.add_job(
            self.translation_job,
            trigger=IntervalTrigger(minutes=15),
            id="translation_process",
            name="Translation Processing",
            replace_existing=True,
            max_instances=1,
        )
        
        self.scheduler.add_job(
            self.compliance_job,
            trigger=IntervalTrigger(minutes=20),
            id="compliance_scan",
            name="Compliance Scanning",
            replace_existing=True,
            max_instances=1,
        )
        
        self.scheduler.add_job(
            self.approval_job,
            trigger=IntervalTrigger(minutes=30),
            id="approval_workflow",
            name="Approval Workflow Processing",
            replace_existing=True,
            max_instances=1,
        )
        
        self.scheduler.add_job(
            self.monitoring_job,
            trigger=IntervalTrigger(minutes=10),
            id="content_monitoring",
            name="Content Complaint Monitoring",
            replace_existing=True,
            max_instances=1,
        )
        
        report_time = self.config.reporting.daily_report_time
        hour, minute = map(int, report_time.split(":"))
        self.scheduler.add_job(
            self.reporting_job,
            trigger=CronTrigger(hour=hour, minute=minute),
            id="daily_report",
            name="Daily Report Generation",
            replace_existing=True,
            max_instances=1,
        )
        
        self.scheduler.add_job(
            self.regulation_scan_job,
            trigger=IntervalTrigger(hours=4),
            id="regulation_scan",
            name="Regulation Update Scanning",
            replace_existing=True,
            max_instances=1,
        )
        
        logger.info("All scheduled jobs registered")
    
    async def run_once(self) -> Dict:
        logger.info("Running all jobs once")
        
        results = {}
        
        results["content_scan"] = await self.content_scanner.run_scan_cycle()
        results["translation"] = await self.translation_manager.run_translation_cycle()
        results["compliance"] = await self.compliance_scanner.run_compliance_cycle()
        results["approval"] = await self.approval_manager.run_approval_cycle()
        results["monitoring"] = await self.content_monitor.run_monitoring_cycle()
        results["regulation_scan"] = await self.regulation_updater.run_regulation_scan_cycle()
        
        logger.info(f"One-time run completed: {results}")
        return results
    
    async def start(self) -> None:
        if self._running:
            logger.warning("Scheduler is already running")
            return
        
        await self.initialize()
        self._register_jobs()
        
        self.scheduler.start()
        self._running = True
        
        logger.info("System scheduler started successfully")
        logger.info(f"Configured jobs: {[job.id for job in self.scheduler.get_jobs()]}")
        
        await self._shutdown_event.wait()
    
    async def stop(self) -> None:
        if not self._running:
            return
        
        logger.info("Stopping system scheduler...")
        
        if self.scheduler.running:
            self.scheduler.shutdown(wait=True)
        
        self._running = False
        self._shutdown_event.set()
        
        logger.info("System scheduler stopped")
    
    def get_scheduler(self) -> AsyncIOScheduler:
        return self.scheduler


async def run_scheduler():
    scheduler = SystemScheduler()
    
    def signal_handler():
        logger.info("Received shutdown signal")
        asyncio.create_task(scheduler.stop())
    
    try:
        import signal as sig
        for sig_name in ('SIGINT', 'SIGTERM'):
            try:
                sig.signal(getattr(sig, sig_name), lambda *args: signal_handler())
            except (AttributeError, ValueError):
                pass
    except Exception:
        pass
    
    await scheduler.start()


async def run_once():
    scheduler = SystemScheduler()
    await scheduler.initialize()
    results = await scheduler.run_once()
    return results


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1 and sys.argv[1] == "once":
        asyncio.run(run_once())
    else:
        asyncio.run(run_scheduler())
