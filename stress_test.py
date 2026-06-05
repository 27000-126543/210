#!/usr/bin/env python3
"""
压力测试脚本 - 验证系统每天处理数千篇内容的能力
"""
import asyncio
import time
import random
import statistics
from datetime import datetime
from typing import List, Dict, Any
from loguru import logger
import httpx

from src.database import get_session, init_database, create_tables
from src.models import SourceContent, ContentTranslation
from src.content_scanner import ContentScanner
from src.translation_manager import TranslationManager
from src.compliance_scanner import ComplianceScanner
from src.config import get_config
from src.utils import utc_now

config = get_config()

CONTENT_TEMPLATES = [
    {
        "title_prefix": "Product Launch",
        "content": "We are excited to announce the launch of our new {product} {feature}. This revolutionary product will transform the way you {use_case}. With advanced {technology} technology, it delivers unprecedented performance and reliability.",
        "type": "product_description",
        "tags": ["product_launch", "marketing"],
        "regions": ["EU", "NA", "APAC"],
    },
    {
        "title_prefix": "Breaking News",
        "content": "In a major development today, {company} announced {event}. Industry experts believe this will have significant impact on the {industry} sector. Stay tuned for more updates as the story unfolds.",
        "type": "news",
        "tags": ["news", "industry"],
        "regions": ["EU", "NA", "APAC", "LATAM", "MENA"],
    },
    {
        "title_prefix": "Compliance Update",
        "content": "Please be advised of the following compliance update regarding {regulation}. All organizations must ensure they are in full compliance by {deadline}. Failure to comply may result in penalties and legal consequences.",
        "type": "compliance_statement",
        "tags": ["compliance", "legal"],
        "regions": ["EU", "NA", "APAC"],
    },
    {
        "title_prefix": "Technical Documentation",
        "content": "This document provides comprehensive instructions for {topic}. Topics covered include: installation, configuration, troubleshooting, and best practices. Following these guidelines will ensure optimal performance and system stability.",
        "type": "technical_document",
        "tags": ["technical", "documentation"],
        "regions": ["EU", "NA", "APAC"],
    },
    {
        "title_prefix": "Marketing Campaign",
        "content": "Introducing our special {season} sale! Get up to {discount}% off on all {category} products. This limited-time offer ends on {end_date}. Don't miss out on these incredible savings!",
        "type": "marketing",
        "tags": ["marketing", "promotion"],
        "regions": ["EU", "NA", "APAC", "LATAM"],
    },
]

PRODUCT_NAMES = ["AI Assistant", "Cloud Platform", "Data Analytics Suite", "Mobile Application", "Enterprise Solution"]
FEATURES = ["feature", "module", "service", "platform", "toolkit"]
USE_CASES = ["work", "collaborate", "analyze data", "manage projects", "automate workflows"]
TECHNOLOGIES = ["AI/ML", "cloud-native", "blockchain", "quantum", "edge computing"]
COMPANIES = ["TechCorp", "GlobalTech", "InnoVation", "DataDriven", "FutureSystems"]
EVENTS = ["a strategic partnership", "a major acquisition", "a groundbreaking product", "new leadership", "expansion plans"]
INDUSTRIES = ["technology", "healthcare", "finance", "retail", "manufacturing"]
REGULATIONS = ["GDPR Article 8", "CCPA amendments", "PIPL requirements", "ISO 27001 updates", "SOC 2 compliance"]
DEADLINES = ["December 31, 2024", "June 30, 2025", "January 15, 2025", "March 1, 2025"]
TOPICS = ["API integration", "database migration", "system architecture", "security implementation", "performance optimization"]
SEASONS = ["Summer", "Winter", "Spring", "Fall", "Holiday"]
DISCOUNTS = [30, 40, 50, 60, 70]
CATEGORIES = ["software", "hardware", "services", "solutions", "subscriptions"]
END_DATES = ["December 31", "January 15", "February 28", "March 15", "April 1"]


