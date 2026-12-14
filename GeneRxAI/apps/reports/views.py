"""Report generation, preview and download views."""
from __future__ import annotations

import io
import logging
import zipfile

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.core.paginator import Paginator
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render

from apps.administration.models import AuditLog
from apps.ai_engine.models import AnalysisResult

from . import pdf
from .models import GeneratedReport

logger = logging.getLogger("generx.reports")

PAGE_SIZE = 25


def _can_access(report, user) -> bool:
    """Owners, or any user with the review capability, may read a report."""
    return report.user_id == user.pk or user.has_capability("review_analyses")


def _output_preview(output) -> list[tuple[str, str]]:
    """Flatten an analysis output dict for the HTML preview."""
    rows: list[tuple[str, str]] = []
    if not isinstance(output, dict):
        return rows
    for key, value in output.items():
        if isinstance(value, dict):
            summary = ", ".join(f"{k}: {v}" for k, v in list(value.items())[:6])
            rows.append((str(key), summary or "—"))
        elif isinstance(value, (list, tuple)):
            summary = ", ".join(str(item) for item in list(value)[:8])
            rows.append((str(key), summary or "—"))
        elif value is None:
            rows.append((str(key), "—"))
        else:
            rows.append((str(key), str(value)))
    return rows


@login_required
def report_list(request):
    user = request.user
    queryset = GeneratedReport.objects.filter(user=user).select_related(
        "analysis", "model_version", "project"
    )
    report_type = (request.GET.get("type") or "").strip()
    if report_type in GeneratedReport.ReportType.values:
        queryset = queryset.filter(report_type=report_type)

    paginator = Paginator(queryset, PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))

    context = {
        "page_obj": page_obj,
        "reports": page_obj.object_list,
        "report_types": GeneratedReport.ReportType.choices,
        "active_type": report_type,
        "total_count": paginator.count,
        "page_title": "Reports",
        "page_subtitle": "Generated PDF reports from your saved analyses",
    }
    return render(request, "reports/list.html", context)


@login_required
def report_generate(request):
    user = request.user
    can_review = user.has_capability("review_analyses")

    base = AnalysisResult.objects.select_related("model_version", "project").order_by(
        "-created_at"
    )
    analyses = base if can_review else base.filter(user=user)

    def context(selected=None):
        return {
            "analyses": analyses,
            "report_types": GeneratedReport.ReportType.choices,
            "can_review": can_review,
            "analysis_count": analyses.count(),
            "selected_analysis": selected,
            "selected_analysis_id": (
                str(selected.pk)
                if selected
                else (request.GET.get("analysis") or "").strip()
            ),
            "page_title": "Generate report",
            "page_subtitle": "Build a PDF from a saved analysis",
        }

    if request.method == "POST":
        raw_id = (request.POST.get("analysis") or "").strip()
        report_type = (request.POST.get("report_type") or "").strip()
        title = (request.POST.get("title") or "").strip()

        analysis = analyses.filter(pk=raw_id).first() if raw_id.isdigit() else None

        errors = []
        if analysis is None:
            errors.append("Select a saved analysis that is available to you.")
        if report_type not in GeneratedReport.ReportType.values:
            errors.append("Choose a valid report type.")
        if errors:
            for message in errors:
                messages.error(request, message)
            return render(request, "reports/generate.html", context(analysis))

        if not title:
            type_label = dict(GeneratedReport.ReportType.choices)[report_type]
            title = f"{analysis.title} ({type_label})"

        report = GeneratedReport.objects.create(
            user=user,
            project=analysis.project,
            analysis=analysis,
            model_version=analysis.model_version,
            report_type=report_type,
            title=title[:250],
            status="pending",
        )
        try:
            content = pdf.build_analysis_report(analysis, user, report_type=report_type)
            report.file.save(
                f"generx-report-{report.pk}.pdf", ContentFile(content), save=False
            )
            report.status = "ready"
            report.error_message = ""
            report.save(update_fields=["file", "status", "error_message"])
            AuditLog.record(
                AuditLog.Action.REPORT,
                user=user,
                request=request,
                entity_type="GeneratedReport",
                entity_id=report.pk,
                description=f"Report generated: {report.title}",
                report_type=report_type,
                analysis_id=analysis.pk,
            )
            messages.success(request, "Report generated successfully.")
            return redirect("reports:detail", pk=report.pk)
        except Exception as exc:  # noqa: BLE001 - surface any builder failure to the user
            logger.exception("PDF report generation failed")
            report.status = "failed"
            report.error_message = str(exc)[:2000]
            report.save(update_fields=["status", "error_message"])
            AuditLog.record(
                AuditLog.Action.ERROR,
                user=user,
                request=request,
                entity_type="GeneratedReport",
                entity_id=report.pk,
                description=f"Report generation failed: {exc}"[:255],
            )
            messages.error(request, f"Report generation failed: {exc}")
            return redirect("reports:detail", pk=report.pk)

    selected = None
    preselected = (request.GET.get("analysis") or "").strip()
    if preselected.isdigit():
        selected = analyses.filter(pk=preselected).first()
    return render(request, "reports/generate.html", context(selected))


