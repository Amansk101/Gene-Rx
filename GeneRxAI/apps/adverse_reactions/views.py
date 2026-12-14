"""Adverse-reaction / pharmacovigilance analyser views."""
from __future__ import annotations

import json
import logging

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render

from apps.accounts.models import UserActivity
from apps.accounts.permissions import capability_required
from apps.drugs.models import Drug

from .services import analyse_drug, category_breakdown

logger = logging.getLogger("generx.adverse_reactions")

PAGE_SIZE = 25
SEARCH_LIMIT = 60
POPULAR_LIMIT = 25


def _search_drugs() -> "list[Drug]":
    """Drugs that actually have reaction records, most-reported first."""
    return list(
        Drug.objects.annotate(reaction_count=Count("adverse_reactions"))
        .filter(reaction_count__gt=0)
        .order_by("-reaction_count", "name")[:POPULAR_LIMIT]
    )


@login_required
@capability_required("run_analysis")
def analyzer(request):
    query = (request.GET.get("q") or "").strip()
    drug_id = (request.GET.get("drug") or "").strip()

    selected = None
    analysis = None
    if drug_id.isdigit():
        selected = get_object_or_404(Drug, pk=int(drug_id))
        try:
            analysis = analyse_drug(selected, user=request.user)
        except Exception:  # pragma: no cover - defensive, never 500 the page
            logger.exception("Adverse-reaction analysis failed")
            analysis = None
        else:
            UserActivity.record(
                request.user,
                UserActivity.Action.ANALYSIS,
                f"Adverse reaction analysis: {selected.name}",
                drug_id=selected.pk,
                reactions=analysis["summary"]["total_reactions"],
                signals=analysis["summary"]["signal_count"],
            )

    if query:
        candidates = list(
            Drug.objects.filter(
                Q(name__icontains=query) | Q(generic_name__icontains=query)
            )
            .annotate(reaction_count=Count("adverse_reactions"))
            .order_by("-reaction_count", "name")[:SEARCH_LIMIT]
        )
    else:
        candidates = _search_drugs()

    paginator = Paginator(candidates, PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))

    context = {
        "q": query,
        "selected": selected,
        "analysis": analysis,
        "page_obj": page_obj,
        "candidates": page_obj.object_list,
        "import_hint": "python manage.py import_biomedical_data --source openfda",
        "page_title": "Adverse reactions",
        "page_subtitle": "Pharmacovigilance reports, signals and reporting disproportionality",
    }
    return render(request, "adverse_reactions/analyzer.html", context)


@login_required
def api_analyze(request):
    """JSON endpoint: ``?drug=<pk>`` (or POST ``{"drug": <pk>}``) → analysis payload.

    Passing ``?chart=1`` returns the Chart.js doughnut spec for the drug instead
    of the full analysis dict (used by ``<canvas data-chart-url>``).
    """
    if not request.user.has_capability("run_analysis"):
        return JsonResponse(
            {"error": "Your role does not include the 'run_analysis' capability."}, status=403
        )

    drug_id = (request.GET.get("drug") or "").strip()
    if request.method == "POST":
        payload: dict = {}
        if (request.content_type or "").startswith("application/json"):
            try:
                payload = json.loads(request.body.decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError):
                payload = {}
        else:
            payload = request.POST.dict()
        drug_id = str(payload.get("drug") or drug_id).strip()

    if not drug_id.isdigit():
        return JsonResponse({"error": "A numeric ?drug=<id> is required."}, status=400)

    drug = Drug.objects.filter(pk=int(drug_id)).first()
    if drug is None:
        return JsonResponse({"error": "Drug not found."}, status=404)

    if (request.GET.get("chart") or "").lower() in {"1", "true", "yes"}:
        return JsonResponse(category_breakdown(drug))

    try:
        analysis = analyse_drug(drug, user=request.user)
    except Exception:  # pragma: no cover - defensive
        logger.exception("Adverse-reaction API analysis failed")
        return JsonResponse({"error": "The analysis failed."}, status=500)

    UserActivity.record(
        request.user,
        UserActivity.Action.ANALYSIS,
        f"Adverse reaction analysis via API: {drug.name}",
        drug_id=drug.pk,
        reactions=analysis["summary"]["total_reactions"],
        signals=analysis["summary"]["signal_count"],
    )
    return JsonResponse(analysis)
