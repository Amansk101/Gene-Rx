"""Pharmacogenomics views: analyzer, saved analysis detail, history and JSON API.

Every view is ``@login_required``; profile access is always gated through
``request.user.can_view_genomic_profile`` and running an analysis requires the
``run_analysis`` capability.
"""
from __future__ import annotations

import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render

from apps.accounts.models import UserActivity
from apps.drugs.models import Drug
from apps.genomics.models import GeneticProfile
from apps.pharmacogenomics.models import PharmacogeneGuideline, PharmacogenomicAnalysis
from apps.pharmacogenomics.services import (
    IMPORT_HINT,
    analyse_profile,
    serialize_analysis,
)

PAGE_SIZE = 20


def _accessible_profiles(user):
    """Profiles the user may analyse: own, or all with ``view_all_genomic_data``."""
    queryset = GeneticProfile.objects.all()
    if not user.has_capability("view_all_genomic_data"):
        queryset = queryset.filter(owner=user)
    return queryset.order_by("-created_at")


def _can_view_analysis(analysis, user) -> bool:
    """Owner, or a reviewer/administrator with the global genomic capability."""
    return analysis.user_id == user.pk or user.has_capability("view_all_genomic_data")


@login_required
def analyzer(request):
    """Render the analysis form (GET) and run the engine (POST)."""
    user = request.user
    if not user.has_capability("run_analysis"):
        raise PermissionDenied("You do not have permission to run pharmacogenomic analyses.")

    profiles = _accessible_profiles(user)
    linked_drugs = Drug.objects.filter(pgx_guidelines__isnull=False).distinct().order_by("name")
    guideline_count = PharmacogeneGuideline.objects.count()

    context = {
        "profiles": profiles,
        "linked_drugs": linked_drugs,
        "guideline_count": guideline_count,
        "import_hint": IMPORT_HINT,
        "selected_profile_id": "",
        "drug_name": "",
        "selected_drug_id": "",
        "page_title": "Pharmacogenomics analyzer",
        "page_subtitle": "Analyse a genetic profile against a drug using CPIC-style guidance",
    }

    if request.method != "POST":
        return render(request, "pharmacogenomics/analyzer.html", context)

    raw_profile = (request.POST.get("profile") or "").strip()
    drug_name = (request.POST.get("drug_name") or "").strip()
    raw_drug = (request.POST.get("drug") or "").strip()

    profile = profiles.filter(pk=raw_profile).first() if raw_profile.isdigit() else None
    drug = Drug.objects.filter(pk=raw_drug).first() if raw_drug.isdigit() else None

    context.update(
        {
            "selected_profile_id": raw_profile,
            "drug_name": drug_name,
            "selected_drug_id": raw_drug,
        }
    )

    errors: list[str] = []
    if profile is None:
        errors.append("Select a genetic profile that is available to you.")
    elif not user.can_view_genomic_profile(profile):
        errors.append("You do not have access to that genetic profile.")
    if drug is None and not drug_name:
        errors.append("Enter a drug name or select a linked drug record.")
    if errors:
        for message in errors:
            messages.error(request, message)
        return render(request, "pharmacogenomics/analyzer.html", context)

    analysis = analyse_profile(profile, drug, user, drug_name_input=drug_name)
    UserActivity.record(
        user,
        UserActivity.Action.ANALYSIS,
        description=f"Pharmacogenomic analysis: {profile.name} × {analysis.drug_name_input}",
        analysis_id=analysis.pk,
        profile_id=profile.pk,
        drug=analysis.drug_name_input,
    )
    messages.success(request, "Pharmacogenomic analysis complete.")
    return redirect("pharmacogenomics:analysis_detail", pk=analysis.pk)


@login_required
def analysis_detail(request, pk):
    """Show one saved analysis with findings, evidence and warnings."""
    analysis = get_object_or_404(
        PharmacogenomicAnalysis.objects.select_related(
            "profile", "user", "drug", "model_version", "model_version__model"
        ),
        pk=pk,
    )
    if not _can_view_analysis(analysis, request.user):
        raise PermissionDenied("You do not have access to this analysis.")

    model_signal = next(
        (entry for entry in (analysis.evidence or []) if entry.get("kind") == "model_signal"),
        None,
    )

    context = {
        "analysis": analysis,
        "findings": analysis.findings or [],
        "evidence": analysis.evidence or [],
        "warnings": analysis.warnings or [],
        "model_signal": model_signal,
        "page_title": f"PGx analysis — {analysis.drug_name_input or 'untitled'}",
        "page_subtitle": analysis.profile.name,
    }
    return render(request, "pharmacogenomics/analysis_detail.html", context)


@login_required
def history(request):
    """Paginated list of the current user's analyses."""
    analyses = PharmacogenomicAnalysis.objects.filter(user=request.user).select_related(
        "profile", "drug", "model_version"
    )
    paginator = Paginator(analyses, PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))

    context = {
        "page_obj": page_obj,
        "analyses": page_obj.object_list,
        "total_count": paginator.count,
        "page_title": "Analysis history",
        "page_subtitle": "Your saved pharmacogenomic analyses",
    }
    return render(request, "pharmacogenomics/history.html", context)


@login_required
def api_analyze(request):
    """JSON API: run an analysis from ``{profile, drug_name}`` or ``{profile, drug}``."""
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)

    user = request.user
    if not user.has_capability("run_analysis"):
        return JsonResponse(
            {"error": "You do not have permission to run analyses."}, status=403
        )

    try:
        payload = json.loads(request.body or "{}")
    except (ValueError, TypeError):
        return JsonResponse({"error": "Invalid JSON body."}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({"error": "JSON object expected."}, status=400)

    profile_id = str(payload.get("profile") or "").strip()
    drug_id = str(payload.get("drug") or "").strip()
    drug_name = str(payload.get("drug_name") or "").strip()

    profile = _accessible_profiles(user).filter(pk=profile_id).first() if profile_id.isdigit() else None
    if profile is None:
        return JsonResponse({"error": "Unknown or inaccessible genetic profile."}, status=404)
    if not user.can_view_genomic_profile(profile):
        return JsonResponse({"error": "You do not have access to that profile."}, status=403)

    drug = Drug.objects.filter(pk=drug_id).first() if drug_id.isdigit() else None
    if drug_id and drug is None:
        return JsonResponse({"error": "Unknown drug record."}, status=404)
    if drug is None and not drug_name:
        return JsonResponse(
            {"error": "Provide a drug name or a drug id."}, status=400
        )

    analysis = analyse_profile(profile, drug, user, drug_name_input=drug_name)
    UserActivity.record(
        user,
        UserActivity.Action.ANALYSIS,
        description=f"Pharmacogenomic analysis (API): {profile.name} × {analysis.drug_name_input}",
        analysis_id=analysis.pk,
        profile_id=profile.pk,
        drug=analysis.drug_name_input,
    )
    return JsonResponse(serialize_analysis(analysis))
