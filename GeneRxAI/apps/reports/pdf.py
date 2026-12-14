"""ReportLab-powered PDF report builders for GeneRx AI.

ReportLab is imported lazily so the rest of the platform keeps working when the
optional dependency is unavailable: any attempt to build a PDF raises a clear
:class:`ImportError` describing the fix.
"""
from __future__ import annotations

import io
import json
import types
from xml.sax.saxutils import escape

from django.utils import timezone

#: Mandatory responsible-use statement appended to every generated report.
RESPONSIBLE_USE = (
    "GeneRx AI is a research prototype and not a medical device or a clinical "
    "decision-support system. Nothing in this report constitutes a diagnosis, "
    "prognosis, prescription or treatment recommendation, and it must not be "
    "relied upon for patient care. All outputs require review by qualified "
    "domain experts and confirmation against primary evidence before informing "
    "any research conclusion. Model scores are ranking signals used to "
    "prioritise candidates for further investigation; they are not calibrated "
    "probabilities of clinical effectiveness, safety, causality or benefit."
)

_TRUNCATE_ROWS = 25


def _reportlab() -> types.SimpleNamespace:
    """Import ReportLab lazily and expose the pieces the builders need."""
    try:
        from reportlab.graphics.shapes import Drawing, Line, Rect, String
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import (
            PageBreak,
            Paragraph,
            Preformatted,
            SimpleDocTemplate,
            Spacer,
            Table,
            TableStyle,
        )
    except ImportError as exc:  # pragma: no cover - dependency not installed
        raise ImportError(
            "ReportLab is required to build PDF reports. Install it with "
            "`pip install 'reportlab>=4.0'` (declared in requirements.txt)."
        ) from exc
    return types.SimpleNamespace(
        colors=colors,
        A4=A4,
        ParagraphStyle=ParagraphStyle,
        getSampleStyleSheet=getSampleStyleSheet,
        mm=mm,
        PageBreak=PageBreak,
        Paragraph=Paragraph,
        Preformatted=Preformatted,
        SimpleDocTemplate=SimpleDocTemplate,
        Spacer=Spacer,
        Table=Table,
        TableStyle=TableStyle,
        Drawing=Drawing,
        Rect=Rect,
        String=String,
        Line=Line,
    )


# --------------------------------------------------------------------------
# Small text/formatting helpers (all values are escaped before rendering)
# --------------------------------------------------------------------------
def _esc(value) -> str:
    if value is None:
        return ""
    return escape(str(value))


def _par_text(value) -> str:
    return _esc(value).replace("\n", "<br/>")


def _fmt_dt(value) -> str:
    if not value:
        return "—"
    try:
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.strftime("%Y-%m-%d %H:%M")
    except (AttributeError, ValueError):
        return str(value)


def _json_text(value) -> str:
    try:
        return json.dumps(value, indent=2, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _scalar_text(value, limit: int = 240) -> str:
    if value is None:
        return "—"
    if isinstance(value, (dict, list, tuple)):
        text = json.dumps(value, ensure_ascii=False, default=str)
    else:
        text = str(value)
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def _report_type_label(report_type, analysis) -> str:
    from apps.reports.models import GeneratedReport

    labels = dict(GeneratedReport.ReportType.choices)
    if report_type and report_type in labels:
        return labels[report_type]
    mapping = {
        "drug_repurposing": GeneratedReport.ReportType.DRUG_REPURPOSING,
        "pharmacogenomics": GeneratedReport.ReportType.PHARMACOGENOMICS,
        "interaction": GeneratedReport.ReportType.INTERACTION,
        "adverse_reaction": GeneratedReport.ReportType.ADVERSE_REACTION,
    }
    key = getattr(analysis, "analysis_type", None) if analysis is not None else None
    derived = mapping.get(key, GeneratedReport.ReportType.DRUG_REPURPOSING)
    return labels[derived]


def _analysis_type_display(analysis) -> str:
    try:
        return analysis.get_analysis_type_display()
    except Exception:  # pragma: no cover - defensive
        return getattr(analysis, "analysis_type", "—") or "—"


def _display_name(user) -> str:
    return getattr(user, "display_name", None) or getattr(user, "username", None) or "Unknown user"


def _role_display(user) -> str:
    try:
        return user.get_role_display()
    except Exception:  # pragma: no cover - defensive
        return getattr(user, "role", "") or "—"


# --------------------------------------------------------------------------
# Styles and flowable factories
# --------------------------------------------------------------------------
def _styles(rl) -> dict:
    base = rl.getSampleStyleSheet()
    C = rl.colors
    return {
        "ReportTitle": rl.ParagraphStyle(
            "ReportTitle",
            parent=base["Title"],
            fontName="Helvetica-Bold",
            fontSize=20,
            leading=24,
            spaceAfter=8,
            textColor=C.HexColor("#0b1220"),
        ),
        "SectionHeading": rl.ParagraphStyle(
            "SectionHeading",
            parent=base["Heading2"],
            fontName="Helvetica-Bold",
            fontSize=13,
            leading=16,
            spaceBefore=16,
            spaceAfter=6,
            textColor=C.HexColor("#0f766e"),
        ),
        "SubHeading": rl.ParagraphStyle(
            "SubHeading",
            parent=base["Heading3"],
            fontName="Helvetica-Bold",
            fontSize=10.5,
            leading=13,
            spaceBefore=10,
            spaceAfter=4,
            textColor=C.HexColor("#0b1220"),
        ),
        "Body": rl.ParagraphStyle(
            "Body",
            parent=base["BodyText"],
            fontSize=9.5,
            leading=13.5,
            spaceAfter=6,
            textColor=C.HexColor("#1e293b"),
        ),
        "Small": rl.ParagraphStyle(
            "Small",
            parent=base["BodyText"],
            fontSize=8,
            leading=11,
            spaceAfter=3,
            textColor=C.HexColor("#475569"),
        ),
        "Cell": rl.ParagraphStyle(
            "Cell",
            parent=base["BodyText"],
            fontSize=8,
            leading=10.5,
            spaceAfter=0,
            textColor=C.HexColor("#0f172a"),
        ),
        "CellHead": rl.ParagraphStyle(
            "CellHead",
            parent=base["BodyText"],
            fontName="Helvetica-Bold",
            fontSize=8,
            leading=10.5,
            spaceAfter=0,
            textColor=C.white,
        ),
        "Code": rl.ParagraphStyle(
            "Code",
            parent=base["Code"],
            fontName="Courier",
            fontSize=7.5,
            leading=9.5,
            textColor=C.HexColor("#0f172a"),
        ),
        "BannerTitle": rl.ParagraphStyle(
            "BannerTitle",
            parent=base["Title"],
            fontName="Helvetica-Bold",
            fontSize=18,
            leading=22,
            spaceAfter=0,
            textColor=C.white,
        ),
        "BannerSub": rl.ParagraphStyle(
            "BannerSub",
            parent=base["BodyText"],
            fontSize=9,
            leading=12,
            spaceAfter=0,
            textColor=C.HexColor("#ccfbf1"),
        ),
        "CardTitle": rl.ParagraphStyle(
            "CardTitle",
            parent=base["Heading3"],
            fontName="Helvetica-Bold",
            fontSize=11,
            leading=14,
            spaceAfter=0,
            textColor=C.white,
        ),
    }


def _meta_table(rl, styles, rows):
    data = [
        [
            rl.Paragraph(_esc(key), styles["Small"]),
            rl.Paragraph(_par_text(value), styles["Body"]),
        ]
        for key, value in rows
    ]
    table = rl.Table(data, colWidths=[42 * rl.mm, 118 * rl.mm], hAlign="LEFT")
    table.setStyle(
        rl.TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LINEBELOW", (0, 0), (-1, -2), 0.3, rl.colors.HexColor("#e2e8f0")),
            ]
        )
    )
    return table


