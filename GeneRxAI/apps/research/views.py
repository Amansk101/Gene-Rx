"""Research workspace views: projects, notes and saved analyses."""
from __future__ import annotations

import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import ResearchProjectForm
from .models import ResearchNote, ResearchProject

logger = logging.getLogger("generx.research")


def _can_manage(project, user) -> bool:
    """Only the owner (or an administrator) may modify a project."""
    return project.owner_id == user.pk or bool(getattr(user, "is_administrator", False))


@login_required
def project_list(request):
    user = request.user
    status = (request.GET.get("status") or "").strip()
    query = (request.GET.get("q") or "").strip()

    base = ResearchProject.objects.select_related("owner").prefetch_related(
        "drugs", "diseases", "notes", "analyses", "reports"
    )

    # Pre-filter at the database level, then confirm with the model rule.
    visibility = Q(owner=user)
    if user.has_capability("view_public_data"):
        visibility |= Q(is_private=False)
    if user.has_capability("review_analyses"):
        visibility |= Q(is_private=True)

    visible = [project for project in base.filter(visibility) if project.can_view(user)]

    kpis = [
        {"label": "Total projects", "value": len(visible), "icon": "bi-journal-medical"},
        {
            "label": "Active",
            "value": sum(1 for p in visible if p.status == ResearchProject.Status.ACTIVE),
            "icon": "bi-play-circle",
        },
        {
            "label": "Under review",
            "value": sum(1 for p in visible if p.status == ResearchProject.Status.UNDER_REVIEW),
            "icon": "bi-clipboard2-pulse",
        },
        {
            "label": "Completed",
            "value": sum(1 for p in visible if p.status == ResearchProject.Status.COMPLETED),
            "icon": "bi-check2-circle",
        },
    ]

    projects = visible
    if query:
        needle = query.lower()
        projects = [
            p
            for p in projects
            if needle in p.title.lower() or needle in (p.objective or "").lower()
        ]
    if status in ResearchProject.Status.values:
        projects = [p for p in projects if p.status == status]

    context = {
        "projects": projects,
        "kpis": kpis,
        "statuses": ResearchProject.Status.choices,
        "active_status": status,
        "query": query,
        "page_title": "Research Workspace",
        "page_subtitle": "Projects, notes and saved analyses",
    }
    return render(request, "research/project_list.html", context)


@login_required
def project_create(request):
    form = ResearchProjectForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        project = form.save(commit=False)
        project.owner = request.user
        project.save()
        form.save_m2m()
        messages.success(request, "Research project created.")
        return redirect("research:project_detail", pk=project.pk)
    return render(
        request,
        "research/project_form.html",
        {
            "form": form,
            "is_edit": False,
            "page_title": "New research project",
            "page_subtitle": "Define your research question and scope",
        },
    )


@login_required
def project_detail(request, pk):
    project = get_object_or_404(
        ResearchProject.objects.select_related("owner").prefetch_related("drugs", "diseases"),
        pk=pk,
    )
    if not project.can_view(request.user):
        raise PermissionDenied("You do not have access to this project.")

    analyses = project.analyses.select_related("model_version").order_by("-created_at")
    comparisons = project.comparisons.select_related("disease").order_by("-created_at")
    reports = project.reports.select_related("analysis", "model_version").order_by("-created_at")
    notes = project.notes.select_related("author")

    context = {
        "project": project,
        "analyses": analyses,
        "comparisons": comparisons,
        "reports": reports,
        "notes": notes,
        "can_manage": _can_manage(project, request.user),
        "page_title": project.title,
        "page_subtitle": f"Research project · {project.get_status_display()}",
    }
    return render(request, "research/project_detail.html", context)


@login_required
def project_edit(request, pk):
    project = get_object_or_404(ResearchProject, pk=pk)
    if not _can_manage(project, request.user):
        raise PermissionDenied("Only the project owner may edit this project.")

    form = ResearchProjectForm(request.POST or None, instance=project)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Project updated.")
        return redirect("research:project_detail", pk=project.pk)
    return render(
        request,
        "research/project_form.html",
        {
            "form": form,
            "is_edit": True,
            "project": project,
            "page_title": f"Edit — {project.title}",
            "page_subtitle": "Update project details",
        },
    )


@login_required
@require_POST
def project_delete(request, pk):
    project = get_object_or_404(ResearchProject, pk=pk)
    if not _can_manage(project, request.user):
        raise PermissionDenied("Only the project owner may delete this project.")
    title = project.title
    project.delete()
    messages.success(request, f'Project "{title}" was deleted.')
    return redirect("research:project_list")


@login_required
@require_POST
def note_create(request, pk):
    project = get_object_or_404(ResearchProject, pk=pk)
    if not project.can_view(request.user):
        raise PermissionDenied("You do not have access to this project.")

    title = (request.POST.get("title") or "").strip()
    body = (request.POST.get("body") or "").strip()
    if not body:
        messages.error(request, "A note body is required.")
    else:
        ResearchNote.objects.create(
            project=project,
            author=request.user,
            title=title[:200],
            body=body,
        )
        messages.success(request, "Note added.")
    return redirect("research:project_detail", pk=project.pk)
