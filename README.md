# 全球多语言内容发布与合规自动管理系统

## 系统概述

这是一个功能完整的全球多语言内容发布与合规自动管理系统，支持每天数千篇内容的高并发处理。系统覆盖内容从创建到发布后的全生命周期管理，包括自动翻译、合规扫描、审批流程、投诉监控、法规更新追踪等核心功能。

## 核心功能

### 1. 内容扫描与翻译任务生成
- 每天自动扫描源内容库的变化
- 根据内容主题和目标市场自动生成多语言翻译任务
- 智能分配任务优先级（基于内容类型、主题标签、目标区域）
- 支持内容版本管理和增量更新

### 2. 翻译引擎与人工校验
- 自动调用翻译引擎进行初译（支持Google翻译等主流API）
- 智能分配译员并创建人工校验任务
- 超过24小时未完成自动提升优先级并通知译员
- 支持翻译质量评估和版本追踪

### 3. 合规扫描与法规库
- 翻译完成后自动扫描目标语言内容
- 内置欧盟、北美、亚太三大区域法规库（GDPR、CCPA、PIPL等）
- 根据关键词和正则表达式标记潜在违规点
- 自动生成合规报告送审，支持多级风险分级

### 4. 智能审批流程
- 根据内容类型（新闻、产品说明、合规声明）和地区自动匹配审批流程
- 支持多级审批和并行审批
- 超48小时未审批自动升级并短信催办
- 完整的审批记录和审计追踪

### 5. 发布后监控与自动撤回
- 实时监控用户投诉和外部监管反馈
- 24小时内投诉超过预设阈值自动撤回内容
- 自动生成事件分析报告和改进建议
- 支持投诉分类管理和趋势分析

### 6. 多维度统计报表
- 每天凌晨自动统计各语言区域的关键指标
- 内容覆盖率、翻译及时率、合规通过率、投诉率
- 生成可视化图表（柱状图、热力图、饼图等）
- 支持导出PDF和Excel格式

### 7. 历史查询与日志导出
- 支持按内容ID、语言、发布时间、合规状态组合查询
- 完整的历史版本和审批记录追踪
- 一键批量导出操作日志（CSV/Excel/JSON格式）
- 支持内容批量导出

### 8. 法规更新自动扫描
- 当某个地区法规更新时，自动扫描所有已发布内容
- 智能标记可能受影响的内容项
- 自动生成更新工单分配给内容团队
- 支持法规版本管理和生效时间追踪

## 系统架构

```
project/
├── src/
│   ├── __init__.py
│   ├── config.py              # 配置管理
│   ├── database.py            # 数据库连接与会话管理
│   ├── models.py              # 数据模型（14个数据表）
│   ├── utils.py               # 工具函数
│   ├── content_scanner.py     # 内容扫描模块
│   ├── translation_manager.py # 翻译管理模块
│   ├── compliance_scanner.py  # 合规扫描模块
│   ├── approval_manager.py    # 审批管理模块
│   ├── monitoring.py          # 监控模块
│   ├── reporting.py           # 报表生成模块
│   ├── query_engine.py       # 查询引擎
│   ├── regulation_updater.py  # 法规更新模块
│   └── scheduler.py           # 主调度器
├── data/
│   ├── source_content/        # 源内容目录
│   ├── compliance/            # 法规库文件
│   │   ├── eu_rules.json
│   │   ├── na_rules.json
│   │   └── apac_rules.json
│   └── reports/               # 报表输出目录
├── logs/                      # 日志目录
├── config.yaml                # 主配置文件
├── requirements.txt           # 依赖包
├── .env.example               # 环境变量示例
├── main.py                    # 主入口
└── README.md                  # 本文档
```

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置环境变量

复制 `.env.example` 为 `.env` 并填入实际配置：

```bash
cp .env.example .env
```

### 3. 初始化数据库

```bash
python main.py --init-db
```

### 4. 运行系统

#### 模式1：后台持续运行（调度器模式）

```bash
python main.py scheduler
```

#### 模式2：单次运行所有任务

```bash
python main.py once
```

#### 模式3：运行完整演示

```bash
python main.py demo-all
```

#### 其他演示模式

```bash
# 查询引擎演示
python main.py demo-query

# 法规更新演示
python main.py demo-regulation

# 投诉监控演示
python main.py demo-complaint
```

