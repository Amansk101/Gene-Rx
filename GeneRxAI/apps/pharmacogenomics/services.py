"""Deterministic CPIC-style pharmacogenomic rule engine.

The engine analyses one :class:`~apps.genomics.models.GeneticProfile` against
one drug and produces a provenance-preserving
:class:`~apps.pharmacogenomics.models.PharmacogenomicAnalysis`.

Design principles (enforced by the code, not by convention):

* **No invented guidance.** Every recommendation shown is a row that exists in
  :class:`~apps.pharmacogenomics.models.PharmacogeneGuideline`. When no row
  matches, the finding explicitly states that guidance is unavailable and lists
  exactly what was checked.
* **Provenance is preserved.** Each guidance record carries its ``source``,
  ``source_url``, ``citation`` and ``evidence_level`` straight from the
  database; nothing is re-graded or re-worded.
* **Evidence lookup vs. model signal are separated.** A trained drug-response
  model may be *attached* for provenance, and is always labelled as a model
  signal — never as clinical guidance.
"""
from __future__ import annotations

import re
from typing import Any

from apps.diseases.models import Gene
from apps.pharmacogenomics.models import (
    DiplotypeInterpretation,
    PharmacogeneGuideline,
    PharmacogenomicAnalysis,
)

#: Genotype / allele strings that describe a published diplotype look like ``*1/*4``.
_ALLELE_RE = re.compile(r"\*[0-9A-Za-z]+")

#: The exact operator hint shown when no CPIC guidance has been imported.
IMPORT_HINT = (
    "No pharmacogenomic guidance is loaded — run "
    "`python manage.py import_biomedical_data --source cpic`"
)


# --------------------------------------------------------------- helpers
def _normalise_allele(value: str) -> str:
    """Reduce an allele label such as ``CYP2D6*4`` to the ``*4`` star form."""
    match = _ALLELE_RE.search(value or "")
    return match.group(0) if match else ""


def _collect_diplotype_candidates(calls) -> tuple[list[str], list[str]]:
    """Deterministically reconstruct possible diplotype strings from calls.

    Only genotypes already written as ``*a/*b`` and pairs of observed star
    alleles are used — never a guessed/imputed allele.
    """
    candidates: list[str] = []
    alleles: list[str] = []
    for call in calls:
        genotype = (call.genotype or "").strip().replace(" ", "")
        if "/" in genotype:
            candidates.append(genotype)
        allele = _normalise_allele(call.allele_name)
        if allele and allele not in alleles:
            alleles.append(allele)
    if len(alleles) >= 2:
        for first in alleles:
            for second in alleles:
                combo = f"{first}/{second}"
                if combo not in candidates:
                    candidates.append(combo)
    return candidates, alleles


def _observed_summary(calls) -> dict[str, Any]:
    """Compact, factual description of the observed calls for a gene."""
    genotypes: list[str] = []
    alleles: list[str] = []
    rsids: list[str] = []
    low_quality: list[str] = []
    recognised = 0
    for call in calls:
        genotype = (call.genotype or "").strip()
        if genotype and genotype not in genotypes:
            genotypes.append(genotype)
        if call.allele_name and call.allele_name not in alleles:
            alleles.append(call.allele_name)
        if call.rsid and call.rsid not in rsids:
            rsids.append(call.rsid)
        if call.is_recognised:
            recognised += 1
        if call.quality in ("low", "missing"):
            low_quality.append(call.rsid or call.allele_name or genotype or "call")
    return {
        "genotypes": genotypes,
        "alleles": alleles,
        "rsids": rsids,
        "variant_count": len(calls),
        "recognised_count": recognised,
        "low_quality": low_quality,
    }


def _collect_gene_calls(profile) -> dict[int, dict[str, Any]]:
    """Map every variant call to a :class:`Gene` where one can be resolved.

    Resolution order mirrors the data model: the catalogue variant's gene when
    present, otherwise a case-insensitive match on the stored ``gene_symbol``.
    """
    calls = list(profile.variant_calls.select_related("variant", "variant__gene"))
    symbol_cache: dict[str, Gene | None] = {}

    def resolve(symbol: str) -> Gene | None:
        key = symbol.strip().lower()
        if key not in symbol_cache:
            symbol_cache[key] = Gene.objects.filter(symbol__iexact=symbol.strip()).first()
        return symbol_cache[key]

    grouped: dict[int, dict[str, Any]] = {}
    for call in calls:
        gene: Gene | None = None
        if call.variant_id and getattr(call.variant, "gene_id", None):
            gene = call.variant.gene
        elif call.gene_symbol:
            gene = resolve(call.gene_symbol)
        if gene is None:
            continue
        bucket = grouped.setdefault(gene.pk, {"gene": gene, "calls": []})
        bucket["calls"].append(call)
    return grouped


