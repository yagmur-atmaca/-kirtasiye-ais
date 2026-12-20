"""Phase D8 ReportExportService — Professional PDF (ReportLab), Excel (OpenPyXL), CSV & Print HTML Exporters.

Consumes the canonical D7 `ReportExportPayload` so PDF, Excel, CSV, Print Preview, and UI screens
share 100% identical Decimal-computed accounting figures.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import html
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Literal

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.core.formatting import format_currency, format_date
from akademi_ais.services.analytics_reporting_service import ReportExportPayload
from akademi_ais.services.audit_service import AuditService

_DANGEROUS_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_FONT_REGISTERED = False
_PDF_FONT_REG = "Helvetica"
_PDF_FONT_BOLD = "Helvetica-Bold"


def _ensure_unicode_pdf_fonts() -> tuple[str, str]:
    """Register Windows Unicode TrueType fonts (Segoe UI / Arial) so Turkish chars render cleanly in PDF."""
    global _FONT_REGISTERED, _PDF_FONT_REG, _PDF_FONT_BOLD
    if _FONT_REGISTERED:
        return _PDF_FONT_REG, _PDF_FONT_BOLD
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates = [
        ("AkademiSans", win_fonts / "segoeui.ttf", "AkademiSansBold", win_fonts / "segoeuib.ttf"),
        ("AkademiSans", win_fonts / "arial.ttf", "AkademiSansBold", win_fonts / "arialbd.ttf"),
        ("AkademiSans", win_fonts / "tahoma.ttf", "AkademiSansBold", win_fonts / "tahomabd.ttf"),
        ("AkademiSans", Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), "AkademiSansBold", Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")),
        ("AkademiSans", Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"), "AkademiSansBold", Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf")),
    ]
    for reg_name, reg_path, bold_name, bold_path in candidates:
        if reg_path.exists() and bold_path.exists():
            try:
                pdfmetrics.registerFont(TTFont(reg_name, str(reg_path)))
                pdfmetrics.registerFont(TTFont(bold_name, str(bold_path)))
                _PDF_FONT_REG, _PDF_FONT_BOLD = reg_name, bold_name
                break
            except Exception:
                continue
    _FONT_REGISTERED = True
    return _PDF_FONT_REG, _PDF_FONT_BOLD


def sanitize_spreadsheet_text(value: Any) -> str:
    """Defend Excel & CSV against formula injection (CSV/Excel Injection CWE-1236)."""
    s = "" if value is None else str(value)
    if s and s[0] in _DANGEROUS_FORMULA_PREFIXES:
        return f"'{s}"
    return s


@dataclass(frozen=True, slots=True)
class ExportResultDTO:
    format: Literal["PDF", "EXCEL", "CSV"]
    report_key: str
    output_path: Path
    size_bytes: int
    row_count: int


class ReportExportService:
    """Exports canonical `ReportExportPayload` objects to PDF, Excel, CSV, and Print HTML."""

    def __init__(self, session_factory: sessionmaker[Session] | None = None) -> None:
        self._audit = AuditService(session_factory) if session_factory is not None else None

    @staticmethod
    def suggest_filename(payload: ReportExportPayload, ext: str, lang: str = "tr") -> str:
        comp_slug = re.sub(r"[^A-Za-z0-9]+", "_", payload.company_name.split()[0]).strip("_") or "Akademi"
        rep_slug = re.sub(r"[^A-Za-z0-9]+", "_", payload.report_key).strip("_")
        return f"{comp_slug}_{rep_slug}_{payload.period_code}.{ext.lstrip('.')}"

    def _atomic_swap(self, temp_file: Path, target_path: Path) -> None:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(str(temp_file), str(target_path))

    def _log_export(self, payload: ReportExportPayload, fmt: str, target: Path, rows: int) -> None:
        if self._audit is None:
            return
        try:
            self._audit.log_event(
                company_id=payload.company_id,
                period_id=payload.period_id,
                action=f"EXPORT_{fmt}",
                entity_type="Report",
                entity_id=payload.report_key,
                summary=f"Exported {payload.report_key} ({fmt}, {rows} rows) to {target.name}.",
            )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # 1. PDF Export (ReportLab — A4 Portrait/Landscape, Unicode Turkish)
    # ------------------------------------------------------------------
    def export_pdf(
        self,
        payload: ReportExportPayload,
        output_path: Path,
        *,
        lang: str = "tr",
        orientation: Literal["portrait", "landscape"] = "portrait",
        is_open_period: bool = True,
    ) -> ExportResultDTO:
        font_reg, font_bold = _ensure_unicode_pdf_fonts()
        is_tr = lang == "tr"
        pagesize = landscape(A4) if orientation == "landscape" else A4

        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix="akademi_pdf_", suffix=".pdf", dir=str(output_path.parent))
        os.close(fd)
        tmp_path = Path(tmp_name)

        try:
            doc = SimpleDocTemplate(
                str(tmp_path),
                pagesize=pagesize,
                leftMargin=14 * mm,
                rightMargin=14 * mm,
                topMargin=16 * mm,
                bottomMargin=16 * mm,
                title=payload.title_tr if is_tr else payload.title_en,
                author=payload.student_author,
            )

            s_title = ParagraphStyle("T", fontName=font_bold, fontSize=14, leading=18, textColor=colors.HexColor("#14273F"))
            s_sub = ParagraphStyle("S", fontName=font_reg, fontSize=9, leading=12, textColor=colors.HexColor("#4B5563"))
            s_warn = ParagraphStyle("W", fontName=font_bold, fontSize=8, leading=11, textColor=colors.HexColor("#B45309"))
            s_sec = ParagraphStyle("H", fontName=font_bold, fontSize=10.5, leading=14, textColor=colors.HexColor("#1E3853"))
            s_cell = ParagraphStyle("C", fontName=font_reg, fontSize=8, leading=10, textColor=colors.HexColor("#172B43"))
            s_cell_r = ParagraphStyle("CR", fontName=font_reg, fontSize=8, leading=10, alignment=2, textColor=colors.HexColor("#172B43"))
            s_hdr = ParagraphStyle("CH", fontName=font_bold, fontSize=8, leading=10, textColor=colors.white)

            story: list[Any] = [
                Paragraph(html.escape(payload.title_tr if is_tr else payload.title_en), s_title),
                Paragraph(
                    html.escape(
                        f"{payload.company_name}  |  "
                        f"{'Dönem' if is_tr else 'Period'}: {payload.period_code}  |  "
                        f"{'Aşama' if is_tr else 'Stage'}: {payload.balance_stage}  |  "
                        f"{'Para Birimi' if is_tr else 'Currency'}: {payload.currency}  |  "
                        f"{payload.generated_at.strftime('%Y-%m-%d %H:%M')}"
                    ),
                    s_sub,
                ),
            ]
            if is_open_period:
                story.append(Spacer(1, 3 * mm))
                story.append(
                    Paragraph(
                        html.escape(
                            "Uyarı: Açık dönem simülasyon raporudur; kesinleşmiş dönem kapanış beyanı veya resmî e-Defter değildir."
                            if is_tr
                            else "Notice: Open-period simulation report; not a finalized statutory closing or official e-Ledger."
                        ),
                        s_warn,
                    )
                )
            story.append(Spacer(1, 4 * mm))

            # KPI Strip
            if payload.kpis:
                kpi_cells = []
                for k in payload.kpis:
                    lbl = k.label_tr if is_tr else k.label_en
                    val_str = format_currency(k.value, lang) if k.kind == "currency" and isinstance(k.value, Decimal) else str(k.value)
                    kpi_cells.append(Paragraph(f"<b>{html.escape(lbl)}</b><br/>{html.escape(val_str)}", s_cell))
                kt = Table([kpi_cells], colWidths=[doc.width / len(kpi_cells)] * len(kpi_cells))
                kt.setStyle(
                    TableStyle([
                        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F2F5F9")),
                        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                        ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                        ("TOPPADDING", (0, 0), (-1, -1), 5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                        ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ])
                )
                story.append(kt)
                story.append(Spacer(1, 5 * mm))

            total_rows = 0
            for tbl in payload.tables:
                story.append(Paragraph(html.escape(tbl.title_tr if is_tr else tbl.title_en), s_sec))
                story.append(Spacer(1, 2 * mm))
                hdr_row = [Paragraph(html.escape(c.title_tr if is_tr else c.title_en), s_hdr) for c in tbl.columns]
                data_rows = [hdr_row]
                for r in tbl.rows:
                    row_cells = []
                    for c in tbl.columns:
                        raw = r.get(c.key, "")
                        if c.kind == "currency" and isinstance(raw, Decimal):
                            txt = format_currency(raw, lang)
                        elif c.kind == "date" and isinstance(raw, (date, datetime)):
                            txt = format_date(raw, lang)
                        else:
                            txt = "" if raw is None else str(raw)
                        row_cells.append(Paragraph(html.escape(txt), s_cell_r if c.align == "right" else s_cell))
                    data_rows.append(row_cells)
                    total_rows += 1

                col_w = [doc.width / max(len(tbl.columns), 1)] * len(tbl.columns)
                rt = Table(data_rows, colWidths=col_w, repeatRows=1)
                rt.setStyle(
                    TableStyle([
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#14273F")),
                        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
                        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                        ("LEFTPADDING", (0, 0), (-1, -1), 4),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ])
                )
                story.append(rt)
                story.append(Spacer(1, 5 * mm))

            def _footer(canvas, doc_obj) -> None:
                canvas.saveState()
                canvas.setFont(font_reg, 7.5)
                canvas.setFillColor(colors.HexColor("#687C91"))
                canvas.drawString(14 * mm, 9 * mm, f"Akademi AIS Desktop v2.0 — {payload.student_author}")
                canvas.drawRightString(pagesize[0] - 14 * mm, 9 * mm, f"{'Sayfa' if is_tr else 'Page'} {doc_obj.page}")
                canvas.restoreState()

            doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
            self._atomic_swap(tmp_path, output_path)
            self._log_export(payload, "PDF", output_path, total_rows)
            return ExportResultDTO("PDF", payload.report_key, output_path, output_path.stat().st_size, total_rows)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    # ------------------------------------------------------------------
    # 2. Excel Export (OpenPyXL — Real Numeric Cells, Formula-Safe, Multi-Sheet)
    # ------------------------------------------------------------------
    def export_excel(
        self,
        payload: ReportExportPayload,
        output_path: Path,
        *,
        lang: str = "tr",
        is_open_period: bool = True,
    ) -> ExportResultDTO:
        is_tr = lang == "tr"
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix="akademi_xlsx_", suffix=".xlsx", dir=str(output_path.parent))
        os.close(fd)
        tmp_path = Path(tmp_name)

        try:
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Report"

            hdr_fill = PatternFill("solid", fgColor="14273F")
            hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
            title_font = Font(name="Calibri", size=13, bold=True, color="14273F")
            sub_font = Font(name="Calibri", size=9, italic=True, color="4B5563")
            thin = Side(style="thin", color="D1D5DB")
            cell_border = Border(left=thin, right=thin, top=thin, bottom=thin)

            ws["A1"] = sanitize_spreadsheet_text(payload.title_tr if is_tr else payload.title_en)
            ws["A1"].font = title_font
            ws["A2"] = sanitize_spreadsheet_text(
                f"{payload.company_name} | {payload.period_code} | Stage: {payload.balance_stage} | "
                f"{'OPEN SIMULATION' if is_open_period else 'CLOSED FINAL'}"
            )
            ws["A2"].font = sub_font

            cur_row = 4
            total_rows = 0
            for tbl in payload.tables:
                for c_idx, col in enumerate(tbl.columns, start=1):
                    cell = ws.cell(row=cur_row, column=c_idx, value=sanitize_spreadsheet_text(col.title_tr if is_tr else col.title_en))
                    cell.fill = hdr_fill
                    cell.font = hdr_font
                    cell.alignment = Alignment(horizontal="right" if col.align == "right" else "left", vertical="center")
                    cell.border = cell_border
                header_row_idx = cur_row
                cur_row += 1

                for r in tbl.rows:
                    for c_idx, col in enumerate(tbl.columns, start=1):
                        raw = r.get(col.key)
                        cell = ws.cell(row=cur_row, column=c_idx)
                        cell.border = cell_border
                        if col.kind == "currency" and isinstance(raw, Decimal):
                            cell.value = float(raw)  # Excel numeric storage boundary
                            cell.number_format = "#,##0.00"
                            cell.alignment = Alignment(horizontal="right")
                        elif col.kind == "quantity" and isinstance(raw, Decimal):
                            cell.value = float(raw)
                            cell.number_format = "#,##0.###"
                            cell.alignment = Alignment(horizontal="right")
                        elif col.kind == "int" and isinstance(raw, int):
                            cell.value = raw
                            cell.number_format = "#,##0"
                            cell.alignment = Alignment(horizontal="right")
                        elif col.kind == "date" and isinstance(raw, (date, datetime)):
                            cell.value = raw.date() if isinstance(raw, datetime) else raw
                            cell.number_format = "yyyy-mm-dd"
                        else:
                            cell.value = sanitize_spreadsheet_text(raw)
                            cell.number_format = "@"
                    cur_row += 1
                    total_rows += 1

                if tbl.columns:
                    last_col = get_column_letter(len(tbl.columns))
                    ws.auto_filter.ref = f"A{header_row_idx}:{last_col}{max(cur_row - 1, header_row_idx)}"
                ws.freeze_panes = f"A{header_row_idx + 1}"
                cur_row += 2

            # Auto-fit column widths
            for col_cells in ws.columns:
                max_len = max((len(str(c.value or "")) for c in col_cells), default=10)
                ws.column_dimensions[get_column_letter(col_cells[0].column)].width = min(max(max_len + 4, 12), 48)

            # Sheet 2: Summary (KPIs)
            ws_sum = wb.create_sheet("Summary")
            ws_sum.append(["KPI", "Value", "Kind"])
            for k in payload.kpis:
                val = float(k.value) if isinstance(k.value, Decimal) else sanitize_spreadsheet_text(k.value)
                ws_sum.append([sanitize_spreadsheet_text(k.label_tr if is_tr else k.label_en), val, k.kind])
                if isinstance(k.value, Decimal):
                    ws_sum.cell(row=ws_sum.max_row, column=2).number_format = "#,##0.00"

            # Sheet 3: Metadata
            ws_meta = wb.create_sheet("Metadata")
            meta_rows = [
                ("Contract Version", payload.contract_version),
                ("Report Key", payload.report_key),
                ("Company", payload.company_name),
                ("Period", payload.period_code),
                ("Balance Stage", payload.balance_stage),
                ("Period Mode", "OPEN_SIMULATION" if is_open_period else "CLOSED_FINAL"),
                ("Currency", payload.currency),
                ("Generated At", payload.generated_at.isoformat()),
                ("Author", payload.student_author),
            ]
            for mk, mv in meta_rows:
                ws_meta.append([mk, sanitize_spreadsheet_text(mv)])

            wb.save(str(tmp_path))
            wb.close()
            self._atomic_swap(tmp_path, output_path)
            self._log_export(payload, "EXCEL", output_path, total_rows)
            return ExportResultDTO("EXCEL", payload.report_key, output_path, output_path.stat().st_size, total_rows)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    # ------------------------------------------------------------------
    # 3. CSV Export (UTF-8 BOM, Formula-Injection Safe)
    # ------------------------------------------------------------------
    def export_csv(
        self,
        payload: ReportExportPayload,
        output_path: Path,
        *,
        lang: str = "tr",
    ) -> ExportResultDTO:
        is_tr = lang == "tr"
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix="akademi_csv_", suffix=".csv", dir=str(output_path.parent))
        os.close(fd)
        tmp_path = Path(tmp_name)

        try:
            total_rows = 0
            with tmp_path.open("w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                if payload.tables:
                    tbl = payload.tables[0]
                    writer.writerow([sanitize_spreadsheet_text(c.title_tr if is_tr else c.title_en) for c in tbl.columns])
                    for r in tbl.rows:
                        out = []
                        for c in tbl.columns:
                            raw = r.get(c.key)
                            if isinstance(raw, Decimal):
                                out.append(str(raw))
                            elif isinstance(raw, (date, datetime)):
                                out.append(raw.isoformat())
                            else:
                                out.append(sanitize_spreadsheet_text(raw))
                        writer.writerow(out)
                        total_rows += 1
            self._atomic_swap(tmp_path, output_path)
            self._log_export(payload, "CSV", output_path, total_rows)
            return ExportResultDTO("CSV", payload.report_key, output_path, output_path.stat().st_size, total_rows)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    # ------------------------------------------------------------------
    # 4. Print Preview HTML (QTextDocument + QPrintPreviewDialog)
    # ------------------------------------------------------------------
    def render_print_html(
        self,
        payload: ReportExportPayload,
        *,
        lang: str = "tr",
        is_open_period: bool = True,
    ) -> str:
        is_tr = lang == "tr"
        title = html.escape(payload.title_tr if is_tr else payload.title_en)
        parts = [
            "<html><head><style>"
            "body{font-family:'Segoe UI',Arial,sans-serif;font-size:10pt;color:#172B43;}"
            "h2{color:#14273F;margin-bottom:2px;} .meta{color:#687C91;font-size:9pt;margin-bottom:10px;}"
            "table{width:100%;border-collapse:collapse;margin-top:8px;}"
            "th{background:#14273F;color:#FFF;padding:5px;text-align:left;font-size:9pt;}"
            "td{border:1px solid #CBD5E1;padding:4px 6px;font-size:9pt;} .r{text-align:right;}"
            "</style></head><body>",
            f"<h2>{title}</h2>",
            f"<div class='meta'>{html.escape(payload.company_name)} | {payload.period_code} | Stage: {payload.balance_stage} | {payload.currency}</div>",
        ]
        if is_open_period:
            parts.append(
                f"<p style='color:#B45309;font-size:9pt;'><b>{'Açık dönem simülasyon çıktısı.' if is_tr else 'Open-period simulation output.'}</b></p>"
            )
        for tbl in payload.tables:
            parts.append(f"<h4>{html.escape(tbl.title_tr if is_tr else tbl.title_en)}</h4><table><thead><tr>")
            for c in tbl.columns:
                parts.append(f"<th>{html.escape(c.title_tr if is_tr else c.title_en)}</th>")
            parts.append("</tr></thead><tbody>")
            for r in tbl.rows:
                parts.append("<tr>")
                for c in tbl.columns:
                    raw = r.get(c.key, "")
                    if c.kind == "currency" and isinstance(raw, Decimal):
                        txt = format_currency(raw, lang)
                    elif c.kind == "date" and isinstance(raw, (date, datetime)):
                        txt = format_date(raw, lang)
                    else:
                        txt = "" if raw is None else str(raw)
                    cls = " class='r'" if c.align == "right" else ""
                    parts.append(f"<td{cls}>{html.escape(txt)}</td>")
                parts.append("</tr>")
            parts.append("</tbody></table>")
        parts.append("</body></html>")
        return "".join(parts)
