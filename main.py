#!/usr/bin/env python3
import asyncio
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from src.utils import setup_logging
from src.scheduler import SystemScheduler, run_once
from src.query_engine import QueryEngine
from src.regulation_updater import RegulationUpdater
from src.monitoring import ContentMonitor


async def run_scheduler_mode():
    from src.scheduler import run_scheduler
    await run_scheduler()


async def run_once_mode():
    results = await run_once()
    print("\n" + "=" * 60)
    print("EXECUTION RESULTS")
    print("=" * 60)
    for module, result in results.items():
        print(f"\n{module.upper()}:")
        if isinstance(result, dict):
            for key, value in result.items():
                print(f"  {key}: {value}")
    print("\n" + "=" * 60)


async def demo_query():
    print("\n" + "=" * 60)
    print("QUERY ENGINE DEMO")
    print("=" * 60)
    
    engine = QueryEngine()
    
    print("\n1. Querying all content...")
    content_result = await engine.query_content(limit=10)
    print(f"   Total content found: {content_result['total']}")
    for item in content_result['results'][:3]:
        print(f"   - {item['title']} ({item['status']})")
    
    print("\n2. Querying approval records...")
    approval_result = await engine.query_approval_records(limit=10)
    print(f"   Total approval records: {approval_result['total']}")
    
    print("\n3. Querying operation logs...")
    logs_result = await engine.query_operation_logs(limit=10)
    print(f"   Total log entries: {logs_result['total']}")
    
    if logs_result['results']:
        print("\n4. Exporting logs to CSV...")
        export_path = await engine.export_logs(output_format="csv")
        if export_path:
            print(f"   Logs exported to: {export_path}")


async def demo_regulation_update():
    print("\n" + "=" * 60)
    print("REGULATION UPDATE DEMO")
    print("=" * 60)
    
    updater = RegulationUpdater()
    
    print("\n1. Registering a new regulation update...")
    update = await updater.register_regulation_update(
        region="EU",
        category="privacy",
        title="GDPR Update 2024 - Enhanced Data Protection",
        description="New GDPR requirements for data processing and consent management. All existing content must be reviewed for compliance.",
        new_rules=[
            {
                "name": "Enhanced Consent Requirement",
                "category": "privacy",
                "description": "Explicit opt-in required for all data processing",
                "keywords": ["opt-out", "pre-checked", "implied consent"],
                "regex_patterns": [],
                "risk_level": "high",
            }
        ]
    )
    
    if update:
        print(f"   Regulation update registered: {update.id}")
        print(f"   Affected content count: {update.affected_content_count}")
    
    print("\n2. Listing active regulation updates...")
    updates = await updater.get_active_updates()
    for u in updates[:3]:
        print(f"   - {u['title']} ({u['status']}): {u['affected_content_count']} affected")


async def demo_complaint_ingestion():
    print("\n" + "=" * 60)
    print("COMPLAINT MONITORING DEMO")
    print("=" * 60)
    
    monitor = ContentMonitor()
    
    print("\n1. Ingesting sample complaints...")
    from src.database import get_session
    from src.models import SourceContent
    
    async with get_session() as session:
        from sqlalchemy import select
        result = await session.execute(select(SourceContent).limit(1))
        content = result.scalar_one_or_none()
        
        if content:
            print(f"   Using content: {content.title}")
            
            for i in range(3):
                complaint = await monitor.ingest_complaint({
                    "source_content_id": content.id,
                    "language": "en-US",
                    "region": "NA",
                    "source": "user_feedback",
                    "complaint_type": "misleading_advertising",
                    "description": f"Complaint #{i+1}: The product claims seem misleading and not scientifically proven.",
                    "severity": "medium",
                    "reporter_contact": f"user{i}@example.com",
                })
                if complaint:
                    print(f"   Complaint {complaint.id} ingested successfully")
    
    print("\n2. Getting complaint summary...")
    summary = await monitor.get_complaint_summary(hours=24)
    print(f"   Total complaints (24h): {summary['total_complaints']}")
    print(f"   By severity: {summary['by_severity']}")
    print(f"   By region: {summary['by_region']}")


def run_api_mode():
    from src.api.main import run_api_server
    run_api_server()


async def main():
    parser = argparse.ArgumentParser(
        description="Global Content Publishing & Compliance Management System"
    )
    parser.add_argument(
        "mode",
        nargs="?",
        default="scheduler",
        choices=["scheduler", "once", "demo-query", "demo-regulation", "demo-complaint", "demo-all", "api"],
        help="Running mode (default: scheduler)"
    )
    parser.add_argument(
        "--init-db",
        action="store_true",
        help="Initialize database tables"
    )
    
    args = parser.parse_args()
    
    setup_logging()
    
    if args.init_db:
        from src.database import create_tables, init_database
        init_database()
        await create_tables()
        print("Database initialized successfully!")
        return
    
    if args.mode == "scheduler":
        await run_scheduler_mode()
    elif args.mode == "once":
        await run_once_mode()
    elif args.mode == "demo-query":
        await demo_query()
    elif args.mode == "demo-regulation":
        await demo_regulation_update()
    elif args.mode == "demo-complaint":
        await demo_complaint_ingestion()
    elif args.mode == "demo-all":
        await run_once_mode()
        await demo_query()
        await demo_regulation_update()
        await demo_complaint_ingestion()
    elif args.mode == "api":
        run_api_mode()


if __name__ == "__main__":
    asyncio.run(main())