@login_required
def report_detail(request, pk):
    report = get_object_or_404(
        GeneratedReport.objects.select_related(
            "analysis",
            "analysis__model_version",
            "analysis__model_version__model",
            "model_version",
            "project",
        ),
        pk=pk,
    )
    if not _can_access(report, request.user):
        raise PermissionDenied("You do not have access to this report.")

    analysis = report.analysis
    context = {
        "report": report,
        "analysis": analysis,
        "output_rows": _output_preview(analysis.output) if analysis else [],
        "evidence": (analysis.evidence if analysis else []) or [],
        "page_title": report.title,
        "page_subtitle": report.get_report_type_display(),
    }
    return render(request, "reports/detail.html", context)


@login_required
def report_download(request, pk):
    report = get_object_or_404(
        GeneratedReport.objects.select_related("analysis"), pk=pk
    )
    if not _can_access(report, request.user):
        raise PermissionDenied("You do not have permission to download this report.")
    if not report.file:
        raise Http404(
            "This report has no generated file yet. Generate the PDF before downloading."
        )
    try:
        handle = report.file.open("rb")
    except FileNotFoundError as exc:
        raise Http404("The report file is missing from storage.") from exc

    AuditLog.record(
        AuditLog.Action.REPORT,
        user=request.user,
        request=request,
        entity_type="GeneratedReport",
        entity_id=report.pk,
        description=f"Report downloaded: {report.title}",
    )
    return FileResponse(
        handle,
        as_attachment=True,
        filename=f"generx-report-{report.pk}.pdf",
        content_type="application/pdf",
    )


@login_required
def report_download_all(request):
    """Bundle every generated report the user owns into a single ZIP download."""
    user = request.user
    queryset = GeneratedReport.objects.filter(user=user).order_by("-created_at")
    report_type = (request.GET.get("type") or "").strip()
    if report_type in GeneratedReport.ReportType.values:
        queryset = queryset.filter(report_type=report_type)

    reports = [report for report in queryset if report.file]
    if not reports:
        messages.error(request, "There are no generated report files to download yet.")
        return redirect("reports:list")

    buffer = io.BytesIO()
    added = 0
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for report in reports:
            try:
                with report.file.open("rb") as handle:
                    data = handle.read()
            except (FileNotFoundError, OSError):
                logger.warning("Report file missing from storage: %s", report.pk)
                continue
            archive.writestr(f"generx-report-{report.pk}.pdf", data)
            added += 1

    if not added:
        messages.error(request, "The report files could not be read from storage.")
        return redirect("reports:list")

    buffer.seek(0)
    AuditLog.record(
        AuditLog.Action.REPORT,
        user=user,
        request=request,
        entity_type="GeneratedReport",
        entity_id="",
        description=f"All reports downloaded ({added} file(s))",
    )
    return FileResponse(
        buffer,
        as_attachment=True,
        filename="generx-reports.zip",
        content_type="application/zip",
    )


