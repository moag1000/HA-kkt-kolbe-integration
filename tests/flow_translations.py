"""Check that every flow result the integration returns is translated.

Home Assistant shows the raw key (or nothing) for a step, menu option,
progress text, error or abort reason without a translation, and fails to
render a text whose placeholder is not supplied. The autouse fixture in
conftest.py runs every config, options and subentry flow result of the
integration through check_flow_result, so a missing string fails the test
that produced the result.
"""

from __future__ import annotations

import json
import string
from collections.abc import Mapping
from functools import cache
from pathlib import Path
from typing import Any

from homeassistant.data_entry_flow import FlowResultType

COMPONENT = Path(__file__).parent.parent / "custom_components" / "kkt_kolbe"
TRANSLATION_FILES = ("strings.json", "translations/en.json", "translations/de.json")
DOMAIN = "kkt_kolbe"


@cache
def translations(file: str) -> dict[str, Any]:
    return json.loads((COMPONENT / file).read_text(encoding="utf-8"))


def placeholders(text: str) -> set[str]:
    """Return the {placeholder} names of a translation string."""
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def _section(file: str, path: tuple[str, ...]) -> Mapping[str, Any]:
    node: Any = translations(file)
    for key in path:
        node = node.get(key, {})
    return node if isinstance(node, Mapping) else {}


def _check_text(where: str, text: Any, supplied: Mapping[str, Any] | None) -> None:
    assert isinstance(text, str), f"{where}: missing"
    missing = placeholders(text) - set(supplied or {})
    assert not missing, f"{where}: placeholders {sorted(missing)} not supplied"


def _schema_fields(result: Mapping[str, Any]) -> list[str]:
    schema = result.get("data_schema")
    if schema is None:
        return []
    return [str(key) for key in schema.schema]


def check_flow_result(result: Mapping[str, Any], section: tuple[str, ...]) -> None:
    """Assert that a flow result of the integration is fully translated."""
    result_type = result["type"]
    supplied = result.get("description_placeholders") or {}
    for file in TRANSLATION_FILES:
        root = _section(file, section)
        steps = root.get("step", {})
        where = f"{file} {'.'.join(section)}"

        if result_type in (FlowResultType.FORM, FlowResultType.MENU, FlowResultType.SHOW_PROGRESS):
            step_id = result["step_id"]
            step = steps.get(step_id)
            assert isinstance(step, Mapping), f"{where}.step.{step_id}: missing"
            for key in ("title", "description"):
                if key in step:
                    _check_text(f"{where}.step.{step_id}.{key}", step[key], supplied)

        if result_type is FlowResultType.FORM:
            labels = step.get("data", {})
            for field in _schema_fields(result):
                assert field in labels, f"{where}.step.{step_id}.data.{field}: missing"
            for field, error in (result.get("errors") or {}).items():
                _check_text(f"{where}.error.{error} (field {field})", root.get("error", {}).get(error), {})

        elif result_type is FlowResultType.MENU:
            menu = step.get("menu_options", {})
            for option in result["menu_options"]:
                _check_text(f"{where}.step.{step_id}.menu_options.{option}", menu.get(option), supplied)

        elif result_type is FlowResultType.SHOW_PROGRESS:
            action = result["progress_action"]
            _check_text(f"{where}.progress.{action}", root.get("progress", {}).get(action), supplied)

        elif result_type is FlowResultType.ABORT:
            if result.get("translation_domain") not in (None, DOMAIN):
                continue  # Home Assistant's own abort reasons
            reason = result["reason"]
            _check_text(f"{where}.abort.{reason}", root.get("abort", {}).get(reason), supplied)
