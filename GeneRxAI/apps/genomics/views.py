"""Genomics views: upload, list, detail and chart-data endpoints.

Genetic profiles are sensitive personal data.  Every view is ``@login_required``
and access is gated by the capability names defined in
``apps.accounts.models.ROLE_CAPABILITIES`` (``upload_genomic_data``,
``view_own_genomic_data`` / ``view_all_genomic_data``).
"""
from __future__ import annotations

import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.models import UserActivity

from .forms import GeneticProfileForm
from .models import GeneticProfile
from .services import chromosome_map_data, coverage_summary, parse_profile

logger = logging.getLogger("generx.genomics")

PAGE_SIZE = 20


def _visible_profiles(user):
    """Profiles the user may list: their own, or everything with the global capability."""
    queryset = GeneticProfile.objects.select_related("owner")
    if user.has_capability("view_all_genomic_data"):
        return queryset
    return queryset.filter(owner=user)


def _profile_kpis(queryset) -> list[dict]:
    """Headline counts, each derived from a real queryset."""
    totals = queryset.aggregate(
        variants=Sum("total_variants"),
        recognised=Sum("recognised_variants"),
        unknown=Sum("unknown_variants"),
    )
    variant_total = totals["variants"] or 0
    recognised_total = totals["recognised"] or 0
    unknown_total = totals["unknown"] or 0
    warnings = queryset.filter(
        status__in=[
            GeneticProfile.Status.PARTIAL,
            GeneticProfile.Status.FAILED,
            GeneticProfile.Status.UNSUPPORTED,
        ]
    ).count()
    return [
        {
            "label": "Genetic profiles",
            "value": queryset.count(),
            "icon": "bi-file-earmark-medical",
            "meta": "visible to you",
        },
        {
            "label": "Ready",
            "value": queryset.filter(status=GeneticProfile.Status.READY).count(),
            "icon": "bi-check2-circle",
            "meta": f"{warnings} with warnings",
        },
        {
            "label": "Variant calls",
            "value": variant_total,
            "icon": "bi-diagram-2",
            "meta": "rows parsed",
        },
        {
            "label": "Catalogue matches",
            "value": recognised_total,
            "icon": "bi-patch-check",
            "meta": f"{unknown_total} unrecognised",
        },
    ]


@login_required
def profile_list(request):
    user = request.user
    query = (request.GET.get("q") or "").strip()
    selected_status = (request.GET.get("status") or "").strip()

    profiles = _visible_profiles(user)
    if query:
        profiles = profiles.filter(
            Q(name__icontains=query) | Q(description__icontains=query)
        )
    if selected_status in GeneticProfile.Status.values:
        profiles = profiles.filter(status=selected_status)
    profiles = profiles.order_by("-created_at")

    paginator = Paginator(profiles, PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))

    params = request.GET.copy()
    params.pop("page", None)

    context = {
        "page_obj": page_obj,
        "profiles": page_obj.object_list,
        "kpis": _profile_kpis(_visible_profiles(user)),
        "q": query,
        "selected_status": selected_status,
        "status_choices": GeneticProfile.Status.choices,
        "result_count": page_obj.paginator.count,
        "querystring": params.urlencode(),
        "can_upload": user.has_capability("upload_genomic_data"),
        "sees_all": user.has_capability("view_all_genomic_data"),
        "page_title": "Genetic profiles",
        "page_subtitle": "Upload, parse and review de-identified genomic profiles",
    }
    return render(request, "genomics/profile_list.html", context)


