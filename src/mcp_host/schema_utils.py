"""Build a JSON Schema ``inputSchema`` from a Python callable's type annotations."""
from __future__ import annotations

import inspect
import types
from collections.abc import Callable
from typing import Any, Union, get_args, get_origin, get_type_hints


# Maps Python built-in types to JSON Schema type strings.
_PY_TO_JSON: dict[type, str] = {
    int: "integer",
    float: "number",
    str: "string",
    bool: "boolean",
}


def schema_from_handler(handler: Callable[..., Any]) -> dict[str, Any]:
    """Return a JSON Schema object describing the handler's keyword parameters."""
    if hasattr(handler, "__mcp_schema__"):
        return getattr(handler, "__mcp_schema__")
    sig = inspect.signature(handler)

    # get_type_hints() resolves string annotations (from __future__ import annotations).
    try:
        hints = get_type_hints(handler)
    except Exception:
        hints = {}

    properties: dict[str, Any] = {}
    required: list[str] = []

    for param_name, param in sig.parameters.items():
        if param.kind in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        ):
            continue

        annotation = hints.get(param_name, inspect.Parameter.empty)
        json_type_info = _annotation_to_json_type(annotation)
        prop: dict[str, Any] = {}
        prop.update(json_type_info)

        # Parameter is required if:
        # 1. It has no default value AND
        # 2. Its type is not Optional (X | None)
        is_optional = _is_optional_type(annotation)

        if param.default is not inspect.Parameter.empty:
            prop["default"] = param.default
        elif not is_optional:
            required.append(param_name)

        doc_desc = _extract_param_doc(handler, param_name)
        if doc_desc:
            prop["description"] = doc_desc

        properties[param_name] = prop

    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return schema


def _is_optional_type(annotation: Any) -> bool:
    """Check if annotation is Optional (X | None or Union[X, None])."""
    if annotation is inspect.Parameter.empty:
        return False
    origin = get_origin(annotation)
    is_union = origin is Union or isinstance(annotation, types.UnionType)
    if not is_union:
        return False
    args = get_args(annotation)
    return type(None) in args


def _annotation_to_json_type(annotation: Any) -> dict[str, Any]:
    if annotation is inspect.Parameter.empty:
        return {}

    origin = get_origin(annotation)

    # Handle both `Union[X, None]` (typing) and `X | None` (Python 3.10+ types.UnionType)
    is_union = origin is Union or isinstance(annotation, types.UnionType)
    if is_union:
        args = [a for a in get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return _annotation_to_json_type(args[0])
        return {}

    # Handle list[X]
    if origin is list:
        inner_args = get_args(annotation)
        result: dict[str, Any] = {"type": "array"}
        if inner_args:
            result["items"] = _annotation_to_json_type(inner_args[0])
        return result

    # Plain type
    json_type = _PY_TO_JSON.get(annotation)
    if json_type:
        return {"type": json_type}

    return {}


def _extract_param_doc(handler: Callable[..., Any], param_name: str) -> str | None:
    """Try to extract a one-line description for ``param_name`` from the docstring.

    Looks for ``param_name: description`` or ``param_name (type): description``
    style lines in the docstring body.
    """
    doc = inspect.getdoc(handler)
    if not doc:
        return None
    for line in doc.splitlines():
        stripped = line.strip()
        if stripped.startswith(f"{param_name}:") or stripped.startswith(f"{param_name} "):
            # Grab everything after the first colon on the line.
            if ":" in stripped:
                return stripped.split(":", 1)[1].strip() or None
    return None

