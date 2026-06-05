import asyncio
import hashlib
import json
import re
import smtplib
from datetime import datetime, timezone, timedelta
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from pathlib import Path
from typing import Any, Dict, List, Optional, Callable, TypeVar, ParamSpec
from functools import wraps
import aiohttp
from loguru import logger
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from .config import get_config

T = TypeVar('T')
P = ParamSpec('P')


def setup_logging() -> None:
    config = get_config()
    log_config = config.logging
    
    log_dir = Path(log_config.file).parent
    log_dir.mkdir(parents=True, exist_ok=True)
    
    logger.remove()
    logger.add(
        log_config.file,
        level=log_config.level,
        rotation=log_config.rotation,
        retention=log_config.retention,
        format=log_config.format,
        enqueue=True,
    )
    logger.add(
        lambda msg: print(msg, end=''),
        level="INFO",
        format=log_config.format,
    )
    
    logger.info("Logging system initialized")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def calculate_hash(content: str) -> str:
    return hashlib.sha256(content.encode('utf-8')).hexdigest()


def ensure_directory(path: str) -> None:
    Path(path).mkdir(parents=True, exist_ok=True)


async def send_sms(phone_number: str, message: str) -> bool:
    config = get_config()
    sms_config = config.notification.sms
    
    if not sms_config.enabled:
        logger.warning(f"SMS not enabled, skipping message to {phone_number}")
        return False
    
    try:
        from twilio.rest import Client
        client = Client(sms_config.account_sid, sms_config.auth_token)
        message = client.messages.create(
            body=message,
            from_=sms_config.from_number,
            to=phone_number
        )
        logger.info(f"SMS sent to {phone_number}: {message.sid}")
        return True
    except Exception as e:
        logger.error(f"Failed to send SMS to {phone_number}: {e}")
        return False


async def send_email(to_email: str, subject: str, body: str, is_html: bool = False) -> bool:
    config = get_config()
    email_config = config.notification.email
    
    if not email_config.enabled:
        logger.warning(f"Email not enabled, skipping message to {to_email}")
        return False
    
    try:
        msg = MIMEMultipart()
        msg['From'] = email_config.from_email
        msg['To'] = to_email
        msg['Subject'] = subject
        
        content_type = 'html' if is_html else 'plain'
        msg.attach(MIMEText(body, content_type, 'utf-8'))
        
        with smtplib.SMTP(email_config.smtp_host, email_config.smtp_port) as server:
            server.starttls()
            server.login(email_config.username, email_config.password)
            server.send_message(msg)
        
        logger.info(f"Email sent to {to_email}")
        return True
    except Exception as e:
        logger.error(f"Failed to send email to {to_email}: {e}")
        return False


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type((aiohttp.ClientError, asyncio.TimeoutError)),
)
async def http_get(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = 30) -> Dict[str, Any]:
    async with aiohttp.ClientSession() as session:
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=timeout)) as response:
            response.raise_for_status()
            return await response.json()


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception_type((aiohttp.ClientError, asyncio.TimeoutError)),
)
async def http_post(url: str, data: Dict[str, Any], headers: Optional[Dict[str, str]] = None, timeout: int = 30) -> Dict[str, Any]:
    async with aiohttp.ClientSession() as session:
        async with session.post(url, json=data, headers=headers, timeout=aiohttp.ClientTimeout(total=timeout)) as response:
            response.raise_for_status()
            return await response.json()


def determine_priority(content_type: str, topic_tags: List[str], target_regions: List[str]) -> str:
    from .models import TaskPriority
    
    high_priority_types = {"compliance_statement", "news"}
    high_priority_topics = {"urgent", "breaking", "legal", "regulatory"}
    high_priority_regions = {"EU", "NA"}
    
    score = 0
    
    if content_type in high_priority_types:
        score += 2
    
    if any(tag in high_priority_topics for tag in topic_tags):
        score += 2
    
    if any(region in high_priority_regions for region in target_regions):
        score += 1
    
    if score >= 3:
        return TaskPriority.URGENT.value
    elif score >= 2:
        return TaskPriority.HIGH.value
    elif score >= 1:
        return TaskPriority.MEDIUM.value
    else:
        return TaskPriority.LOW.value


def match_region_to_languages(region: str) -> List[str]:
    region_language_map = {
        "EU": ["en-GB", "de-DE", "fr-FR", "es-ES", "it-IT", "nl-NL", "pl-PL"],
        "NA": ["en-US", "es-MX", "fr-CA"],
        "APAC": ["zh-CN", "ja-JP", "ko-KR", "en-IN", "id-ID", "th-TH", "vi-VN"],
        "LATAM": ["es-ES", "pt-BR"],
        "MENA": ["ar-SA", "en-US"],
    }
    return region_language_map.get(region, ["en-US"])


async def run_concurrently(tasks: List[Callable], max_concurrent: int = 50) -> List[Any]:
    semaphore = asyncio.Semaphore(max_concurrent)
    
    async def sem_task(task: Callable) -> Any:
        async with semaphore:
            return await task()
    
    return await asyncio.gather(*[sem_task(task) for task in tasks])


def batch_process(items: List[Any], batch_size: int) -> List[List[Any]]:
    return [items[i:i + batch_size] for i in range(0, len(items), batch_size)]


def format_datetime(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC")


def parse_datetime(dt_str: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(dt_str.replace('Z', '+00:00'))
    except (ValueError, AttributeError):
        return None


def load_json_file(file_path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Failed to load JSON file {file_path}: {e}")
        return None


def save_json_file(data: Dict[str, Any], file_path: str) -> bool:
    try:
        ensure_directory(str(Path(file_path).parent))
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        logger.error(f"Failed to save JSON file {file_path}: {e}")
        return False


def sanitize_filename(filename: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', '_', filename)