def generate_content(index: int) -> Dict[str, Any]:
    template = random.choice(CONTENT_TEMPLATES)
    product = random.choice(PRODUCT_NAMES)
    feature = random.choice(FEATURES)
    use_case = random.choice(USE_CASES)
    technology = random.choice(TECHNOLOGIES)
    company = random.choice(COMPANIES)
    event = random.choice(EVENTS)
    industry = random.choice(INDUSTRIES)
    regulation = random.choice(REGULATIONS)
    deadline = random.choice(DEADLINES)
    topic = random.choice(TOPICS)
    season = random.choice(SEASONS)
    discount = random.choice(DISCOUNTS)
    category = random.choice(CATEGORIES)
    end_date = random.choice(END_DATES)
    
    title = f"{template['title_prefix']}: {product} {index + 1}"
    content = template["content"].format(
        product=product,
        feature=feature,
        use_case=use_case,
        technology=technology,
        company=company,
        event=event,
        industry=industry,
        regulation=regulation,
        deadline=deadline,
        topic=topic,
        season=season,
        discount=discount,
        category=category,
        end_date=end_date,
    )
    
    return {
        "title": title,
        "content": content,
        "source_language": "en-US",
        "content_type": template["type"],
        "topic_tags": template["tags"],
        "target_regions": random.sample(template["regions"], k=random.randint(2, len(template["regions"]))),
    }


class StressTester:
    def __init__(self):
        self.scanner = ContentScanner()
        self.translation_manager = TranslationManager()
        self.compliance_scanner = ComplianceScanner()
        self.results = {
            "content_creation": {"times": [], "count": 0},
            "content_scan": {"times": [], "count": 0},
            "translation_process": {"times": [], "count": 0},
            "compliance_scan": {"times": [], "count": 0},
        }
    
    async def create_test_contents(self, count: int) -> List[str]:
        logger.info(f"Creating {count} test contents...")
        content_ids = []
        start_time = time.time()
        
        batch_size = 50
        for i in range(0, count, batch_size):
            batch_end = min(i + batch_size, count)
            batch_contents = []
            
            for j in range(i, batch_end):
                content_data = generate_content(j)
                content_id = f"stress_cnt_{int(time.time())}_{j}"
                batch_contents.append({
                    "id": content_id,
                    **content_data,
                    "status": "draft",
                    "version": 1,
                    "created_at": utc_now(),
                    "updated_at": utc_now(),
                })
            
            async with get_session() as session:
                for data in batch_contents:
                    content = SourceContent(**data)
                    session.add(content)
                    content_ids.append(data["id"])
                await session.commit()
            
            logger.info(f"Created batch {i//batch_size + 1}/{(count + batch_size - 1)//batch_size}: {len(batch_contents)} contents")
        
        elapsed = time.time() - start_time
        self.results["content_creation"]["times"].append(elapsed)
        self.results["content_creation"]["count"] += count
        
        logger.info(f"Created {count} contents in {elapsed:.2f}s ({count/elapsed:.1f} items/s)")
        return content_ids
    
    async def run_content_scan(self):
        logger.info("Running content scan...")
        start_time = time.time()
        
        result = await self.scanner.run_scan_cycle()
        
        elapsed = time.time() - start_time
        self.results["content_scan"]["times"].append(elapsed)
        self.results["content_scan"]["count"] += result.get("new_contents", 0) + result.get("updated_contents", 0)
        
        logger.info(f"Content scan completed in {elapsed:.2f}s: {result}")
        return result
    
    async def run_translation_process(self):
        logger.info("Running translation process...")
        start_time = time.time()
        
        result = await self.translation_manager.run_translation_cycle()
        
        elapsed = time.time() - start_time
        self.results["translation_process"]["times"].append(elapsed)
        self.results["translation_process"]["count"] += result.get("machine_translations_completed", 0)
        
        logger.info(f"Translation process completed in {elapsed:.2f}s: {result}")
        return result
    
    async def run_compliance_scan(self):
        logger.info("Running compliance scan...")
        start_time = time.time()
        
        result = await self.compliance_scanner.run_compliance_cycle()
        
        elapsed = time.time() - start_time
        self.results["compliance_scan"]["times"].append(elapsed)
        self.results["compliance_scan"]["count"] += result.get("scans_completed", 0)
        
        logger.info(f"Compliance scan completed in {elapsed:.2f}s: {result}")
        return result
    
    async def get_stats(self) -> Dict[str, Any]:
        async with get_session() as session:
            from sqlalchemy import select, func
            
            content_count = await session.execute(select(func.count(SourceContent.id)))
            translation_count = await session.execute(select(func.count(ContentTranslation.id)))
            
            return {
                "total_contents": content_count.scalar(),
                "total_translations": translation_count.scalar(),
            }
    
    def print_results(self):
        print("\n" + "=" * 80)
        print("STRESS TEST RESULTS")
        print("=" * 80)
        
        for operation, data in self.results.items():
            if data["times"]:
                avg_time = statistics.mean(data["times"])
                total_time = sum(data["times"])
                total_count = data["count"]
                throughput = total_count / total_time if total_time > 0 else 0
                
                print(f"\n{operation.upper()}:")
                print(f"  Total items processed: {total_count}")
                print(f"  Total time: {total_time:.2f}s")
                print(f"  Average time per batch: {avg_time:.2f}s")
                print(f"  Throughput: {throughput:.1f} items/s")
        
        print("\n" + "-" * 80)
        print("PERFORMANCE ESTIMATES")
        print("-" * 80)
        
        daily_estimate = 0
        if self.results["content_creation"]["times"]:
            create_throughput = self.results["content_creation"]["count"] / sum(self.results["content_creation"]["times"])
            daily_estimate = create_throughput * 8 * 3600
            print(f"  Estimated daily capacity (8 hours): {int(daily_estimate):,} contents")
        
        if daily_estimate >= 3000:
            print(f"  ✅  System can handle {daily_estimate:,.0f}+ contents/day (target: 3,000)")
        else:
            print(f"  ⚠️  Estimated {daily_estimate:,.0f} contents/day, may need optimization")
        
        print("=" * 80)