def _data_table(rl, styles, headers, rows, col_widths=None):
    data = [[rl.Paragraph(_esc(header), styles["CellHead"]) for header in headers]]
    for row in rows:
        data.append(
            [rl.Paragraph(_esc(_scalar_text(cell)), styles["Cell"]) for cell in row]
        )
    table = rl.Table(data, colWidths=col_widths, hAlign="LEFT", repeatRows=1)
    table.setStyle(
        rl.TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), rl.colors.HexColor("#0d9488")),
                ("GRID", (0, 0), (-1, -1), 0.4, rl.colors.HexColor("#cbd5e1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [rl.colors.white, rl.colors.HexColor("#f1f5f9")]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    return table


def _section(rl, styles, title):
    """A section heading rendered with a coloured rule underneath."""
    table = rl.Table(
        [[rl.Paragraph(_esc(title), styles["SectionHeading"])]],
        colWidths=[170 * rl.mm],
        hAlign="LEFT",
    )
    table.setStyle(
        rl.TableStyle(
            [
                ("LINEBELOW", (0, 0), (-1, -1), 1.2, rl.colors.HexColor("#0d9488")),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return table


def _comparison_table(rl, styles, headers, rows, col_widths=None):
    """A data table that tints the two value columns when the values differ."""
    data = [[rl.Paragraph(_esc(header), styles["CellHead"]) for header in headers]]
    for label, value_a, value_b in rows:
        data.append(
            [
                rl.Paragraph(_esc(_scalar_text(label)), styles["Cell"]),
                rl.Paragraph(_esc(_scalar_text(value_a)), styles["Cell"]),
                rl.Paragraph(_esc(_scalar_text(value_b)), styles["Cell"]),
            ]
        )
    table = rl.Table(data, colWidths=col_widths, hAlign="LEFT", repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), rl.colors.HexColor("#0d9488")),
        ("GRID", (0, 0), (-1, -1), 0.4, rl.colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]
    for index, (_, value_a, value_b) in enumerate(rows, start=1):
        same = _scalar_text(value_a) == _scalar_text(value_b)
        shade = "#f1f5f9" if index % 2 else "#ffffff"
        style.append(("BACKGROUND", (0, index), (0, index), rl.colors.HexColor(shade)))
        diff_shade = "#fef9c3" if not same else shade
        style.append(("BACKGROUND", (1, index), (2, index), rl.colors.HexColor(diff_shade)))
    table.setStyle(rl.TableStyle(style))
    return table


def _grouped_bar_chart(rl, labels, series, *, width=None):
    """A compact horizontal grouped bar chart drawn as vector shapes.

    ``series`` is a list of ``{"label": str, "data": [numbers], "colour": "#hex"}``.
    Returns ``None`` when there is nothing to plot so callers can fall back to text.
    """
    if width is None:
        width = 170 * rl.mm
    labels = list(labels or [])
    series = [s for s in (series or []) if s.get("data")]
    if not labels or not series:
        return None
    max_value = max((value or 0) for s in series for value in s["data"])
    if max_value <= 0:
        return None

    label_width = 118
    chart_width = width - label_width - 46
    row_height = 8 + 8 * len(series)
    height = max(64, len(labels) * row_height + 26)
    drawing = rl.Drawing(width, height)

    palette = [rl.colors.HexColor(s.get("colour") or "#0d9488") for s in series]

    # Legend
    legend_x = label_width
    for index, entry in enumerate(series):
        colour = palette[index]
        drawing.add(rl.Rect(legend_x, height - 15, 7, 7, fillColor=colour, strokeColor=None))
        drawing.add(
            rl.String(
                legend_x + 10,
                height - 14,
                str(entry.get("label", ""))[:34],
                fontName="Helvetica",
                fontSize=7.5,
                fillColor=rl.colors.HexColor("#334155"),
            )
        )
        legend_x += 150

    grid_colour = rl.colors.HexColor("#e2e8f0")
    for step in range(0, 5):
        x = label_width + (chart_width * step / 4)
        drawing.add(rl.Line(x, 8, x, height - 20, strokeColor=grid_colour, strokeWidth=0.4))

    baseline = height - 22
    for label_index, label in enumerate(labels):
        y_top = baseline - label_index * row_height
        drawing.add(
            rl.String(
                0,
                y_top + 2,
                str(label)[:30],
                fontName="Helvetica",
                fontSize=7.5,
                fillColor=rl.colors.HexColor("#334155"),
            )
        )
        for series_index, entry in enumerate(series):
            value = entry["data"][label_index] if label_index < len(entry["data"]) else 0
            value = value or 0
            bar_width = (value / max_value) * chart_width
            bar_y = y_top - 2 - series_index * 8
            drawing.add(
                rl.Rect(
                    label_width,
                    bar_y,
                    max(bar_width, 0.6),
                    6,
                    fillColor=palette[series_index],
                    strokeColor=None,
                )
            )
            drawing.add(
                rl.String(
                    label_width + bar_width + 3,
                    bar_y + 1,
                    f"{value:g}" if isinstance(value, float) else str(value),
                    fontName="Helvetica",
                    fontSize=6.5,
                    fillColor=rl.colors.HexColor("#64748b"),
                )
            )
    return drawing


def _page_decorator(rl):
    def decorate(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(rl.colors.HexColor("#64748b"))
        canvas.drawString(
            doc.leftMargin, 12 * rl.mm, "GeneRx AI — research prototype · not a medical device"
        )
        canvas.drawRightString(
            rl.A4[0] - doc.rightMargin, 12 * rl.mm, f"Page {doc.page}"
        )
        canvas.restoreState()

    return decorate


# --------------------------------------------------------------------------
# Section renderers
# --------------------------------------------------------------------------
def _render_results(rl, styles, story, output) -> None:
    if not output:
        story.append(
            rl.Paragraph("No results were recorded for this analysis.", styles["Body"])
        )
        return
    if not isinstance(output, dict):
        story.append(rl.Preformatted(_json_text(output), styles["Code"]))
        return

    scalar_rows: list[tuple[str, object]] = []
    rendered = False
    for key, value in output.items():
        label = str(key)
        if value is None:
            scalar_rows.append((label, "—"))
        elif isinstance(value, (str, int, float, bool)):
            scalar_rows.append((label, value))
        elif isinstance(value, dict):
            for sub_key, sub_val in value.items():
                if sub_val is None or isinstance(sub_val, (str, int, float, bool)):
                    scalar_rows.append((f"{label}.{sub_key}", "—" if sub_val is None else sub_val))
                else:
                    scalar_rows.append((f"{label}.{sub_key}", _scalar_text(sub_val)))
        elif isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            headers = list(dict.fromkeys(k for row in value for k in row.keys())) or ["value"]
            rows = [[row.get(header) for header in headers] for row in value[:_TRUNCATE_ROWS]]
            story.append(rl.Paragraph(_esc(label), styles["SubHeading"]))
            story.append(_data_table(rl, styles, [str(h) for h in headers], rows))
            if len(value) > _TRUNCATE_ROWS:
                story.append(
                    rl.Paragraph(
                        f"Showing the first {_TRUNCATE_ROWS} of {len(value)} rows. "
                        "The complete list remains in the stored analysis output.",
                        styles["Small"],
                    )
                )
            rendered = True
        else:
            scalar_rows.append((label, _scalar_text(value)))

    if scalar_rows:
        story.append(rl.Paragraph("Key results", styles["SubHeading"]))
        story.append(
            _data_table(
                rl,
                styles,
                ["Field", "Value"],
                scalar_rows,
                col_widths=[55 * rl.mm, 105 * rl.mm],
            )
        )
        rendered = True

    if not rendered:
        story.append(
            rl.Paragraph(
                "No tabular results were recorded for this analysis.", styles["Body"]
            )
        )


def _render_evidence(rl, styles, story, evidence) -> None:
    if not evidence:
        story.append(
            rl.Paragraph(
                "No evidence records were attached to this analysis.", styles["Body"]
            )
        )
        return
    if not isinstance(evidence, (list, tuple)):
        evidence = [evidence]

    for index, entry in enumerate(evidence, start=1):
        if isinstance(entry, dict):
            fields = {
                key: entry[key]
                for key in ("title", "source", "url", "snippet")
                if entry.get(key)
            }
            if not fields:
                story.append(rl.Preformatted(_json_text(entry), styles["Code"]))
                continue
            heading = fields.get("title") or f"Evidence {index}"
            story.append(rl.Paragraph(f"{index}. {_esc(heading)}", styles["Body"]))
            for name in ("source", "url", "snippet"):
                if fields.get(name):
                    story.append(
                        rl.Paragraph(
                            f"<b>{name.title()}:</b> {_par_text(fields[name])}",
                            styles["Small"],
                        )
                    )
        else:
            story.append(rl.Paragraph(f"{index}. {_par_text(entry)}", styles["Body"]))


def _render_explainability(rl, styles, story, analysis) -> None:
    if analysis.limitations:
        story.append(rl.Paragraph("Analysis limitations", styles["SubHeading"]))
        story.append(rl.Paragraph(_par_text(analysis.limitations), styles["Body"]))
    else:
        story.append(
            rl.Paragraph(
                "No analysis-specific limitations were recorded.", styles["Body"]
            )
        )

    version = getattr(analysis, "model_version", None)
    if version is not None:
        story.append(rl.Paragraph("Model notes", styles["SubHeading"]))
        if version.score_interpretation:
            story.append(
                rl.Paragraph(_par_text(version.score_interpretation), styles["Body"])
            )
        else:
            story.append(
                rl.Paragraph(
                    "No score-interpretation guidance was recorded for this model version.",
                    styles["Body"],
                )
            )
        if version.limitations:
            story.append(rl.Paragraph("<b>Model limitations:</b>", styles["Small"]))
            story.append(rl.Paragraph(_par_text(version.limitations), styles["Body"]))
    else:
        story.append(
            rl.Paragraph(
                "This analysis is not linked to a trained model version; results "
                "originate from an evidence lookup or a deterministic rule rather "
                "than a model score.",
                styles["Body"],
            )
        )


# --------------------------------------------------------------------------
# Public builders
# --------------------------------------------------------------------------
def build_analysis_report(analysis, user, *, report_type=None, buffer=None) -> bytes:
    """Build a PDF report for a saved :class:`AnalysisResult`.

    ``report_type`` is an optional :class:`GeneratedReport.ReportType` value; when
    omitted it is derived from the analysis type.  Returns the PDF bytes and, if
    ``buffer`` is supplied, writes into it as well.
    """
    rl = _reportlab()
    styles = _styles(rl)
    target = buffer if buffer is not None else io.BytesIO()

    story = []

    # (1) Title page section
    story.append(rl.Spacer(1, 20 * rl.mm))
    story.append(
        rl.Paragraph(_esc(analysis.title or "Analysis report"), styles["ReportTitle"])
    )
    story.append(rl.Paragraph("GeneRx AI — analysis report", styles["Small"]))
    story.append(rl.Spacer(1, 8 * rl.mm))
    story.append(
        _meta_table(
            rl,
            styles,
            [
                ("Report type", _report_type_label(report_type, analysis)),
                ("Generated", _fmt_dt(timezone.now())),
                ("Prepared for", _display_name(user)),
                ("Role", _role_display(user)),
                ("Analysis type", _analysis_type_display(analysis)),
                ("Analysis ID", str(getattr(analysis, "pk", "—"))),
            ],
        )
    )
    story.append(rl.Spacer(1, 10 * rl.mm))
    story.append(
        rl.Paragraph(
            "This document was generated automatically from a saved GeneRx AI "
            "analysis result and reproduces the stored data without modification.",
            styles["Small"],
        )
    )
    story.append(rl.PageBreak())

    # (2) Analysis summary
    story.append(_section(rl, styles, "1. Analysis summary"))
    version = getattr(analysis, "model_version", None)
    summary_rows = [
        ("Title", analysis.title or "—"),
        ("Analysis type", _analysis_type_display(analysis)),
        ("Method", analysis.method_note or "Not recorded"),
        ("Created", _fmt_dt(getattr(analysis, "created_at", None))),
    ]
    if version is not None:
        summary_rows.append(("Model", getattr(getattr(version, "model", None), "name", None) or "—"))
        summary_rows.append(("Model version", version.version or "—"))
        summary_rows.append(("Algorithm", version.algorithm or "—"))
        summary_rows.append(("Model metrics", version.metric_summary))
    else:
        summary_rows.append(("Model", "No linked model version"))
    story.append(_meta_table(rl, styles, summary_rows))

    # (3) Input
    story.append(_section(rl, styles, "2. Input"))
    payload = getattr(analysis, "input_payload", None)
    if payload:
        story.append(rl.Preformatted(_json_text(payload), styles["Code"]))
    else:
        story.append(
            rl.Paragraph(
                "No input payload was recorded for this analysis.", styles["Body"]
            )
        )

    # (4) Results
    story.append(_section(rl, styles, "3. Results"))
    _render_results(rl, styles, story, getattr(analysis, "output", None))

    # (5) Evidence
    story.append(_section(rl, styles, "4. Evidence"))
    _render_evidence(rl, styles, story, getattr(analysis, "evidence", None))

    # (6) Explainability / model notes
    story.append(_section(rl, styles, "5. Explainability / model notes"))
    _render_explainability(rl, styles, story, analysis)

    # (7) Limitations & responsible-use statement
    story.append(_section(rl, styles, "6. Limitations & responsible-use statement"))
    story.append(rl.Paragraph(_esc(RESPONSIBLE_USE), styles["Body"]))

    doc = rl.SimpleDocTemplate(
        target,
        pagesize=rl.A4,
        leftMargin=20 * rl.mm,
        rightMargin=20 * rl.mm,
        topMargin=18 * rl.mm,
        bottomMargin=20 * rl.mm,
        title=(analysis.title or "GeneRx AI report")[:120],
        author="GeneRx AI",
    )
    decorate = _page_decorator(rl)
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return target.getvalue()


def build_menu_report(user, reports, *, title=None, buffer=None) -> bytes:
    """Build a lightweight PDF listing a set of generated reports.

    Returns the PDF bytes and, if ``buffer`` is supplied, writes into it as well.
    """
    rl = _reportlab()
    styles = _styles(rl)
    target = buffer if buffer is not None else io.BytesIO()
    reports = list(reports or [])

    story = [
        rl.Paragraph(
            _esc(title or "GeneRx AI — report menu"), styles["ReportTitle"]
        ),
        rl.Paragraph(f"Prepared for {_esc(_display_name(user))}", styles["Small"]),
        rl.Paragraph(f"Generated {_esc(_fmt_dt(timezone.now()))}", styles["Small"]),
        rl.Spacer(1, 8 * rl.mm),
    ]
    if reports:
        rows = [
            [
                getattr(report, "title", "—"),
                _report_type_label(getattr(report, "report_type", None), None),
                getattr(report, "status", "—"),
                _fmt_dt(getattr(report, "created_at", None)),
            ]
            for report in reports
        ]
        story.append(
            _data_table(rl, styles, ["Report", "Type", "Status", "Created"], rows)
        )
    else:
        story.append(
            rl.Paragraph("No reports are available to list.", styles["Body"])
        )

    story.append(_section(rl, styles, "Limitations & responsible-use statement"))
    story.append(rl.Paragraph(_esc(RESPONSIBLE_USE), styles["Body"]))

    doc = rl.SimpleDocTemplate(
        target,
        pagesize=rl.A4,
        leftMargin=20 * rl.mm,
        rightMargin=20 * rl.mm,
        topMargin=18 * rl.mm,
        bottomMargin=20 * rl.mm,
        title="GeneRx AI report menu",
        author="GeneRx AI",
    )
    decorate = _page_decorator(rl)
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return target.getvalue()


# --------------------------------------------------------------------------
# Shared block helpers for the per-module builders
# --------------------------------------------------------------------------
def _title_page(rl, styles, story, *, heading, subtitle, meta_rows, note) -> None:
    story.append(rl.Spacer(1, 6 * rl.mm))
    banner = rl.Table(
        [
            [rl.Paragraph(_esc(heading), styles["BannerTitle"])],
            [rl.Paragraph(_esc(subtitle), styles["BannerSub"])],
        ],
        colWidths=[170 * rl.mm],
        hAlign="LEFT",
    )
    banner.setStyle(
        rl.TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), rl.colors.HexColor("#0f766e")),
                ("LEFTPADDING", (0, 0), (-1, -1), 14),
                ("RIGHTPADDING", (0, 0), (-1, -1), 14),
                ("TOPPADDING", (0, 0), (0, 0), 14),
                ("BOTTOMPADDING", (0, 0), (0, 0), 2),
                ("TOPPADDING", (0, 1), (0, 1), 0),
                ("BOTTOMPADDING", (0, 1), (0, 1), 14),
            ]
        )
    )
    story.append(banner)
    story.append(rl.Spacer(1, 8 * rl.mm))
    story.append(_meta_table(rl, styles, meta_rows))
    story.append(rl.Spacer(1, 8 * rl.mm))
    story.append(rl.Paragraph(_esc(note), styles["Small"]))
    story.append(rl.PageBreak())


def _responsible_use_section(rl, styles, story, number: int) -> None:
    story.append(_section(rl, styles, f"{number}. Limitations & responsible-use statement"))
    story.append(rl.Paragraph(_esc(RESPONSIBLE_USE), styles["Body"]))


def _bullet_list(rl, styles, story, items, empty_message) -> None:
    items = [item for item in (items or []) if item]
    if items:
        for item in items:
            story.append(rl.Paragraph(f"• {_par_text(item)}", styles["Body"]))
    else:
        story.append(rl.Paragraph(_esc(empty_message), styles["Body"]))


def _build_doc(rl, styles, target, story, title: str) -> bytes:
    doc = rl.SimpleDocTemplate(
        target,
        pagesize=rl.A4,
        leftMargin=20 * rl.mm,
        rightMargin=20 * rl.mm,
        topMargin=18 * rl.mm,
        bottomMargin=20 * rl.mm,
        title=(title or "GeneRx AI report")[:120],
        author="GeneRx AI",
    )
    decorate = _page_decorator(rl)
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return target.getvalue()


# --------------------------------------------------------------------------
# Pharmacogenomics report
# --------------------------------------------------------------------------
def build_pharmacogenomics_report(analysis, user, *, buffer=None) -> bytes:
    """Build a PDF report for a saved :class:`PharmacogenomicAnalysis`."""
    rl = _reportlab()
    styles = _styles(rl)
    target = buffer if buffer is not None else io.BytesIO()
    story = []

    profile = getattr(analysis, "profile", None)
    drug_label = analysis.drug_name_input or getattr(getattr(analysis, "drug", None), "name", "") or "untitled"

    _title_page(
        rl,
        styles,
        story,
        heading="Pharmacogenomic analysis report",
        subtitle="GeneRx AI — pharmacogenomics module",
        meta_rows=[
            ("Report type", "Pharmacogenomics analysis report"),
            ("Drug", drug_label),
            ("Genetic profile", getattr(profile, "name", "—")),
            ("Generated", _fmt_dt(timezone.now())),
            ("Prepared for", _display_name(user)),
            ("Role", _role_display(user)),
            ("Analysis ID", str(getattr(analysis, "pk", "—"))),
        ],
        note=(
            "This document was generated automatically from a stored pharmacogenomic analysis and "
            "reproduces the recorded findings, guidance and provenance without modification."
        ),
    )

    story.append(_section(rl, styles, "1. Analysis summary"))
    try:
        status_display = profile.get_status_display() if profile else "—"
    except Exception:  # pragma: no cover - defensive
        status_display = "—"
    story.append(
        _meta_table(
            rl,
            styles,
            [
                ("Drug input", analysis.drug_name_input or "—"),
                ("Linked drug record", getattr(getattr(analysis, "drug", None), "name", None) or "—"),
                ("Genetic profile", getattr(profile, "name", "—")),
                ("Profile status", status_display),
                ("Genes analysed", ", ".join(analysis.genes_analysed or []) or "—"),
                ("Method", analysis.method_note or "Not recorded"),
                ("Coverage", analysis.coverage_note or "—"),
                ("Created", _fmt_dt(getattr(analysis, "created_at", None))),
                ("Summary", analysis.summary or "—"),
            ],
        )
    )

    findings = analysis.findings or []

    story.append(_section(rl, styles, "2. Findings"))
    if findings:
        rows = [
            [
                finding.get("gene", "—"),
                finding.get("status", "—"),
                "Yes" if finding.get("drug_specific") else "No",
                finding.get("phenotype") or "—",
                finding.get("activity_score") if finding.get("activity_score") is not None else "—",
                finding.get("diplotype")
                or ", ".join(finding.get("diplotype_candidates") or [])
                or "—",
            ]
            for finding in findings
        ]
        story.append(
            _data_table(
                rl,
                styles,
                ["Gene", "Status", "Drug-specific", "Phenotype", "Activity score", "Diplotype"],
                rows,
            )
        )
    else:
        story.append(
            rl.Paragraph("No gene-level findings were recorded for this analysis.", styles["Body"])
        )

    story.append(_section(rl, styles, "3. Published guidance"))
    guidance = []
    for finding in findings:
        for item in finding.get("guidance") or []:
            guidance.append(
                {
                    "gene": finding.get("gene", "—"),
                    "level": item.get("evidence_level") or "—",
                    "source": item.get("source") or "—",
                    "recommendation": item.get("recommendation") or "—",
                    "implication": item.get("implication") or "",
                }
            )
    if guidance:
        for index, item in enumerate(guidance[:40], start=1):
            story.append(
                rl.Paragraph(
                    f"{index}. {_esc(item['gene'])} · Level {_esc(item['level'])} · {_esc(item['source'])}",
                    styles["SubHeading"],
                )
            )
            story.append(
                rl.Paragraph(
                    f"<b>Recommendation:</b> {_par_text(item['recommendation'])}", styles["Body"]
                )
            )
            if item["implication"]:
                story.append(
                    rl.Paragraph(f"<b>Implication:</b> {_par_text(item['implication'])}", styles["Small"])
                )
        if len(guidance) > 40:
            story.append(
                rl.Paragraph(f"Showing the first 40 of {len(guidance)} guidance rows.", styles["Small"])
            )
    else:
        story.append(
            rl.Paragraph("No published guidance rows matched this analysis.", styles["Body"])
        )

    story.append(_section(rl, styles, "4. Evidence records"))
    _render_evidence(rl, styles, story, analysis.evidence)

    story.append(_section(rl, styles, "5. Secondary model signal"))
    model_signal = next(
        (
            entry
            for entry in (analysis.evidence or [])
            if isinstance(entry, dict) and entry.get("kind") == "model_signal"
        ),
        None,
    )
    if model_signal:
        story.append(
            _meta_table(
                rl,
                styles,
                [
                    (
                        "Model",
                        f"{model_signal.get('model_name', '—')} v{model_signal.get('model_version', '—')}",
                    ),
                    ("Algorithm", model_signal.get("algorithm") or "—"),
                    ("Metrics", model_signal.get("metric_summary") or "—"),
                ],
            )
        )
        if model_signal.get("snippet"):
            story.append(rl.Paragraph(_par_text(model_signal["snippet"]), styles["Small"]))
    else:
        story.append(
            rl.Paragraph(
                "No model signal was attached to this analysis; findings come from published "
                "guidance only.",
                styles["Body"],
            )
        )

    story.append(_section(rl, styles, "6. Warnings & data-quality caveats"))
    _bullet_list(
        rl, styles, story, analysis.warnings, "No warnings were recorded for this analysis."
    )

    _responsible_use_section(rl, styles, story, 7)
    return _build_doc(rl, styles, target, story, f"PGx report — {drug_label}")


# --------------------------------------------------------------------------
# Drug-interaction report
# --------------------------------------------------------------------------
def build_interaction_report(result, user, *, raw_input="", buffer=None) -> bytes:
    """Build a PDF report from an :func:`check_interactions` payload."""
    rl = _reportlab()
    styles = _styles(rl)
    target = buffer if buffer is not None else io.BytesIO()
    story = []

    result = result or {}
    resolved = result.get("resolved") or []
    counts = result.get("counts") or {}
    pairs = result.get("pairs") or []
    drug_names = ", ".join(d.get("name", "—") for d in resolved) or "—"
    title = f"Interaction report — {', '.join(d.get('name', '') for d in resolved[:4]) or 'no drugs'}"

    _title_page(
        rl,
        styles,
        story,
        heading="Drug interaction report",
        subtitle="GeneRx AI — drug interactions module",
        meta_rows=[
            ("Report type", "Drug interaction report"),
            ("Drugs checked", drug_names),
            ("Generated", _fmt_dt(timezone.now())),
            ("Prepared for", _display_name(user)),
            ("Role", _role_display(user)),
            ("Resolved drugs", str(len(resolved))),
            ("Pairs checked", str(counts.get("total_pairs", len(pairs)))),
            ("Documented pairs", str(counts.get("documented_pairs", 0))),
        ],
        note=(
            "Severity in this report is reproduced only from documented interaction records. Where no "
            "documentation exists, an optional model signal estimates documentation likelihood and is "
            "never a severity."
        ),
    )

    story.append(_section(rl, styles, "1. Input"))
    story.append(
        _meta_table(
            rl,
            styles,
            [
                ("Resolved drugs", drug_names),
                ("Unresolved input", ", ".join(result.get("unresolved") or []) or "—"),
                ("Raw input", raw_input or "—"),
                ("Method", result.get("method_note") or "—"),
            ],
        )
    )

    story.append(_section(rl, styles, "2. Summary"))
    story.append(
        _meta_table(
            rl,
            styles,
            [
                ("Total pairs", str(counts.get("total_pairs", 0))),
                ("Documented pairs", str(counts.get("documented_pairs", 0))),
                ("Undocumented pairs", str(counts.get("undocumented_pairs", 0))),
            ],
        )
    )

    story.append(_section(rl, styles, "3. Pair results"))
    if pairs:
        rows = [
            [
                pair.get("drug_a", {}).get("name", "—"),
                pair.get("drug_b", {}).get("name", "—"),
                pair.get("severity_max_display") or "No documented severity",
                "Yes" if pair.get("has_documented") else "No",
                len(pair.get("documented") or []),
            ]
            for pair in pairs
        ]
        story.append(
            _data_table(
                rl, styles, ["Drug A", "Drug B", "Max documented severity", "Documented", "Rows"], rows
            )
        )
    else:
        story.append(rl.Paragraph("No drug pairs were produced.", styles["Body"]))

    story.append(_section(rl, styles, "4. Documented interaction detail"))
    documented_any = False
    for pair in pairs:
        for row in pair.get("documented") or []:
            documented_any = True
            story.append(
                rl.Paragraph(
                    f"{_esc(pair.get('drug_a', {}).get('name', '—'))} + "
                    f"{_esc(pair.get('drug_b', {}).get('name', '—'))} — "
                    f"{_esc(row.get('severity_display') or 'severity not stated')}",
                    styles["SubHeading"],
                )
            )
            if row.get("mechanism"):
                story.append(
                    rl.Paragraph(f"<b>Mechanism:</b> {_par_text(row['mechanism'])}", styles["Small"])
                )
            if row.get("description"):
                story.append(
                    rl.Paragraph(f"<b>Description:</b> {_par_text(row['description'])}", styles["Small"])
                )
            if row.get("management"):
                story.append(
                    rl.Paragraph(f"<b>Management:</b> {_par_text(row['management'])}", styles["Small"])
                )
            provenance = " · ".join(
                str(value)
                for value in (row.get("source_type_display"), row.get("evidence_level"), row.get("source"))
                if value
            )
            if provenance:
                story.append(rl.Paragraph(provenance, styles["Small"]))
    if not documented_any:
        story.append(
            rl.Paragraph(
                "No documented interaction records were found for the supplied drugs.", styles["Body"]
            )
        )

    story.append(_section(rl, styles, "5. Model signals (documentation likelihood, not severity)"))
    signal_any = False
    for pair in pairs:
        signal = pair.get("model_signal")
        if not signal:
            continue
        signal_any = True
        story.append(
            rl.Paragraph(
                f"{_esc(pair.get('drug_a', {}).get('name', '—'))} + "
                f"{_esc(pair.get('drug_b', {}).get('name', '—'))}",
                styles["SubHeading"],
            )
        )
        story.append(
            _meta_table(
                rl,
                styles,
                [
                    ("Estimated documentation likelihood", signal.get("probability")),
                    ("Shared targets", signal.get("shared_target_count")),
                    ("Shared categories", signal.get("shared_category_count")),
                    ("Model", f"v{signal.get('version', '—')} ({signal.get('algorithm', '—')})"),
                ],
            )
        )
    if not signal_any:
        story.append(
            rl.Paragraph(
                "No model signals were available for the checked pairs (either documentation exists "
                "or no interaction model is registered).",
                styles["Body"],
            )
        )

    story.append(_section(rl, styles, "6. Warnings"))
    _bullet_list(rl, styles, story, result.get("warnings"), "No warnings were recorded.")

    _responsible_use_section(rl, styles, story, 7)
    return _build_doc(rl, styles, target, story, title)


# --------------------------------------------------------------------------
# Adverse-reaction report
# --------------------------------------------------------------------------
def build_adverse_reaction_report(payload, user, *, buffer=None) -> bytes:
    """Build a PDF report from an :func:`analyse_drug` payload."""
    rl = _reportlab()
    styles = _styles(rl)
    target = buffer if buffer is not None else io.BytesIO()
    story = []

    payload = payload or {}
    drug = payload.get("drug") or {}
    summary = payload.get("summary") or {}
    reactions = payload.get("reactions") or []
    drug_name = drug.get("name") or "unknown drug"

    _title_page(
        rl,
        styles,
        story,
        heading="Adverse drug reaction report",
        subtitle="GeneRx AI — pharmacovigilance module",
        meta_rows=[
            ("Report type", "Adverse drug reaction report"),
            ("Drug", drug_name),
            ("Generated", _fmt_dt(timezone.now())),
            ("Prepared for", _display_name(user)),
            ("Role", _role_display(user)),
            ("Reaction terms", str(summary.get("total_reactions", 0))),
            ("Signal reactions", str(summary.get("signal_count", 0))),
            ("Total reports", str(summary.get("total_reports", 0))),
        ],
        note=(
            "Counts in this report are numbers of spontaneous reports, not incidence or patient risk. "
            "PRR / ROR describe reporting disproportionality and never establish causation."
        ),
    )

    story.append(_section(rl, styles, "1. Summary"))
    story.append(
        _meta_table(
            rl,
            styles,
            [
                ("Drug", drug_name),
                ("Generic name", drug.get("generic_name") or "—"),
                ("Drug type", drug.get("drug_type_display") or "—"),
                ("Approved", "Yes" if drug.get("is_approved") else "No"),
                ("Total reaction terms", str(summary.get("total_reactions", 0))),
                ("Signal reaction terms", str(summary.get("signal_count", 0))),
                ("Total reports", str(summary.get("total_reports", 0))),
                ("Max PRR", summary.get("max_prr")),
                ("Max ROR", summary.get("max_ror")),
                ("Max reporting frequency (%)", summary.get("max_frequency")),
                ("Method", payload.get("method_note") or "—"),
            ],
        )
    )

    story.append(_section(rl, styles, "2. Reports by reaction category"))
    top_categories = summary.get("top_categories") or []
    if top_categories:
        story.append(
            _data_table(
                rl,
                styles,
                ["Category", "Terms", "Reports", "Signals"],
                [
                    [item.get("label", "—"), item.get("count", 0), item.get("report_count", 0), item.get("signal_count", 0)]
                    for item in top_categories
                ],
            )
        )
    else:
        story.append(rl.Paragraph("No reaction records are available for this drug.", styles["Body"]))

    story.append(_section(rl, styles, "3. Reaction records"))
    if reactions:
        rows = [
            [
                row.get("reaction_term", "—"),
                row.get("reaction_category_display", "—"),
                row.get("report_count", 0),
                row.get("serious_count", 0),
                row.get("frequency") if row.get("frequency") is not None else "—",
                row.get("prr") if row.get("prr") is not None else "—",
                row.get("ror") if row.get("ror") is not None else "—",
                "Yes" if row.get("is_signal") else "No",
            ]
            for row in reactions[:40]
        ]
        story.append(
            _data_table(
                rl,
                styles,
                ["Reaction term", "Category", "Reports", "Serious", "Freq %", "PRR", "ROR", "Signal"],
                rows,
            )
        )
        if len(reactions) > 40:
            story.append(
                rl.Paragraph(f"Showing the first 40 of {len(reactions)} reaction rows.", styles["Small"])
            )
    else:
        story.append(rl.Paragraph("No reaction records were imported for this drug.", styles["Body"]))

    story.append(_section(rl, styles, "4. Model signal"))
    model_signal = payload.get("model_signal")
    if model_signal:
        story.append(
            _meta_table(
                rl,
                styles,
                [
                    ("Label", model_signal.get("label") or "—"),
                    ("Max probability", model_signal.get("max_probability")),
                    ("Model", f"v{model_signal.get('version', '—')} ({model_signal.get('algorithm', '—')})"),
                ],
            )
        )
    else:
        story.append(
            rl.Paragraph(
                "No model signal was produced for this drug (no model registered or no records).",
                styles["Body"],
            )
        )

    story.append(_section(rl, styles, "5. Warnings"))
    _bullet_list(rl, styles, story, payload.get("warnings"), "No warnings were recorded.")

    _responsible_use_section(rl, styles, story, 6)
    return _build_doc(rl, styles, target, story, f"Adverse reaction report — {drug_name}")


# --------------------------------------------------------------------------
# Drug comparison report
# --------------------------------------------------------------------------
def build_drug_comparison_report(drug_a, drug_b, comparison, user, *, buffer=None) -> bytes:
    """Build a PDF report comparing two drug records, field by field."""
    rl = _reportlab()
    styles = _styles(rl)
    target = buffer if buffer is not None else io.BytesIO()
    story = []

    comparison = comparison or {}
    name_a = getattr(drug_a, "name", "—")
    name_b = getattr(drug_b, "name", "—")
    sub_a = getattr(drug_a, "generic_name", "") or drug_a.get_drug_type_display()
    sub_b = getattr(drug_b, "generic_name", "") or drug_b.get_drug_type_display()

    _title_page(
        rl,
        styles,
        story,
        heading="Drug comparison report",
        subtitle="GeneRx AI — drug comparison module",
        meta_rows=[
            ("Report type", "Drug comparison report"),
            ("Drug A", name_a),
            ("Drug B", name_b),
            ("Generated", _fmt_dt(timezone.now())),
            ("Prepared for", _display_name(user)),
            ("Role", _role_display(user)),
        ],
        note=(
            "Every value in this report is reproduced from the GeneRx AI database for the two selected "
            "compounds. Missing values are shown as an em dash; nothing is inferred or imputed."
        ),
    )

    # ---- 1. Comparison at a glance (header cards + bar chart) --------------
    story.append(_section(rl, styles, "1. Comparison at a glance"))

    headers = rl.Table(
        [
            [
                rl.Paragraph(_esc(name_a), styles["CardTitle"]),
                rl.Paragraph(_esc(name_b), styles["CardTitle"]),
            ],
            [
                rl.Paragraph(_esc(sub_a), styles["BannerSub"]),
                rl.Paragraph(_esc(sub_b), styles["BannerSub"]),
            ],
        ],
        colWidths=[85 * rl.mm, 85 * rl.mm],
        hAlign="LEFT",
    )
    headers.setStyle(
        rl.TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), rl.colors.HexColor("#0f766e")),
                ("BACKGROUND", (1, 0), (1, -1), rl.colors.HexColor("#4f46e5")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, 0), 8),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 2),
                ("TOPPADDING", (0, 1), (-1, 1), 0),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 8),
            ]
        )
    )
    story.append(headers)
    story.append(rl.Spacer(1, 6 * rl.mm))

    # ---- 2. Side-by-side properties ---------------------------------------
    story.append(_section(rl, styles, "2. Side-by-side properties"))
    rows = comparison.get("rows") or []
    if rows:
        story.append(
            _comparison_table(
                rl,
                styles,
                ["Field", name_a, name_b],
                [[label, value_a, value_b] for label, value_a, value_b in rows],
                col_widths=[48 * rl.mm, 61 * rl.mm, 61 * rl.mm],
            )
        )
        story.append(
            rl.Paragraph(
                "Rows shaded amber are fields whose recorded values differ between the two drugs.",
                styles["Small"],
            )
        )
    else:
        story.append(rl.Paragraph("No comparable fields were available.", styles["Body"]))

    # ---- 3. Protein targets ------------------------------------------------
    story.append(_section(rl, styles, "3. Protein targets"))
    story.append(
        _data_table(
            rl,
            styles,
            [f"{name_a} target", "Action", f"{name_b} target", "Action"],
            _pair_rows(
                [(t.get("gene", "—"), t.get("action", "—")) for t in (comparison.get("targets") or {}).get("a", [])],
                [(t.get("gene", "—"), t.get("action", "—")) for t in (comparison.get("targets") or {}).get("b", [])],
            ),
        )
    )

    # ---- 4. Documented interaction ----------------------------------------
    story.append(_section(rl, styles, "4. Documented interaction between the two drugs"))
    interactions = comparison.get("interactions") or []
    if interactions:
        for row in interactions:
            story.append(
                rl.Paragraph(
                    f"Documented severity: {_esc(row.get('severity_display') or 'not stated')}",
                    styles["SubHeading"],
                )
            )
            if row.get("mechanism"):
                story.append(rl.Paragraph(f"<b>Mechanism:</b> {_par_text(row['mechanism'])}", styles["Small"]))
            if row.get("description"):
                story.append(rl.Paragraph(f"<b>Description:</b> {_par_text(row['description'])}", styles["Small"]))
            if row.get("management"):
                story.append(rl.Paragraph(f"<b>Management:</b> {_par_text(row['management'])}", styles["Small"]))
            provenance = " · ".join(
                str(value) for value in (row.get("evidence_level"), row.get("source")) if value
            )
            if provenance:
                story.append(rl.Paragraph(provenance, styles["Small"]))
    else:
        story.append(
            rl.Paragraph(
                "No documented interaction record exists between these two drugs in the database.",
                styles["Body"],
            )
        )

    # ---- 5. Pharmacogenomic guidance --------------------------------------
    story.append(_section(rl, styles, "5. Pharmacogenomic guidance"))
    pgx = comparison.get("pgx") or {}
    pgx_rows = [
        [f"{name_a} — {row.get('gene', '—')}", row.get("drug_name", "—"), row.get("evidence_level", "—")]
        for row in pgx.get("a", [])
    ] + [
        [f"{name_b} — {row.get('gene', '—')}", row.get("drug_name", "—"), row.get("evidence_level", "—")]
        for row in pgx.get("b", [])
    ]
    if pgx_rows:
        story.append(_data_table(rl, styles, ["Drug · Gene", "Guideline drug", "Evidence level"], pgx_rows[:40]))
    else:
        story.append(rl.Paragraph("No pharmacogenomic guidance rows exist for either drug.", styles["Body"]))

    # ---- 6. Adverse-reaction summary --------------------------------------
    story.append(_section(rl, styles, "6. Adverse-reaction summary"))
    reactions = comparison.get("reactions") or {}
    merged: dict[str, dict] = {}
    for row in reactions.get("a", []):
        merged.setdefault(row.get("term", "—"), {"a": 0, "b": 0})["a"] = row.get("reports") or 0
    for row in reactions.get("b", []):
        merged.setdefault(row.get("term", "—"), {"a": 0, "b": 0})["b"] = row.get("reports") or 0
    ordered = sorted(merged.items(), key=lambda item: max(item[1]["a"], item[1]["b"]), reverse=True)[:8]

    reaction_chart = _grouped_bar_chart(
        rl,
        [term for term, _ in ordered],
        [
            {"label": name_a, "data": [values["a"] for _, values in ordered], "colour": "#0d9488"},
            {"label": name_b, "data": [values["b"] for _, values in ordered], "colour": "#4f46e5"},
        ],
    )
    if reaction_chart is not None:
        story.append(rl.Paragraph("Top reaction terms by report count", styles["SubHeading"]))
        story.append(reaction_chart)
        story.append(rl.Spacer(1, 4 * rl.mm))

    story.append(
        _data_table(
            rl,
            styles,
            [f"{name_a} reaction", "Reports", f"{name_b} reaction", "Reports"],
            _pair_rows(
                [(r.get("term", "—"), r.get("reports", 0)) for r in reactions.get("a", [])],
                [(r.get("term", "—"), r.get("reports", 0)) for r in reactions.get("b", [])],
            ),
        )
    )

    _responsible_use_section(rl, styles, story, 7)
    return _build_doc(rl, styles, target, story, f"Drug comparison — {name_a} vs {name_b}")


def _pair_rows(left: list[tuple], right: list[tuple]) -> list[list]:
    """Zip two column lists into rows, padding the shorter side with em dashes."""
    width = max(len(left), len(right))
    rows: list[list] = []
    for index in range(width):
        left_cells = list(left[index]) if index < len(left) else ["—"] * 2
        right_cells = list(right[index]) if index < len(right) else ["—"] * 2
        rows.append(left_cells + right_cells)
    if not rows:
        rows.append(["—", "—", "—", "—"])
    return rows
