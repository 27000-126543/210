import io
import json
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
from pathlib import Path
from sqlalchemy import select, and_, func
from sqlalchemy.ext.asyncio import AsyncSession
from loguru import logger
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import seaborn as sns

from .database import get_session
from .models import (
    SourceContent,
    ContentTranslation,
    ComplianceScan,
    ApprovalTask,
    Complaint,
    DailyMetric,
    ContentStatus,
    TaskStatus,
    RiskLevel,
    OperationLog,
)
from .config import get_config
from .utils import utc_now, ensure_directory, save_json_file


class ReportGenerator:
    def __init__(self):
        self.config = get_config()
        self.report_config = self.config.reporting
        self.output_dir = Path(self.report_config.output_dir)
        ensure_directory(str(self.output_dir))
    
    async def calculate_daily_metrics(self, report_date: Optional[str] = None) -> List[DailyMetric]:
        if report_date is None:
            report_date = utc_now().strftime("%Y-%m-%d")
        
        logger.info(f"Calculating daily metrics for {report_date}")
        
        metrics_list = []
        
        date_start = datetime.strptime(report_date, "%Y-%m-%d").replace(tzinfo=utc_now().tzinfo)
        date_end = date_start + timedelta(days=1)
        
        regions = self.config.content.regions
        languages = self.config.content.supported_languages
        
        for region in regions:
            for language in languages:
                metric = await self._calculate_region_language_metric(
                    region, language, date_start, date_end, report_date
                )
                if metric:
                    metrics_list.append(metric)
        
        async with get_session() as session:
            for metric in metrics_list:
                existing = await session.execute(
                    select(DailyMetric).where(
                        and_(
                            DailyMetric.report_date == metric.report_date,
                            DailyMetric.region == metric.region,
                            DailyMetric.language == metric.language,
                        )
                    )
                )
                existing_metric = existing.scalar_one_or_none()
                
                if existing_metric:
                    existing_metric.content_coverage = metric.content_coverage
                    existing_metric.translation_timeliness_rate = metric.translation_timeliness_rate
                    existing_metric.compliance_pass_rate = metric.compliance_pass_rate
                    existing_metric.complaint_rate = metric.complaint_rate
                    existing_metric.approval_efficiency = metric.approval_efficiency
                    existing_metric.total_contents = metric.total_contents
                    existing_metric.translated_contents = metric.translated_contents
                    existing_metric.published_contents = metric.published_contents
                    existing_metric.complaint_count = metric.complaint_count
                else:
                    session.add(metric)
            
            await session.commit()
        
        logger.info(f"Generated {len(metrics_list)} daily metrics")
        return metrics_list
    
    async def _calculate_region_language_metric(
        self,
        region: str,
        language: str,
        date_start: datetime,
        date_end: datetime,
        report_date: str
    ) -> Optional[DailyMetric]:
        async with get_session() as session:
            total_result = await session.execute(
                select(func.count(SourceContent.id)).where(
                    and_(
                        SourceContent.created_at >= date_start,
                        SourceContent.created_at < date_end,
                        SourceContent.target_regions.op('->>')('$').like(f'%{region}%'),
                    )
                )
            )
            total_contents = total_result.scalar_one() or 0
            
            if total_contents == 0:
                return None
            
            translated_result = await session.execute(
                select(func.count(ContentTranslation.id.distinct())).where(
                    and_(
                        ContentTranslation.created_at >= date_start,
                        ContentTranslation.created_at < date_end,
                        ContentTranslation.target_language == language,
                        ContentTranslation.status == TaskStatus.COMPLETED.value,
                    )
                )
            )
            translated_contents = translated_result.scalar_one() or 0
            
            published_result = await session.execute(
                select(func.count(SourceContent.id)).where(
                    and_(
                        SourceContent.updated_at >= date_start,
                        SourceContent.updated_at < date_end,
                        SourceContent.status == ContentStatus.PUBLISHED.value,
                        SourceContent.target_regions.op('->>')('$').like(f'%{region}%'),
                    )
                )
            )
            published_contents = published_result.scalar_one() or 0
            
            compliance_result = await session.execute(
                select(func.count(ComplianceScan.id)).where(
                    and_(
                        ComplianceScan.scan_completed_at >= date_start,
                        ComplianceScan.scan_completed_at < date_end,
                        ComplianceScan.region == region,
                        ComplianceScan.language == language,
                        ComplianceScan.overall_risk_level == RiskLevel.LOW.value,
                    )
                )
            )
            compliant_count = compliance_result.scalar_one() or 0
            
            total_scans_result = await session.execute(
                select(func.count(ComplianceScan.id)).where(
                    and_(
                        ComplianceScan.scan_completed_at >= date_start,
                        ComplianceScan.scan_completed_at < date_end,
                        ComplianceScan.region == region,
                        ComplianceScan.language == language,
                    )
                )
            )
            total_scans = total_scans_result.scalar_one() or 0
            
            complaint_result = await session.execute(
                select(func.count(Complaint.id)).where(
                    and_(
                        Complaint.created_at >= date_start,
                        Complaint.created_at < date_end,
                        Complaint.region == region,
                    )
                )
            )
            complaint_count = complaint_result.scalar_one() or 0
            
            approval_result = await session.execute(
                select(func.count(ApprovalTask.id)).where(
                    and_(
                        ApprovalTask.completed_at >= date_start,
                        ApprovalTask.completed_at < date_end,
                        ApprovalTask.region == region,
                    )
                )
            )
            approved_count = approval_result.scalar_one() or 0
            
            total_approvals_result = await session.execute(
                select(func.count(ApprovalTask.id)).where(
                    and_(
                        ApprovalTask.created_at >= date_start,
                        ApprovalTask.created_at < date_end,
                        ApprovalTask.region == region,
                    )
                )
            )
            total_approvals = total_approvals_result.scalar_one() or 1
            
            content_coverage = (published_contents / total_contents * 100) if total_contents > 0 else 0
            translation_timeliness = (translated_contents / max(total_contents * 0.5, 1) * 100)
            compliance_pass_rate = (compliant_count / total_scans * 100) if total_scans > 0 else 100
            complaint_rate = (complaint_count / max(published_contents, 1) * 100) if published_contents > 0 else 0
            approval_efficiency = (approved_count / total_approvals * 100) if total_approvals > 0 else 0
            
            return DailyMetric(
                report_date=report_date,
                region=region,
                language=language,
                content_coverage=round(content_coverage, 2),
                translation_timeliness_rate=round(translation_timeliness, 2),
                compliance_pass_rate=round(compliance_pass_rate, 2),
                complaint_rate=round(complaint_rate, 2),
                approval_efficiency=round(approval_efficiency, 2),
                total_contents=total_contents,
                translated_contents=translated_contents,
                published_contents=published_contents,
                complaint_count=complaint_count,
            )
    
    async def generate_visualizations(self, report_date: str) -> Dict[str, str]:
        logger.info(f"Generating visualizations for {report_date}")
        
        chart_paths = {}
        charts_dir = self.output_dir / "charts" / report_date
        ensure_directory(str(charts_dir))
        
        async with get_session() as session:
            result = await session.execute(
                select(DailyMetric).where(DailyMetric.report_date == report_date)
            )
            metrics = list(result.scalars().all())
        
        if not metrics:
            return chart_paths
        
        data = [{
            "region": m.region,
            "language": m.language,
            "content_coverage": m.content_coverage,
            "translation_timeliness": m.translation_timeliness_rate,
            "compliance_pass_rate": m.compliance_pass_rate,
            "complaint_rate": m.complaint_rate,
            "approval_efficiency": m.approval_efficiency,
        } for m in metrics]
        
        df = pd.DataFrame(data)
        
        try:
            fig, axes = plt.subplots(2, 3, figsize=(18, 12))
            fig.suptitle(f'Global Content Performance - {report_date}', fontsize=16, fontweight='bold')
            
            region_metrics = df.groupby('region').mean()
            
            sns.barplot(data=region_metrics, x=region_metrics.index, y='content_coverage', ax=axes[0, 0], palette='viridis')
            axes[0, 0].set_title('Content Coverage by Region (%)')
            axes[0, 0].tick_params(axis='x', rotation=45)
            
            sns.barplot(data=region_metrics, x=region_metrics.index, y='translation_timeliness', ax=axes[0, 1], palette='plasma')
            axes[0, 1].set_title('Translation Timeliness by Region (%)')
            axes[0, 1].tick_params(axis='x', rotation=45)
            
            sns.barplot(data=region_metrics, x=region_metrics.index, y='compliance_pass_rate', ax=axes[0, 2], palette='coolwarm')
            axes[0, 2].set_title('Compliance Pass Rate by Region (%)')
            axes[0, 2].tick_params(axis='x', rotation=45)
            
            sns.barplot(data=region_metrics, x=region_metrics.index, y='complaint_rate', ax=axes[1, 0], palette='Reds')
            axes[1, 0].set_title('Complaint Rate by Region (%)')
            axes[1, 0].tick_params(axis='x', rotation=45)
            
            sns.barplot(data=region_metrics, x=region_metrics.index, y='approval_efficiency', ax=axes[1, 1], palette='Greens')
            axes[1, 1].set_title('Approval Efficiency by Region (%)')
            axes[1, 1].tick_params(axis='x', rotation=45)
            
            metrics_to_plot = ['content_coverage', 'translation_timeliness', 'compliance_pass_rate', 'approval_efficiency']
            avg_metrics = df[metrics_to_plot].mean()
            axes[1, 2].pie(avg_metrics.values, labels=avg_metrics.index, autopct='%1.1f%%', colors=sns.color_palette('Set2'))
            axes[1, 2].set_title('Overall Performance Distribution')
            
            plt.tight_layout()
            
            overview_chart = charts_dir / f'overview_{report_date}.png'
            plt.savefig(overview_chart, dpi=150, bbox_inches='tight')
            plt.close()
            chart_paths['overview'] = str(overview_chart)
            
            heatmap_data = df.pivot_table(index='region', columns='language', values='content_coverage', aggfunc='mean')
            plt.figure(figsize=(12, 8))
            sns.heatmap(heatmap_data, annot=True, fmt='.1f', cmap='YlGnBu', cbar_kws={'label': 'Coverage (%)'})
            plt.title('Content Coverage Heatmap - Region vs Language')
            plt.tight_layout()
            
            heatmap_chart = charts_dir / f'heatmap_{report_date}.png'
            plt.savefig(heatmap_chart, dpi=150, bbox_inches='tight')
            plt.close()
            chart_paths['heatmap'] = str(heatmap_chart)
            
            logger.info(f"Generated {len(chart_paths)} charts")
        except Exception as e:
            logger.error(f"Failed to generate visualizations: {e}")
        
        return chart_paths
    
    async def export_to_excel(self, report_date: str) -> Optional[str]:
        try:
            async with get_session() as session:
                result = await session.execute(
                    select(DailyMetric).where(DailyMetric.report_date == report_date)
                )
                metrics = list(result.scalars().all())
            
            if not metrics:
                return None
            
            data = [{
                "Report Date": m.report_date,
                "Region": m.region,
                "Language": m.language,
                "Content Coverage (%)": m.content_coverage,
                "Translation Timeliness (%)": m.translation_timeliness_rate,
                "Compliance Pass Rate (%)": m.compliance_pass_rate,
                "Complaint Rate (%)": m.complaint_rate,
                "Approval Efficiency (%)": m.approval_efficiency,
                "Total Contents": m.total_contents,
                "Translated Contents": m.translated_contents,
                "Published Contents": m.published_contents,
                "Complaint Count": m.complaint_count,
            } for m in metrics]
            
            df = pd.DataFrame(data)
            
            excel_path = self.output_dir / f"daily_report_{report_date}.xlsx"
            
            with pd.ExcelWriter(str(excel_path), engine='openpyxl') as writer:
                df.to_excel(writer, sheet_name='Daily Metrics', index=False)
                
                summary = df.groupby('Region').agg({
                    'Content Coverage (%)': 'mean',
                    'Translation Timeliness (%)': 'mean',
                    'Compliance Pass Rate (%)': 'mean',
                    'Complaint Rate (%)': 'mean',
                    'Approval Efficiency (%)': 'mean',
                    'Total Contents': 'sum',
                    'Published Contents': 'sum',
                }).round(2)
                summary.to_excel(writer, sheet_name='Region Summary')
            
            logger.info(f"Excel report exported: {excel_path}")
            return str(excel_path)
        except Exception as e:
            logger.error(f"Failed to export Excel report: {e}")
            return None
    
    async def export_to_pdf(self, report_date: str, chart_paths: Dict[str, str]) -> Optional[str]:
        try:
            from fpdf import FPDF
            
            pdf = FPDF()
            pdf.add_page()
            pdf.set_font("Arial", "B", 16)
            pdf.cell(0, 10, f"Global Content Publishing Report - {report_date}", ln=True, align="C")
            pdf.ln(10)
            
            pdf.set_font("Arial", "B", 12)
            pdf.cell(0, 10, "Executive Summary", ln=True)
            pdf.set_font("Arial", "", 10)
            
            async with get_session() as session:
                result = await session.execute(
                    select(DailyMetric).where(DailyMetric.report_date == report_date)
                )
                metrics = list(result.scalars().all())
            
            if metrics:
                df = pd.DataFrame([{
                    "content_coverage": m.content_coverage,
                    "translation_timeliness": m.translation_timeliness_rate,
                    "compliance_pass_rate": m.compliance_pass_rate,
                    "complaint_rate": m.complaint_rate,
                    "approval_efficiency": m.approval_efficiency,
                    "total_contents": m.total_contents,
                    "published_contents": m.published_contents,
                    "complaint_count": m.complaint_count,
                } for m in metrics])
                
                pdf.cell(0, 8, f"Total Contents Processed: {df['total_contents'].sum()}", ln=True)
                pdf.cell(0, 8, f"Total Published: {df['published_contents'].sum()}", ln=True)
                pdf.cell(0, 8, f"Average Content Coverage: {df['content_coverage'].mean():.2f}%", ln=True)
                pdf.cell(0, 8, f"Average Compliance Pass Rate: {df['compliance_pass_rate'].mean():.2f}%", ln=True)
                pdf.cell(0, 8, f"Total Complaints: {df['complaint_count'].sum()}", ln=True)
                pdf.ln(10)
            
            for chart_name, chart_path in chart_paths.items():
                try:
                    pdf.add_page()
                    pdf.set_font("Arial", "B", 14)
                    pdf.cell(0, 10, f"{chart_name.replace('_', ' ').title()}", ln=True, align="C")
                    pdf.ln(5)
                    pdf.image(chart_path, x=10, w=190)
                except Exception as e:
                    logger.warning(f"Could not add chart {chart_name} to PDF: {e}")
            
            pdf_path = self.output_dir / f"daily_report_{report_date}.pdf"
            pdf.output(str(pdf_path))
            
            logger.info(f"PDF report exported: {pdf_path}")
            return str(pdf_path)
        except Exception as e:
            logger.error(f"Failed to export PDF report: {e}")
            return None
    
    async def generate_daily_report(self, report_date: Optional[str] = None) -> Dict:
        if report_date is None:
            report_date = utc_now().strftime("%Y-%m-%d")
        
        logger.info(f"Generating daily report for {report_date}")
        
        results = {
            "report_date": report_date,
            "metrics_generated": 0,
            "charts_generated": 0,
            "excel_exported": None,
            "pdf_exported": None,
        }
        
        metrics = await self.calculate_daily_metrics(report_date)
        results["metrics_generated"] = len(metrics)
        
        chart_paths = await self.generate_visualizations(report_date)
        results["charts_generated"] = len(chart_paths)
        
        if "excel" in self.report_config.formats:
            excel_path = await self.export_to_excel(report_date)
            results["excel_exported"] = excel_path
        
        if "pdf" in self.report_config.formats:
            pdf_path = await self.export_to_pdf(report_date, chart_paths)
            results["pdf_exported"] = pdf_path
        
        report_summary = {
            "report_date": report_date,
            "generated_at": utc_now().isoformat(),
            "metrics_summary": {
                "total_metrics": len(metrics),
            },
            "exports": results,
        }
        
        summary_path = self.output_dir / f"report_summary_{report_date}.json"
        save_json_file(report_summary, str(summary_path))
        
        logger.info(f"Daily report generation completed: {results}")
        return results
    
    async def run_reporting_cycle(self) -> Dict:
        logger.info("Starting daily reporting cycle")
        
        today = utc_now().strftime("%Y-%m-%d")
        results = await self.generate_daily_report(today)
        
        logger.info(f"Reporting cycle completed: {results}")
        return results
