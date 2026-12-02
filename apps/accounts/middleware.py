from django.shortcuts import redirect
from django.utils.deprecation import MiddlewareMixin


class RequireInitialPasswordChange(MiddlewareMixin):
    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.user.is_authenticated and request.user.must_change_password:
            if request.resolver_match.url_name not in {"password_change", "logout"} or request.resolver_match.namespace:
                return redirect("password_change")
        return None