async def run_stress_test(content_count: int = 100):
    logger.info(f"Starting stress test with {content_count} contents...")
    
    tester = StressTester()
    
    print("\n" + "=" * 80)
    print(f"STRESS TEST - {content_count} CONTENTS")
    print("=" * 80)
    
    initial_stats = await tester.get_stats()
    print(f"\nInitial state: {initial_stats['total_contents']} contents, {initial_stats['total_translations']} translations")
    
    content_ids = await tester.create_test_contents(content_count)
    
    await tester.run_content_scan()
    
    await asyncio.sleep(1)
    await tester.run_translation_process()
    
    await asyncio.sleep(1)
    await tester.run_compliance_scan()
    
    final_stats = await tester.get_stats()
    print(f"\nFinal state: {final_stats['total_contents']} contents, {final_stats['total_translations']} translations")
    print(f"New translations created: {final_stats['total_translations'] - initial_stats['total_translations']}")
    
    tester.print_results()
    
    return tester


async def run_api_stress_test(api_url: str = "http://localhost:8000", request_count: int = 200):
    """Test API endpoint performance"""
    logger.info(f"Starting API stress test with {request_count} requests...")
    
    print("\n" + "=" * 80)
    print(f"API STRESS TEST - {request_count} REQUESTS")
    print("=" * 80)
    
    async with httpx.AsyncClient(timeout=30.0) as client:
        start_time = time.time()
        tasks = []
        
        for i in range(request_count):
            if i % 3 == 0:
                task = client.get(f"{api_url}/api/stats")
            elif i % 3 == 1:
                task = client.get(f"{api_url}/api/contents?limit=10")
            else:
                task = client.get(f"{api_url}/api/health")
            tasks.append(task)
        
        responses = await asyncio.gather(*tasks, return_exceptions=True)
        
        elapsed = time.time() - start_time
        
        success_count = sum(1 for r in responses if not isinstance(r, Exception) and r.status_code == 200)
        error_count = len(responses) - success_count
        
        print(f"\nTotal requests: {request_count}")
        print(f"Successful: {success_count}")
        print(f"Failed: {error_count}")
        print(f"Total time: {elapsed:.2f}s")
        print(f"Requests/second: {request_count/elapsed:.1f}")
        
        if error_count == 0 and request_count/elapsed > 50:
            print("✅ API performance is excellent!")
        elif error_count < request_count * 0.05:
            print("⚠️ API performance is acceptable")
        else:
            print("❌ API needs optimization")
    
    print("=" * 80)


if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Stress test the content management system")
    parser.add_argument("--count", type=int, default=100, help="Number of test contents to create")
    parser.add_argument("--api", action="store_true", help="Run API stress test")
    parser.add_argument("--api-url", type=str, default="http://localhost:8000", help="API base URL")
    parser.add_argument("--api-count", type=int, default=200, help="Number of API requests")
    
    args = parser.parse_args()
    
    init_database()
    
    if args.api:
        asyncio.run(run_api_stress_test(args.api_url, args.api_count))
    else:
        asyncio.run(run_stress_test(args.count))