@login_required
def profile_upload(request):
    if not request.user.has_capability("upload_genomic_data"):
        raise PermissionDenied(
            "Your role does not include the 'upload_genomic_data' capability."
        )

    form = GeneticProfileForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        profile = form.save(commit=False)
        profile.owner = request.user
        profile.consent_confirmed = form.cleaned_data.get("consent_confirmed", False)
        profile.is_synthetic = not profile.consent_confirmed
        profile.status = GeneticProfile.Status.PARSING
        profile.save()

        result = parse_profile(profile)
        UserActivity.record(
            request.user,
            UserActivity.Action.DATASET,
            f"Uploaded genetic profile '{profile.name}' "
            f"({profile.get_source_type_display()}).",
            profile_id=profile.pk,
            parse_status=result["status"],
            variants=result["lines_imported"],
        )

        if profile.status == GeneticProfile.Status.READY:
            messages.success(
                request,
                f"Profile parsed: {result['lines_imported']} variant call(s), "
                "all matched the catalogue.",
            )
        elif profile.status == GeneticProfile.Status.PARTIAL:
            messages.warning(request, f"Profile parsed with warnings: {result['message']}")
        elif profile.status == GeneticProfile.Status.UNSUPPORTED:
            messages.warning(request, f"Unsupported file content: {result['message']}")
        else:
            messages.error(request, f"Parsing failed: {result['message']}")

        return redirect("genomics:profile_detail", pk=profile.pk)

    context = {
        "form": form,
        "max_upload_mb": getattr(settings, "MAX_UPLOAD_SIZE_MB", 20),
        "allowed_extensions": ", ".join(
            sorted(getattr(settings, "ALLOWED_UPLOAD_EXTENSIONS", set()))
        ),
        "page_title": "Upload genetic profile",
        "page_subtitle": "Import a de-identified CSV, TSV or VCF variant file",
    }
    return render(request, "genomics/profile_upload.html", context)


@login_required
def profile_detail(request, pk):
    profile = get_object_or_404(GeneticProfile.objects.select_related("owner"), pk=pk)
    if not request.user.can_view_genomic_profile(profile):
        raise PermissionDenied("You do not have access to this genetic profile.")

    variants = list(
        profile.variant_calls.select_related("variant", "variant__gene").order_by(
            "gene_symbol", "rsid", "pk"
        )
    )
    groups = []
    for symbol in dict.fromkeys((v.gene_symbol or "Unmapped") for v in variants):
        group_variants = [
            v for v in variants if (v.gene_symbol or "Unmapped") == symbol
        ]
        groups.append(
            {
                "symbol": symbol,
                "variants": group_variants,
                "recognised": sum(1 for v in group_variants if v.is_recognised),
                "unknown": sum(1 for v in group_variants if not v.is_recognised),
            }
        )

    context = {
        "profile": profile,
        "gene_groups": groups,
        "variant_count": len(variants),
        "logs": profile.import_logs.all()[:10],
        "coverage": coverage_summary(profile),
        "genome_map": chromosome_map_data(variants),
        "can_manage": profile.owner_id == request.user.pk
        or request.user.has_capability("view_all_genomic_data"),
        "page_title": profile.name,
        "page_subtitle": f"{profile.get_source_type_display()} · {profile.get_status_display()}",
    }
    return render(request, "genomics/profile_detail.html", context)


@login_required
@require_POST
def profile_delete(request, pk):
    profile = get_object_or_404(GeneticProfile, pk=pk)
    if profile.owner_id != request.user.pk and not request.user.has_capability(
        "view_all_genomic_data"
    ):
        raise PermissionDenied("You do not have permission to delete this profile.")

    name = profile.name
    profile.delete()
    messages.success(request, f'Genetic profile "{name}" was deleted.')
    return redirect("genomics:profile_list")


@login_required
def api_coverage(request):
    """Chart.js spec: recognised vs unrecognised variant calls per gene."""
    raw_pk = (request.GET.get("profile") or "").strip()
    profile = None
    if raw_pk:
        if not raw_pk.isdigit():
            raise Http404("Invalid profile identifier.")
        profile = get_object_or_404(GeneticProfile, pk=raw_pk)
        if not request.user.can_view_genomic_profile(profile):
            raise PermissionDenied("You do not have access to this genetic profile.")

    if profile is None:
        return JsonResponse(
            {
                "type": "bar",
                "labels": [],
                "datasets": [],
                "empty": True,
                "empty_message": "No profile selected.",
            }
        )

    summary = coverage_summary(profile)
    labels = [gene["symbol"] for gene in summary["genes"]]
    recognised = [gene["recognised"] for gene in summary["genes"]]
    unknown = [gene["unknown"] for gene in summary["genes"]]

    return JsonResponse(
        {
            "type": "bar",
            "labels": labels,
            "datasets": [
                {"label": "Recognised", "data": recognised},
                {"label": "Unrecognised", "data": unknown},
            ],
            "stacked": True,
            "empty": not summary["genes"],
            "empty_message": "No variant calls recorded for this profile.",
        }
    )
