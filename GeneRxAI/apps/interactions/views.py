"""Drug–drug interaction checker views."""
from __future__ import annotations

import json
import logging

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render

from apps.accounts.models import UserActivity
from apps.accounts.permissions import capability_required
from apps.drugs.models import Drug

from .services import check_interactions

logger = logging.getLogger("generx.interactions")

#: Upper bound on drugs accepted per request (keeps pair building bounded).
MAX_DRUGS = 20
#: How many drug names are offered in the multi-select (free-text covers the rest).
OPTION_LIMIT = 500


def _collect_items(request) -> list[str]:
    """Gather drug inputs from the multi-select and the comma-separated field."""
    items: list[str] = []
    text = (request.POST.get("drugs_text") or "").strip()
    if text:
        for chunk in text.replace(";", ",").split(","):
            name = chunk.strip()
            if name:
                items.append(name)
    items.extend(value for value in request.POST.getlist("drugs") if value.strip())
    return items


@login_required
@capability_required("run_analysis")
def checker(request):
    result = None
    raw_input = ""
    if request.method == "POST":
        items = _collect_items(request)
        raw_input = (request.POST.get("drugs_text") or "").strip()
        try:
            result = check_interactions(items, user=request.user)
        except Exception:  # pragma: no cover - defensive, never 500 the page
            logger.exception("Interaction check failed")
            result = {
                "resolved": [],
                "unresolved": [],
                "pairs": [],
                "warnings": ["The interaction check could not be completed."],
                "method_note": "",
                "counts": {"total_pairs": 0, "documented_pairs": 0, "undocumented_pairs": 0},
            }
        else:
            UserActivity.record(
                request.user,
                UserActivity.Action.ANALYSIS,
                f"Drug interaction check ({len(result['resolved'])} drugs)",
                resolved=len(result["resolved"]),
                pairs=result["counts"]["total_pairs"],
                documented=result["counts"]["documented_pairs"],
            )

    drug_options = Drug.objects.order_by("name").only("id", "name", "generic_name")[:OPTION_LIMIT]

    # Bounded set of resolved drugs that carry a real PubChem CID, used to show
    # their live 3D conformers next to the interaction result (max two viewers).
    structure_drugs = []
    if result:
        structure_drugs = [d for d in result["resolved"] if d.get("pubchem_cid")][:2]

    context = {
        "result": result,
        "raw_input": raw_input,
        "drug_options": drug_options,
        "has_any_drugs": bool(drug_options),
        "structure_drugs": structure_drugs,
        "max_drugs": MAX_DRUGS,
        "page_title": "Drug interactions",
        "page_subtitle": "Documented interaction records and databased severity",
    }
    return render(request, "interactions/checker.html", context)


@login_required
def api_check(request):
    """JSON endpoint: POST ``{"drugs": [...]}`` → interaction-check payload."""
    if not request.user.has_capability("run_analysis"):
        return JsonResponse(
            {"error": "Your role does not include the 'run_analysis' capability."}, status=403
        )
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)

    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    drugs = payload.get("drugs")
    if not isinstance(drugs, list) or not any(str(d).strip() for d in drugs):
        return JsonResponse(
            {"error": "Provide a non-empty 'drugs' list of names."}, status=400
        )
    if len(drugs) > MAX_DRUGS:
        return JsonResponse(
            {"error": f"At most {MAX_DRUGS} drugs may be checked at once."}, status=400
        )

    try:
        result = check_interactions(drugs, user=request.user)
    except Exception:  # pragma: no cover - defensive
        logger.exception("Interaction API check failed")
        return JsonResponse({"error": "The interaction check failed."}, status=500)

    UserActivity.record(
        request.user,
        UserActivity.Action.ANALYSIS,
        f"Drug interaction check via API ({len(result['resolved'])} drugs)",
        resolved=len(result["resolved"]),
        pairs=result["counts"]["total_pairs"],
        documented=result["counts"]["documented_pairs"],
    )
    return JsonResponse(result)
