"""Context processors shared across every template."""
from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.urls import NoReverseMatch, reverse

#: Namespace -> (breadcrumb label, index URL name).  Drives the breadcrumb trail
#: rendered in the top navigation bar.
NAV_SECTIONS: dict[str, tuple[str, str]] = {
    "research": ("Research Workspace", "research:project_list"),
    "drugs": ("Drugs", "drugs:list"),
    "diseases": ("Diseases & Genes", "diseases:list"),
    "datasets": ("Datasets", "datasets:list"),
    "genomics": ("Genetic Profiles", "genomics:profile_list"),
    "pharmacogenomics": ("Pharmacogenomics", "pharmacogenomics:analyzer"),
    "interactions": ("Drug Interactions", "interactions:checker"),
    "adverse_reactions": ("Adverse Reactions", "adverse_reactions:analyzer"),
    "ai_engine": ("AI Analysis", "ai_engine:repurposing"),
    "reports": ("Reports", "reports:list"),
    "administration": ("Administration", "administration:home"),
    "accounts": ("Account", "accounts:profile"),
}

#: URL names that already represent their section landing page.
_SECTION_ROOTS = {"list", "home", "index", "dashboard", ""}


def _safe_reverse(name: str) -> str | None:
    try:
        return reverse(name)
    except NoReverseMatch:
        return None


def _breadcrumbs(request) -> list[dict]:
    """Home / Section / Page trail derived from the resolved URL."""
    if not request.user.is_authenticated:
        return []
    home = _safe_reverse("dashboard:home")
    crumbs: list[dict] = [{"label": "Dashboard", "url": home}]
    match = getattr(request, "resolver_match", None)
    if match is None:
        return [crumbs[-1] | {"url": None}]
    namespace = getattr(match, "namespace", "") or ""
    section = NAV_SECTIONS.get(namespace)
    if section is None or namespace == "dashboard":
        crumbs[-1]["url"] = None
        return crumbs

    label, url_name = section
    crumbs.append({"label": label, "url": _safe_reverse(url_name)})
    url_name = getattr(match, "url_name", "") or ""
    if url_name in _SECTION_ROOTS:
        crumbs[-1]["url"] = None
    else:
        crumbs.append({"label": url_name.replace("_", " ").title(), "url": None})
    return crumbs


def _research_status(request) -> dict | None:
    """Real, cached readiness signal for the top-bar research-status chip.

    Reflects the number of promoted (active) model versions — the platform's
    single most meaningful "is the AI stack ready" indicator. Never fabricated:
    an empty registry honestly reports "setup required".
    """
    if not request.user.is_authenticated:
        return None
    status = cache.get("generx:research-status")
    if status is None:
        try:
            from apps.ai_engine.models import MLModelVersion

            active = MLModelVersion.objects.filter(is_active=True).count()
        except Exception:  # noqa: BLE001 - registry unavailable before migrations
            active = 0
        status = {"active_models": active, "ready": active > 0}
        cache.set("generx:research-status", status, 60)
    return status


def platform_context(request):
    """Expose non-sensitive platform configuration to templates."""
    return {
        "PLATFORM_NAME": "GeneRx AI",
        "PLATFORM_TAGLINE": "Discover. Predict. Explain. Personalize.",
        "LLM_PROVIDER": settings.LLM_CONFIG.get("provider", "none"),
        "LLM_CONFIGURED": bool(
            settings.LLM_CONFIG.get("provider") not in ("", "none")
            and settings.LLM_CONFIG.get("api_key")
        ),
        "DEBUG_MODE": settings.DEBUG,
        "USER_THEME": request.user.theme if request.user.is_authenticated else "system",
        "BREADCRUMBS": _breadcrumbs(request),
        "RESEARCH_STATUS": _research_status(request),
    }
