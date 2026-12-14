"""Diseases & genes views.

``disease_list`` is a combined Diseases / Genes surface driven by real
records; ``disease_detail`` and ``gene_detail`` render the associations and
guidance that are actually present, never fabricating missing rows.
"""
from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, render

from apps.diseases.models import Disease, DiseaseGeneAssociation, Gene, GeneticVariant
from apps.drugs.models import DrugDiseaseAssociation

PAGE_SIZE = 25


def _safe_count(queryset) -> int:
    """Count a queryset without ever raising on an empty/fresh database."""
    try:
        return queryset.count()
    except Exception:  # pragma: no cover - defensive only
        return 0


def _catalogue_kpis() -> list[dict]:
    """Headline counts, each derived from a real queryset."""
    return [
        {
            "label": "Diseases",
            "value": _safe_count(Disease.objects),
            "icon": "bi-activity",
            "meta": "records in database",
        },
        {
            "label": "Genes",
            "value": _safe_count(Gene.objects),
            "icon": "bi-diagram-2",
            "meta": "records in database",
        },
        {
            "label": "Pharmacogenes",
            "value": _safe_count(Gene.objects.filter(is_pharmacogene=True)),
            "icon": "bi-person-badge",
            "meta": "PGx-relevant genes",
        },
        {
            "label": "Disease–gene links",
            "value": _safe_count(DiseaseGeneAssociation.objects),
            "icon": "bi-link-45deg",
            "meta": "associations",
        },
        {
            "label": "Variants",
            "value": _safe_count(GeneticVariant.objects),
            "icon": "bi-bezier2",
            "meta": "catalogued variants",
        },
    ]


@login_required
def disease_list(request):
    query = (request.GET.get("q") or "").strip()
    selected_category = (request.GET.get("category") or "").strip()
    pgx_only = request.GET.get("pgx") == "1"

    active_tab = request.GET.get("tab") or "diseases"
    if active_tab not in ("diseases", "genes"):
        active_tab = "diseases"

    diseases = Disease.objects.annotate(
        gene_count=Count("gene_associations", distinct=True),
        drug_count=Count("drug_associations", distinct=True),
    )
    if query:
        diseases = diseases.filter(
            Q(name__icontains=query) | Q(ontology_id__icontains=query)
        )
    if selected_category:
        diseases = diseases.filter(category=selected_category)
    diseases = diseases.order_by("name").distinct()

    genes = Gene.objects.annotate(
        target_count=Count("drug_targets", distinct=True),
        disease_count=Count("disease_associations", distinct=True),
    )
    if query:
        genes = genes.filter(Q(symbol__icontains=query) | Q(name__icontains=query))
    if pgx_only:
        genes = genes.filter(is_pharmacogene=True)
    genes = genes.order_by("symbol").distinct()

    disease_paginator = Paginator(diseases, PAGE_SIZE)
    disease_page = disease_paginator.get_page(request.GET.get("page"))

    gene_paginator = Paginator(genes, PAGE_SIZE)
    gene_page = gene_paginator.get_page(request.GET.get("gpage"))

    base_params = request.GET.copy()
    for key in ("page", "gpage"):
        base_params.pop(key, None)
    base_params["tab"] = active_tab
    base_qs = base_params.urlencode()

    context = {
        "kpis": _catalogue_kpis(),
        "q": query,
        "selected_category": selected_category,
        "pgx_only": pgx_only,
        "category_choices": Disease.Category.choices,
        "active_tab": active_tab,
        "disease_page": disease_page,
        "diseases": disease_page.object_list,
        "disease_total": _safe_count(diseases),
        "gene_page": gene_page,
        "genes": gene_page.object_list,
        "gene_total": _safe_count(genes),
        "base_qs": base_qs,
        "page_title": "Diseases & Genes",
        "page_subtitle": "Ontology-linked diseases, genes and pharmacogene coverage",
    }
    return render(request, "diseases/list.html", context)


@login_required
def disease_detail(request, pk):
    disease = get_object_or_404(Disease, pk=pk)

    gene_associations = disease.gene_associations.select_related("gene").order_by(
        "-score", "gene__symbol"
    )

    drug_base = disease.drug_associations.select_related("drug")
    documented = drug_base.exclude(
        association_type=DrugDiseaseAssociation.AssociationType.MODEL_PREDICTION
    ).order_by("-is_approved_indication", "-score", "drug__name")
    predictions = drug_base.filter(
        association_type=DrugDiseaseAssociation.AssociationType.MODEL_PREDICTION
    ).order_by("-score", "drug__name")

    context = {
        "disease": disease,
        "gene_associations": gene_associations,
        "documented_associations": documented,
        "repurposing_candidates": predictions,
        "page_title": disease.name,
        "page_subtitle": disease.get_category_display(),
    }
    return render(request, "diseases/detail.html", context)


@login_required
def gene_detail(request, pk):
    gene = get_object_or_404(Gene, pk=pk)

    drug_targets = gene.drug_targets.select_related("drug").order_by("drug__name")
    disease_associations = gene.disease_associations.select_related("disease").order_by(
        "-score", "disease__name"
    )
    variants = gene.variants.order_by("name", "rsid")
    pgx_guidelines = gene.pgx_guidelines.select_related("drug").order_by(
        "drug_name", "phenotype"
    )

    context = {
        "gene": gene,
        "drug_targets": drug_targets,
        "disease_associations": disease_associations,
        "variants": variants,
        "pgx_guidelines": pgx_guidelines,
        "page_title": gene.symbol,
        "page_subtitle": gene.name or "Gene record",
    }
    return render(request, "diseases/gene_detail.html", context)
