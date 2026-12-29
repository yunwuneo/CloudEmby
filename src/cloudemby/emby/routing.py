"""Case-insensitive APIRoute and lowercase-normalized query parameter dependency for Emby."""

from __future__ import annotations

import re
from typing import Any

from fastapi import Request
from fastapi.routing import APIRoute

_TRUE_VALUES = frozenset({"true", "1", "yes", "on"})
_FALSE_VALUES = frozenset({"false", "0", "no", "off"})


class CaseInsensitiveAPIRoute(APIRoute):
    """APIRoute whose compiled URL regex matches case-insensitively.

    Only applied to Emby protocol routers so `/api/admin/*` and `/console/*`
    remain strictly case-sensitive. Extracted path parameter values preserve
    their original casing.
    """

    def __init__(self, path: str, endpoint: Any, **kwargs: Any) -> None:
        super().__init__(path, endpoint, **kwargs)
        pattern = self.path_regex.pattern
        if path != "/" and pattern.endswith("$") and not pattern.endswith(("/$", "/?$", ".*)$")):
            pattern = pattern[:-1] + "/?$"
        self.path_regex = re.compile(
            pattern,
            self.path_regex.flags | re.IGNORECASE,
        )


class EmbyQueryParams:
    """Case-insensitive wrapper around FastAPI/Starlette query parameters."""

    def __init__(self, request: Request) -> None:
        self._values: dict[str, list[str]] = {}
        for key, value in request.query_params.multi_items():
            lower_key = key.lower()
            self._values.setdefault(lower_key, []).append(value)

    def get(self, key: str, default: str | None = None) -> str | None:
        items = self._values.get(key.lower())
        if not items:
            return default
        value = items[0]
        return value if value != "" else default

    def get_int(self, key: str, default: int | None = None) -> int | None:
        raw = self.get(key)
        if raw is None:
            return default
        try:
            return int(raw.strip())
        except ValueError:
            return default

    def get_bool(self, key: str, default: bool | None = None) -> bool | None:
        raw = self.get(key)
        if raw is None:
            return default
        lowered = raw.strip().lower()
        if lowered in _TRUE_VALUES:
            return True
        if lowered in _FALSE_VALUES:
            return False
        return default

    def get_list(self, key: str) -> list[str]:
        items = self._values.get(key.lower())
        if not items:
            return []
        result: list[str] = []
        for raw in items:
            for part in raw.split(","):
                stripped = part.strip()
                if stripped:
                    result.append(stripped)
        return result

    def has(self, key: str) -> bool:
        return key.lower() in self._values

    def as_dict(self) -> dict[str, str]:
        return {k: v[0] for k, v in self._values.items() if v}


def get_emby_query(request: Request) -> EmbyQueryParams:
    """FastAPI dependency providing case-insensitive Emby query parameters."""
    return EmbyQueryParams(request)


def mount_case_insensitive_routes(
    target_app: Any,
    source_router: Any,
    *,
    prefix: str = "",
) -> None:
    """Register APIRoutes directly onto `target_app` with `CaseInsensitiveAPIRoute`.

    Bypasses FastAPI's lazy `_IncludedRouter` wrapper (introduced in FastAPI 0.170+)
    which performs case-sensitive prefix matching and caches case-sensitive compiled
    regexes for nested routes.
    """
    for route in source_router.routes:
        if isinstance(route, APIRoute):
            full_path = f"{prefix}{route.path}"
            target_app.router.add_api_route(
                full_path,
                route.endpoint,
                response_model=route.response_model,
                status_code=route.status_code,
                tags=route.tags,
                dependencies=route.dependencies,
                summary=route.summary,
                description=route.description,
                response_description=route.response_description,
                responses=route.responses,
                deprecated=route.deprecated,
                methods=list(route.methods) if route.methods else None,
                operation_id=route.operation_id,
                response_model_include=route.response_model_include,
                response_model_exclude=route.response_model_exclude,
                response_model_by_alias=route.response_model_by_alias,
                response_model_exclude_unset=route.response_model_exclude_unset,
                response_model_exclude_defaults=route.response_model_exclude_defaults,
                response_model_exclude_none=route.response_model_exclude_none,
                include_in_schema=False,
                response_class=route.response_class,
                name=route.name,
                route_class_override=CaseInsensitiveAPIRoute,
                callbacks=route.callbacks,
                openapi_extra=route.openapi_extra,
                generate_unique_id_function=route.generate_unique_id_function,
            )
        else:
            nested = getattr(route, "original_router", None)
            if nested is not None:
                include_ctx = getattr(route, "include_context", None)
                nested_prefix = getattr(include_ctx, "prefix", "") if include_ctx else ""
                mount_case_insensitive_routes(
                    target_app,
                    nested,
                    prefix=f"{prefix}{nested_prefix}",
                )
