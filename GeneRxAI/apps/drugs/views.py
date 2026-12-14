"""Drug catalogue views.

``drug_list`` is a paginated, filterable index over the imported drug
records; ``drug_detail`` renders every relationship that is actually present
in the database and never invents data for missing sections.
"""
from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render

from ml.http_client import ProviderError

from .comparison import compare_drugs as build_comparison
from .comparison import comparison_charts
from .models import Drug, DrugDiseaseAssociation, DrugTarget
from .molecular import fetch_descriptors, rdkit_descriptors, resolve_cid

PAGE_SIZE = 25


def _safe_count(queryset) -> int:
    """Count a queryset without ever raising on an empty/fresh database."""
    try:
        return queryset.count()
    except Exception:  # pragma: no cover - defensive only
        return 0


def _drug_kpis() -> list[dict]:
    """Headline counts, each derived from a real queryset."""
    return [
        {
            "label": "Total drugs",
            "value": _safe_count(Drug.objects),
            "icon": "bi-capsule",
            "meta": "records in database",
        },
        {
            "label": "Approved drugs",
            "value": _safe_count(Drug.objects.filter(is_approved=True)),
            "icon": "bi-patch-check",
            "meta": "marked as approved",
        },
        {
            "label": "With structure",
            "value": _safe_count(Drug.objects.exclude(smiles="")),
            "icon": "bi-diagram-2",
            "meta": "SMILES recorded",
        },
        {
            "label": "Drug–target links",
            "value": _safe_count(DrugTarget.objects),
            "icon": "bi-bullseye",
            "meta": "target relationships",
        },
        {
            "label": "Drug–disease links",
            "value": _safe_count(DrugDiseaseAssociation.objects),
            "icon": "bi-link-45deg",
            "meta": "disease associations",
        },
    ]


@login_required
def drug_list(request):
    query = (request.GET.get("q") or "").strip()
    selected_type = (request.GET.get("type") or "").strip()
    approved_only = request.GET.get("approved") == "1"

    drugs = (
        Drug.objects.prefetch_related("categories")
        .annotate(
            target_count=Count("targets", distinct=True),
            disease_count=Count("disease_associations", distinct=True),
        )
    )
    if query:
        drugs = drugs.filter(
            Q(name__icontains=query)
            | Q(generic_name__icontains=query)
            | Q(chembl_id__icontains=query)
        )
    if selected_type:
        drugs = drugs.filter(drug_type=selected_type)
    if approved_only:
        drugs = drugs.filter(is_approved=True)

    drugs = drugs.order_by("name").distinct()

    paginator = Paginator(drugs, PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get("page"))

    params = request.GET.copy()
    params.pop("page", None)

    context = {
        "page_obj": page_obj,
        "drugs": page_obj.object_list,
        "kpis": _drug_kpis(),
        "q": query,
        "selected_type": selected_type,
        "approved": approved_only,
        "type_choices": Drug.DrugType.choices,
        "result_count": _safe_count(drugs),
        "querystring": params.urlencode(),
        "page_title": "Drugs",
        "page_subtitle": "Compound catalogue, targets and disease associations",
    }
    return render(request, "drugs/list.html", context)


@login_required
def drug_detail(request, pk):
    drug = get_object_or_404(Drug.objects.prefetch_related("categories"), pk=pk)

    targets = drug.targets.select_related("gene").order_by("gene__symbol")
    associations = drug.disease_associations.select_related("disease").order_by(
        "-is_approved_indication", "-score", "disease__name"
    )
    adverse_reactions = drug.adverse_reactions.order_by("-report_count")[:15]
    pgx_guidelines = drug.pgx_guidelines.select_related("gene").order_by(
        "gene__symbol", "drug_name"
    )

    context = {
        "drug": drug,
        "targets": targets,
        "associations": associations,
        "adverse_reactions": adverse_reactions,
        "pgx_guidelines": pgx_guidelines,
        "page_title": drug.name,
        "page_subtitle": drug.generic_name or drug.chembl_id or "Drug record",
    }
    return render(request, "drugs/detail.html", context)


@login_required
def compare_drugs(request):
    """Side-by-side comparison of any two drugs held in the catalogue.

    The page and its PDF report share the same payload built by
    :func:`apps.drugs.comparison.compare_drugs` — every value is read from the
    database and missing values are shown as ``—``.
    """

    def _resolve(raw):
        raw = (raw or "").strip()
        return Drug.objects.filter(pk=int(raw)).first() if raw.isdigit() else None

    drug_a = _resolve(request.GET.get("a"))
    drug_b = _resolve(request.GET.get("b"))

    comparison = None
    error = None
    if drug_a and drug_b:
        if drug_a.pk == drug_b.pk:
            error = "Choose two different drugs to compare."
        else:
            comparison = build_comparison(drug_a, drug_b)

    context = {
        "drug_options": Drug.objects.only("id", "name", "generic_name").order_by("name"),
        "drug_a": drug_a,
        "drug_b": drug_b,
        "comparison": comparison,
        "error": error,
        "page_title": "Drug Comparison",
        "page_subtitle": "Compare any two compounds in the catalogue side by side",
    }
    return render(request, "drugs/compare.html", context)


@login_required
def compare_charts(request):
    """JSON chart spec for the comparison page (Chart.js format)."""
    def _resolve(raw):
        raw = (raw or "").strip()
        return Drug.objects.filter(pk=int(raw)).first() if raw.isdigit() else None

    drug_a = _resolve(request.GET.get("a"))
    drug_b = _resolve(request.GET.get("b"))
    if not drug_a or not drug_b or drug_a.pk == drug_b.pk:
        return JsonResponse(
            {
                "type": "bar",
                "labels": [],
                "datasets": [],
                "empty": True,
                "empty_message": "Select two different drugs to draw a comparison chart.",
            }
        )

    specs = comparison_charts(drug_a, drug_b)
    key = (request.GET.get("chart") or "reactions").strip()
    return JsonResponse(specs.get(key) or specs["reactions"])


@login_required
def molecular_analysis(request):
    """Live molecular descriptor lookup — every value fetched from PubChem."""
    query = (request.GET.get("q") or "").strip()
    result = None
    error = None

    if query:
        try:
            cid = resolve_cid(query)
            result = fetch_descriptors(cid)
            result["rdkit"] = rdkit_descriptors(result.get("smiles"))
            result["local_drug"] = Drug.objects.filter(pubchem_cid=str(cid)).first()
        except ProviderError as exc:
            error = str(exc)

    context = {
        "query": query,
        "result": result,
        "error": error,
        "examples": (
            Drug.objects.exclude(pubchem_cid="").order_by("name")[:8]
        ),
        "page_title": "Molecular Analysis",
        "page_subtitle": "Live physicochemical descriptors and 3D structure from PubChem",
    }
    return render(request, "drugs/molecular.html", context)