def _match_guidelines(gene: Gene, drug, drug_name: str) -> tuple[list[PharmacogeneGuideline], bool]:
    """Return the guideline rows to show for ``gene`` and whether they are drug-specific.

    ``drug`` (a ``Drug`` instance) takes precedence; otherwise the free-text
    ``drug_name`` is matched exactly then loosely against ``drug_name``. When
    nothing matches, all guidelines for the gene are returned and flagged as
    *not* drug-specific.
    """
    all_for_gene = list(
        PharmacogeneGuideline.objects.filter(gene=gene).select_related("drug", "gene")
    )
    if not all_for_gene:
        return [], False

    specific: list[PharmacogeneGuideline] = []
    if drug is not None:
        specific = [row for row in all_for_gene if row.drug_id == drug.pk]
    elif drug_name:
        needle = drug_name.strip().lower()
        specific = [row for row in all_for_gene if (row.drug_name or "").lower() == needle]
        if not specific:
            specific = [
                row for row in all_for_gene if needle and needle in (row.drug_name or "").lower()
            ]

    if specific:
        return specific, True
    return all_for_gene, False


def _guideline_payload(row: PharmacogeneGuideline, *, drug_specific: bool, phenotype: str | None) -> dict[str, Any]:
    """Serialise one guideline row with its provenance intact."""
    phenotype_match = bool(
        phenotype and row.phenotype and row.phenotype.strip().lower() == phenotype.strip().lower()
    )
    return {
        "guideline_id": row.pk,
        "gene": row.gene.symbol,
        "gene_id": row.gene_id,
        "drug_name": row.drug_name,
        "drug_id": row.drug_id,
        "drug_class": row.drug_class,
        "phenotype": row.phenotype,
        "evidence_level": row.evidence_level,
        "evidence_level_display": row.get_evidence_level_display(),
        "recommendation": row.recommendation,
        "implication": row.implication,
        "source": row.source,
        "source_guideline_id": row.source_guideline_id,
        "source_url": row.source_url,
        "citation": row.citation,
        "last_reviewed": row.last_reviewed.isoformat() if row.last_reviewed else None,
        "drug_specific": drug_specific,
        "phenotype_match": phenotype_match,
    }


def _evidence_payload(row: PharmacogeneGuideline, *, drug_specific: bool) -> dict[str, Any]:
    """An evidence record shaped for both this app and the Reports module."""
    snippet = (row.recommendation or row.implication or "").strip()
    return {
        "kind": "guideline",
        "title": f"{row.gene.symbol} · {row.drug_name} — {row.phenotype or 'guideline'}",
        "snippet": snippet[:600],
        "source": row.source,
        "url": row.source_url,
        "gene": row.gene.symbol,
        "drug_name": row.drug_name,
        "phenotype": row.phenotype,
        "evidence_level": row.evidence_level,
        "citation": row.citation,
        "source_guideline_id": row.source_guideline_id,
        "drug_specific": drug_specific,
        "guideline_id": row.pk,
    }