## 配置说明

### config.yaml 主要配置项

**系统配置**
- `max_concurrent_tasks`: 最大并发任务数（默认100）
- `batch_size`: 批处理大小（默认50）

**内容配置**
- `source_dir`: 源内容目录
- `scan_interval_minutes`: 扫描间隔（分钟）
- `supported_languages`: 支持的语言列表
- `regions`: 目标区域列表

**翻译配置**
- `engine`: 翻译引擎类型
- `api_key`: 翻译API密钥
- `priority_threshold_hours`: 翻译超时阈值（小时）
- `translator_pool`: 译员池配置

**合规配置**
- `rule_files`: 各区域法规文件路径
- `risk_levels`: 风险级别定义

**审批配置**
- `workflows`: 审批工作流定义
- `escalation_hours`: 审批超时阈值（小时）
- `approvers`: 审批人列表

**监控配置**
- `complaint_threshold`: 投诉阈值
- `monitoring_window_hours`: 监控时间窗口
- `auto_withdraw`: 是否自动撤回

**报表配置**
- `daily_report_time`: 每日报表生成时间
- `output_dir`: 报表输出目录
- `formats`: 导出格式（pdf/excel）

## 数据模型

系统包含14个核心数据表：

1. **source_content** - 源内容主表
2. **content_translations** - 翻译任务表
3. **compliance_rules** - 合规规则库
4. **compliance_scans** - 合规扫描记录表
5. **compliance_reviews** - 合规审核任务表
6. **approval_tasks** - 审批任务表
7. **complaints** - 投诉记录表
8. **operation_logs** - 操作日志表
9. **notifications** - 通知记录表
10. **regulation_updates** - 法规更新记录表
11. **daily_metrics** - 每日指标统计表
12. **work_items** - 工作项工单表

## 高并发处理设计

系统采用以下设计来应对每天数千篇内容的高并发处理：

1. **异步IO架构**: 全面使用 asyncio 和 aiohttp 实现非阻塞IO
2. **连接池管理**: 数据库连接池配置，支持高并发访问
3. **批量处理**: 采用分批处理策略，避免内存溢出
4. **信号量控制**: 使用 semaphore 限制最大并发数
5. **任务队列**: APScheduler 调度器管理定时任务
6. **幂等性设计**: 支持任务重试和断点续跑
7. **缓存机制**: 合规规则等热点数据内存缓存

## 扩展开发

### 添加新的合规规则

在 `data/compliance/` 目录下编辑对应区域的 JSON 文件，或通过 API 动态添加：

```python
from src.regulation_updater import RegulationUpdater

updater = RegulationUpdater()
await updater.register_regulation_update(
    region="EU",
    category="privacy",
    title="New GDPR Update",
    description="...",
    new_rules=[
        {
            "name": "Rule Name",
            "category": "privacy",
            "keywords": ["keyword1", "keyword2"],
            "regex_patterns": [r"\bregex\b"],
            "risk_level": "high",
        }
    ]
)
```

### 添加新的翻译引擎

继承并扩展 `TranslationManager` 类，实现自定义的 `_call_translation_engine` 方法。

### 自定义审批流程

在 `config.yaml` 的 `approval.workflows` 节点配置不同内容类型和区域的审批链。

## API 使用示例

```python
import asyncio
from src.query_engine import QueryEngine
from src.monitoring import ContentMonitor

async def example():
    # 查询内容
    engine = QueryEngine()
    result = await engine.query_content(
        content_type="news",
        status="published",
        limit=10
    )
    print(f"Found {result['total']} contents")
    
    # 导出日志
    export_path = await engine.export_logs(
        output_format="excel",
        date_from=datetime(2024, 1, 1)
    )
    print(f"Logs exported to: {export_path}")

asyncio.run(example())
```

## 技术栈

- **核心框架**: Python 3.9+ / asyncio
- **数据库**: SQLAlchemy 2.0 + aiosqlite（可扩展为 PostgreSQL/MySQL）
- **调度器**: APScheduler
- **数据处理**: Pandas / NumPy
- **可视化**: Matplotlib / Seaborn
- **报表导出**: openpyxl / fpdf2
- **通知**: Twilio (SMS) / SMTP (Email)
- **日志**: Loguru
- **配置**: Pydantic / PyYAML

## 许可证

MIT License
