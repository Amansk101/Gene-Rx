"""Reusable access-control mixins and decorators."""
from __future__ import annotations

from functools import wraps

from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied


class CapabilityRequiredMixin(LoginRequiredMixin):
    """Class-based-view mixin enforcing a platform capability."""

    required_capability: str | None = None

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)
        if self.required_capability and not request.user.has_capability(self.required_capability):
            raise PermissionDenied(
                f"Your role ({request.user.get_role_display()}) does not include "
                f"the '{self.required_capability}' capability."
            )
        return super().dispatch(request, *args, **kwargs)


def capability_required(capability: str):
    """Function-view decorator enforcing a platform capability."""

    def decorator(view):
        @wraps(view)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login

                return redirect_to_login(request.get_full_path())
            if not request.user.has_capability(capability):
                raise PermissionDenied(
                    f"Your role ({request.user.get_role_display()}) does not include "
                    f"the '{capability}' capability."
                )
            return view(request, *args, **kwargs)

        return _wrapped

    return decorator