# --------------------------------------------------------------- engine
def analyse_profile(
    profile,
    drug,
    user,
    *,
    drug_name_input: str = "",
) -> PharmacogenomicAnalysis:
    """Analyse ``profile`` against ``drug``/``drug_name_input`` deterministically.

    Returns a saved :class:`PharmacogenomicAnalysis`. The result never contains
    a synthesised recommendation: findings reflect only rows present in the
    database, and every absence is reported explicitly.
    """
    drug_name = (drug_name_input or "").strip()
    drug_label = drug.name if drug is not None else drug_name

    grouped = _collect_gene_calls(profile)
    genes = sorted((bucket["gene"] for bucket in grouped.values()), key=lambda g: g.symbol)

    findings: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    warnings: list[str] = []
    genes_analysed: list[str] = []
    genes_with_guidance = 0

    for gene in genes:
        genes_analysed.append(gene.symbol)
        calls = grouped[gene.pk]["calls"]
        candidates, alleles = _collect_diplotype_candidates(calls)

        interpretation = None
        interp_map = {row.diplotype: row for row in DiplotypeInterpretation.objects.filter(gene=gene)}
        for candidate in candidates:
            if candidate in interp_map:
                interpretation = interp_map[candidate]
                break

        phenotype = interpretation.phenotype if interpretation else None
        activity_score = interpretation.activity_score if interpretation else None
        matched_diplotype = interpretation.diplotype if interpretation else None

        guidelines, drug_specific = _match_guidelines(gene, drug, drug_label if drug is None else "")
        guidance_payload = [
            _guideline_payload(row, drug_specific=drug_specific, phenotype=phenotype)
            for row in guidelines
        ]
        for row in guidelines:
            evidence.append(_evidence_payload(row, drug_specific=drug_specific))

        total_for_gene = PharmacogeneGuideline.objects.filter(gene=gene).count()
        checked = {
            "gene": gene.symbol,
            "drug": drug_label or None,
            "guidelines_for_gene": total_for_gene,
            "drug_specific_matches": sum(1 for item in guidance_payload if item["drug_specific"]),
        }

        if guidelines:
            genes_with_guidance += 1
            if interpretation is None:
                note = (
                    f"Observed diplotype for {gene.symbol} did not match a published "
                    "DiplotypeInterpretation; phenotype and activity score could not be assigned "
                    "from curated mappings. Guidance below is shown at gene level."
                )
                warnings.append(
                    f"{gene.symbol}: no published diplotype interpretation matched the profile's "
                    "observed calls, so phenotype/activity score are unavailable."
                )
            elif not drug_specific:
                note = (
                    f"No {gene.symbol} guideline matched the requested drug; gene-level guidance "
                    "for this pharmacogene is shown and is NOT drug-specific."
                )
            else:
                note = f"Published guidance matched for {gene.symbol}."
            status = "guidance_found"
        else:
            note = (
                f"No pharmacogenomic guidance found for {gene.symbol}"
                + (f" and drug '{drug_label}'" if drug_label else "")
                + f". Checked {total_for_gene} guideline row(s) for this gene."
            )
            status = "no_guidance"

        findings.append(
            {
                "gene": gene.symbol,
                "gene_id": gene.pk,
                "gene_name": gene.name,
                "is_pharmacogene": gene.is_pharmacogene,
                "observed": _observed_summary(calls),
                "diplotype": matched_diplotype,
                "diplotype_candidates": candidates,
                "phenotype": phenotype,
                "activity_score": activity_score,
                "guidance": guidance_payload,
                "guidance_found": bool(guidelines),
                "drug_specific": drug_specific,
                "status": status,
                "checked": checked,
                "note": note,
            }
        )

    # ------------------------------------------------- secondary model signal
    model_version = None
    try:
        from ml.models.registry import get_active_version

        model_version = get_active_version("drug_response")
    except Exception:  # noqa: BLE001 - a missing/unmigrated registry must never break analysis
        model_version = None

    if model_version is not None:
        evidence.append(
            {
                "kind": "model_signal",
                "title": (
                    f"Secondary model signal — {model_version.model.name} v{model_version.version}"
                ),
                "snippet": (
                    "A trained drug-response model is registered. Results in this analysis come from a "
                    "deterministic evidence lookup against published guidance; the model is recorded for "
                    "provenance only and its output must never be read as clinical guidance."
                ),
                "source": "trained model",
                "url": "",
                "gene": "",
                "drug_name": drug_label,
                "evidence_level": "",
                "citation": model_version.limitations or "",
                "model_name": model_version.model.name,
                "model_version": model_version.version,
                "algorithm": model_version.algorithm,
                "metric_summary": model_version.metric_summary,
            }
        )

    # ------------------------------------------------------------- warnings
    analysis_genes = {gene.pk for gene in genes}
    if drug is not None:
        drug_genes = Gene.objects.filter(pgx_guidelines__drug=drug).distinct()
    elif drug_label:
        drug_genes = Gene.objects.filter(pgx_guidelines__drug_name__icontains=drug_label).distinct()
    else:
        drug_genes = Gene.objects.none()
    missing_symbols = sorted(g.symbol for g in drug_genes if g.pk not in analysis_genes)
    if missing_symbols:
        preview = ", ".join(missing_symbols[:20])
        suffix = ", …" if len(missing_symbols) > 20 else ""
        warnings.append(
            "This profile has no variant calls for pharmacogene(s) with guidance for this drug: "
            f"{preview}{suffix}. Their guidance could not be evaluated."
        )

    if not genes:
        warnings.append(
            "No variant call in this profile could be mapped to a known gene; no gene-level "
            "analysis was possible."
        )
    if not analysis_genes and profile.total_variants == 0:
        warnings.append("This genetic profile contains no variant calls.")
    if not drug_label:
        warnings.append(
            "No drug was specified, so any guidance shown is gene-level and not drug-specific."
        )
    if profile.status not in ("ready", "partial"):
        warnings.append(
            f"The profile status is '{profile.get_status_display()}'; results may be incomplete."
        )
    for finding in findings:
        if finding["observed"]["low_quality"]:
            warnings.append(
                f"{finding['gene']}: {len(finding['observed']['low_quality'])} call(s) have low or "
                "missing genotype quality; treat the observed alleles with caution."
            )

    # --------------------------------------------------------------- summary
    gene_count = len(genes_analysed)
    if not gene_count:
        summary = (
            "No gene in this profile could be mapped to a pharmacogene, so no genotype-guided "
            "recommendations could be derived."
        )
    else:
        summary = (
            f"Analysed {gene_count} gene(s) from {profile.total_variants} variant call(s)"
            + (f" against '{drug_label}'" if drug_label else "")
            + f". Published guidance matched for {genes_with_guidance} gene(s); "
            + f"{gene_count - genes_with_guidance} had no guidance."
        )
    if model_version is not None:
        summary += (
            f" A trained drug-response model ({model_version.model.name} "
            f"v{model_version.version}) is attached as a secondary model signal only."
        )

    coverage_note = (
        f"Analysed {gene_count} gene(s) from {profile.total_variants} variant call(s); "
        f"{genes_with_guidance} gene(s) matched published guidance."
    )[:255]

    method_parts = ["Deterministic evidence lookup against imported CPIC/PharmGKB guidance."]
    if model_version is not None:
        method_parts.append(
            f"Secondary drug-response model v{model_version.version} attached — model signal only, "
            "not clinical guidance."
        )
    method_note = " ".join(method_parts)[:255]

    return PharmacogenomicAnalysis.objects.create(
        profile=profile,
        user=user,
        drug=drug,
        drug_name_input=drug_label[:200],
        summary=summary,
        genes_analysed=genes_analysed,
        findings=findings,
        evidence=evidence,
        warnings=warnings,
        coverage_note=coverage_note,
        method_note=method_note,
        model_version=model_version,
    )


