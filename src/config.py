import os
import re
from pathlib import Path
from typing import Dict, List, Any, Optional
from functools import lru_cache
import yaml
from pydantic import BaseModel, Field
from loguru import logger


def _resolve_env_vars(value: Any) -> Any:
    if isinstance(value, str):
        pattern = re.compile(r'\$\{([^}]+)\}')
        matches = pattern.findall(value)
        for match in matches:
            env_value = os.getenv(match, '')
            value = value.replace(f'${{{match}}}', env_value)
        return value
    elif isinstance(value, dict):
        return {k: _resolve_env_vars(v) for k, v in value.items()}
    elif isinstance(value, list):
        return [_resolve_env_vars(item) for item in value]
    return value


class SystemConfig(BaseModel):
    name: str = "Global Content System"
    version: str = "1.0.0"
    timezone: str = "Asia/Shanghai"
    max_concurrent_tasks: int = 100
    batch_size: int = 50
    redis_url: str = "redis://localhost:6379/0"
    api_host: str = "0.0.0.0"
    api_port: int = 8000


class DatabaseConfig(BaseModel):
    url: str = "sqlite+aiosqlite:///./data/content_system.db"
    echo: bool = False
    pool_size: int = 20
    max_overflow: int = 30


class ContentConfig(BaseModel):
    source_dir: str = "./data/source_content"
    scan_interval_minutes: int = 60
    supported_languages: List[str] = Field(default_factory=list)
    regions: List[str] = Field(default_factory=list)
    content_types: List[str] = Field(default_factory=list)


class Translator(BaseModel):
    id: str
    name: str
    email: str
    phone: str
    languages: List[str] = Field(default_factory=list)


class TranslationConfig(BaseModel):
    engine: str = "baidu"
    api_key: str = ""
    api_endpoint: str = "https://fanyi-api.baidu.com/api/trans/vip/translate"
    app_id: str = ""
    secret_key: str = ""
    timeout_seconds: int = 30
    max_retries: int = 3
    priority_threshold_hours: int = 24
    auto_escalate: bool = True
    translator_pool: List[Translator] = Field(default_factory=list)


class ComplianceConfig(BaseModel):
    rule_files: Dict[str, str] = Field(default_factory=dict)
    scan_timeout_seconds: int = 60
    auto_flag: bool = True
    risk_levels: List[str] = Field(default_factory=list)


class Approver(BaseModel):
    id: str
    name: str
    email: str
    phone: str


class ApprovalConfig(BaseModel):
    workflows: Dict[str, Dict[str, List[str]]] = Field(default_factory=dict)
    escalation_hours: int = 48
    approvers: List[Approver] = Field(default_factory=list)


class MonitoringConfig(BaseModel):
    complaint_threshold: int = 10
    monitoring_window_hours: int = 24
    auto_withdraw: bool = True
    complaint_sources: List[str] = Field(default_factory=list)


class ReportingConfig(BaseModel):
    daily_report_time: str = "02:00"
    output_dir: str = "./data/reports"
    formats: List[str] = Field(default_factory=list)
    metrics: List[str] = Field(default_factory=list)


class SMSConfig(BaseModel):
    provider: str = "twilio"
    account_sid: str = ""
    auth_token: str = ""
    from_number: str = ""
    enabled: bool = True


class EmailConfig(BaseModel):
    smtp_host: str = ""
    smtp_port: int = 587
    username: str = ""
    password: str = ""
    from_email: str = ""
    enabled: bool = True


class NotificationConfig(BaseModel):
    sms: SMSConfig = Field(default_factory=SMSConfig)
    email: EmailConfig = Field(default_factory=EmailConfig)


class LoggingConfig(BaseModel):
    level: str = "INFO"
    file: str = "./logs/system.log"
    rotation: str = "100 MB"
    retention: str = "30 days"
    format: str = "{time:YYYY-MM-DD HH:mm:ss} | {level} | {name}:{function}:{line} - {message}"


class AppConfig(BaseModel):
    system: SystemConfig = Field(default_factory=SystemConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    content: ContentConfig = Field(default_factory=ContentConfig)
    translation: TranslationConfig = Field(default_factory=TranslationConfig)
    compliance: ComplianceConfig = Field(default_factory=ComplianceConfig)
    approval: ApprovalConfig = Field(default_factory=ApprovalConfig)
    monitoring: MonitoringConfig = Field(default_factory=MonitoringConfig)
    reporting: ReportingConfig = Field(default_factory=ReportingConfig)
    notification: NotificationConfig = Field(default_factory=NotificationConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)


@lru_cache(maxsize=1)
def load_config(config_path: Optional[str] = None) -> AppConfig:
    if config_path is None:
        config_path = Path(__file__).parent.parent / "config.yaml"
    
    config_path = Path(config_path)
    
    if not config_path.exists():
        logger.warning(f"Config file not found at {config_path}, using default config")
        return AppConfig()
    
    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            raw_config = yaml.safe_load(f)
        
        resolved_config = _resolve_env_vars(raw_config)
        config = AppConfig(**resolved_config)
        
        logger.info(f"Config loaded successfully from {config_path}")
        return config
    except Exception as e:
        logger.error(f"Failed to load config: {e}")
        return AppConfig()


def get_config() -> AppConfig:
    return load_config()