def _module_report_payload(request, user):
    """Dispatch to the right builder and return ``(content, report_type, title, metadata)``."""
    kind = (request.GET.get("kind") or "").strip()

    if kind == "pharmacogenomics":
        from apps.pharmacogenomics.models import PharmacogenomicAnalysis

        pk = (request.GET.get("pk") or "").strip()
        analysis = get_object_or_404(
            PharmacogenomicAnalysis.objects.select_related("profile", "drug"), pk=pk
        ) if pk.isdigit() else None
        if analysis is None:
            raise ValueError("A valid pharmacogenomic analysis id is required.")
        if not (analysis.user_id == user.pk or user.has_capability("view_all_genomic_data")):
            raise PermissionDenied("You do not have access to this analysis.")
        label = analysis.drug_name_input or (analysis.drug.name if analysis.drug else "untitled")
        return (
            pdf.build_pharmacogenomics_report(analysis, user),
            GeneratedReport.ReportType.PHARMACOGENOMICS,
            f"Pharmacogenomics report — {label}",
            {"kind": kind, "source": f"PharmacogenomicAnalysis #{analysis.pk}"},
        )

    if kind == "interaction":
        from apps.interactions.services import check_interactions

        names = [n.strip() for n in (request.GET.get("drugs") or "").split(",") if n.strip()]
        if len(names) < 2:
            raise ValueError("At least two drugs are required for an interaction report.")
        result = check_interactions(names, user=user)
        if len(result.get("resolved") or []) < 2:
            raise ValueError("Fewer than two of the supplied drugs could be resolved.")
        labels = ", ".join(d.get("name", "") for d in result["resolved"][:4])
        return (
            pdf.build_interaction_report(result, user, raw_input=", ".join(names)),
            GeneratedReport.ReportType.INTERACTION,
            f"Drug interaction report — {labels}",
            {"kind": kind, "drugs": names},
        )

    if kind == "adverse_reaction":
        from apps.adverse_reactions.services import analyse_drug
        from apps.drugs.models import Drug

        pk = (request.GET.get("pk") or "").strip()
        drug = get_object_or_404(Drug, pk=pk) if pk.isdigit() else None
        if drug is None:
            raise ValueError("A valid drug id is required.")
        payload = analyse_drug(drug, user=user)
        return (
            pdf.build_adverse_reaction_report(payload, user),
            GeneratedReport.ReportType.ADVERSE_REACTION,
            f"Adverse reaction report — {drug.name}",
            {"kind": kind, "drug_id": drug.pk},
        )

    if kind == "comparison":
        from apps.drugs.comparison import compare_drugs
        from apps.drugs.models import Drug

        a_id = (request.GET.get("a") or "").strip()
        b_id = (request.GET.get("b") or "").strip()
        if not (a_id.isdigit() and b_id.isdigit()):
            raise ValueError("Two drug ids are required for a comparison report.")
        drug_a = get_object_or_404(Drug, pk=a_id)
        drug_b = get_object_or_404(Drug, pk=b_id)
        if drug_a.pk == drug_b.pk:
            raise ValueError("Choose two different drugs to compare.")
        comparison = compare_drugs(drug_a, drug_b)
        return (
            pdf.build_drug_comparison_report(drug_a, drug_b, comparison, user),
            GeneratedReport.ReportType.DRUG_COMPARISON,
            f"Drug comparison — {drug_a.name} vs {drug_b.name}",
            {"kind": kind, "drug_a": drug_a.pk, "drug_b": drug_b.pk},
        )

    raise ValueError("Unknown report kind.")


@login_required
def module_report(request):
    """Generate, store and immediately download a report for a module result."""
    user = request.user
    try:
        content, report_type, title, metadata = _module_report_payload(request, user)
    except PermissionDenied:
        raise
    except Exception as exc:  # noqa: BLE001 - surface the reason to the user
        logger.exception("Module report generation failed")
        messages.error(request, f"Could not generate the report: {exc}")
        return redirect("reports:list")

    report = GeneratedReport.objects.create(
        user=user,
        report_type=report_type,
        title=title[:250],
        status="pending",
        metadata=metadata,
    )
    try:
        report.file.save(f"generx-report-{report.pk}.pdf", ContentFile(content), save=False)
        report.status = "ready"
        report.error_message = ""
        report.save(update_fields=["file", "status", "error_message"])
    except Exception as exc:  # noqa: BLE001
        logger.exception("Module report storage failed")
        report.status = "failed"
        report.error_message = str(exc)[:2000]
        report.save(update_fields=["status", "error_message"])
        messages.error(request, f"Report generated but could not be saved: {exc}")
        return redirect("reports:detail", pk=report.pk)

    AuditLog.record(
        AuditLog.Action.REPORT,
        user=user,
        request=request,
        entity_type="GeneratedReport",
        entity_id=report.pk,
        description=f"Report generated: {report.title}",
        report_type=report_type,
    )
    messages.success(request, "Report generated successfully.")
    return FileResponse(
        io.BytesIO(content),
        as_attachment=True,
        filename=f"generx-report-{report.pk}.pdf",
        content_type="application/pdf",
    )