def explain_finding(finding: dict[str, Any]) -> str:
    """Return a human-readable one-liner summarising a single finding."""
    gene = finding.get("gene", "?")
    if finding.get("guidance_found"):
        phenotype = finding.get("phenotype")
        headline = f"{gene}: guidance available" + (f" ({phenotype})" if phenotype else "")
        if not finding.get("drug_specific"):
            headline += " — not drug-specific"
        return headline
    observed = finding.get("observed", {}).get("genotypes") or []
    detail = "; ".join(observed) if observed else "no observed genotype"
    return f"{gene}: no guidance found (observed {detail})"


def serialize_analysis(analysis: PharmacogenomicAnalysis) -> dict[str, Any]:
    """Serialise a saved analysis to a plain dict for the JSON API."""
    return {
        "id": analysis.pk,
        "profile": {"id": analysis.profile_id, "name": analysis.profile.name},
        "drug": (
            {"id": analysis.drug_id, "name": analysis.drug.name} if analysis.drug_id else None
        ),
        "drug_name_input": analysis.drug_name_input,
        "summary": analysis.summary,
        "genes_analysed": analysis.genes_analysed,
        "findings": analysis.findings,
        "evidence": analysis.evidence,
        "warnings": analysis.warnings,
        "coverage_note": analysis.coverage_note,
        "method_note": analysis.method_note,
        "model_version": (
            {
                "id": analysis.model_version_id,
                "name": analysis.model_version.model.name,
                "version": analysis.model_version.version,
            }
            if analysis.model_version_id
            else None
        ),
        "created_at": analysis.created_at.isoformat(),
    }
