"""Static checks of the flow translations against the flow code.

The autouse fixture in conftest.py checks every flow result a test produces;
these tests also cover steps no test reaches and keep the three translation
files in step.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from .flow_translations import COMPONENT
from .flow_translations import placeholders
from .flow_translations import translations

FLOW_FILES = [COMPONENT / "config_flow.py", *sorted((COMPONENT / "flows").glob("*.py"))]
SECTIONS = ("config", "options", "selector", "issues", "exceptions", "entity")


def _flow_source() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in FLOW_FILES)


def _strings(node: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[tuple[str, ...], str]]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _strings(value, (*path, key))
    elif isinstance(node, str):
        yield path, node


def test_en_matches_strings() -> None:
    """translations/en.json is the copy of strings.json Home Assistant loads."""
    strings = translations("strings.json")
    english = translations("translations/en.json")
    for section in ("config", "options", "selector"):
        assert english[section] == strings[section], section


@pytest.mark.parametrize("section", SECTIONS)
def test_german_has_the_same_keys_and_placeholders(section: str) -> None:
    """Every English string has a German one with the same placeholders."""
    english = dict(_strings(translations("translations/en.json").get(section, {})))
    german = dict(_strings(translations("translations/de.json").get(section, {})))
    assert set(german) == set(english), set(german) ^ set(english)
    for path, text in english.items():
        assert placeholders(german[path]) == placeholders(text), ".".join(path)


def test_every_step_id_is_translated() -> None:
    """Each step the flow code shows has a title in config or options."""
    source = _flow_source()
    config_steps = translations("strings.json")["config"]["step"]
    option_steps = translations("strings.json")["options"]["step"]
    step_ids = set(re.findall(r'(?<!\w)step_id="(\w+)"', source))
    step_ids |= {step for step, _ in re.findall(r'_async_progress\(\s*"(\w+)",\s*"(\w+)"', source)}
    assert step_ids
    missing = {step for step in step_ids if step not in config_steps and step not in option_steps}
    assert not missing


def test_every_menu_option_is_a_translated_step() -> None:
    """Menus and their options name steps that exist and have a label.

    Home Assistant refuses a result whose step_id has no async_step_ method.
    """
    source = _flow_source()
    steps = translations("strings.json")["config"]["step"]
    for step_id, options in re.findall(r'step_id="(\w+)",\s*menu_options=\[([^\]]*)\]', source):
        assert f"async_step_{step_id}(" in source, step_id
        for option in re.findall(r'"(\w+)"', options):
            assert f"async_step_{option}(" in source, option
            assert option in steps[step_id]["menu_options"], f"{step_id}: {option}"
    # Menus whose options are built in code
    assert {"reconfigure_connection", "reconfigure_device_type", "reconfigure_api"} <= set(
        steps["reconfigure"]["menu_options"]
    )


def test_every_progress_action_is_translated() -> None:
    progress = translations("strings.json")["config"]["progress"]
    actions = {action for _, action in re.findall(r'_async_progress\(\s*"(\w+)",\s*"(\w+)"', _flow_source())}
    assert actions
    assert actions <= set(progress)


def test_every_abort_reason_is_translated() -> None:
    aborts = translations("strings.json")["config"]["abort"]
    reasons = set(re.findall(r'reason="(\w+)"', _flow_source()))
    assert reasons
    assert reasons <= set(aborts)


def test_every_error_is_translated() -> None:
    errors = translations("strings.json")["config"]["error"]
    source = _flow_source()
    keys = set(re.findall(r'errors\[[^\]]+\] = "(\w+)"', source))
    keys |= set(re.findall(r'error="(\w+)"', source))
    keys |= set(re.findall(r'return "(\w+)"\n', (COMPONENT / "flows" / "iot.py").read_text(encoding="utf-8")))
    validation = (COMPONENT / "helpers" / "validation.py").read_text(encoding="utf-8")
    keys |= set(re.findall(r'errors\["\w+"\] = "(\w+)"', validation))
    assert keys
    assert keys <= set(errors)


def test_every_model_has_a_label() -> None:
    """The model selector translates every KNOWN_DEVICES key."""
    from custom_components.kkt_kolbe.device_types import KNOWN_DEVICES

    for file in ("strings.json", "translations/de.json"):
        labels = translations(file)["selector"]["device_type"]["options"]
        assert set(KNOWN_DEVICES) | {"not_supported"} == set(labels), file


def test_endpoint_options_are_translated() -> None:
    from custom_components.kkt_kolbe.flows.common import API_ENDPOINTS

    for file in ("strings.json", "translations/de.json"):
        assert set(translations(file)["selector"]["api_endpoint"]["options"]) == set(API_ENDPOINTS)


def test_selector_option_keys_are_slugs() -> None:
    """hassfest only accepts lowercase slugs as translated option keys."""
    for file in ("strings.json", "translations/de.json"):
        for name, translated in translations(file)["selector"].items():
            for key in translated.get("options", {}):
                assert re.fullmatch(r"[a-z0-9-_]+", key), f"{file} selector.{name}: {key}"


def test_no_dead_translation_steps() -> None:
    """Steps that no longer exist in the code are not kept in the translations."""
    source = _flow_source()
    for step_id in translations("strings.json")["config"]["step"]:
        assert f"async_step_{step_id}(" in source, step_id


def test_flow_files_exist() -> None:
    assert all(Path(path).exists() for path in FLOW_FILES)


# The string rules hassfest applies (script/hassfest/translations.py)
_RE_TRANSLATION_KEY = re.compile(r"^(?!.+[_-]{2})(?![_-])[a-z0-9-_]+(?<![_-])$")
_RE_URL = re.compile(
    r"(((ftp|ftps|scp|http|https|mqtt|mqtts|socket|socks5):\/\/|www\.)"
    r"[a-z0-9]+([\-\.]{1}[a-z0-9]+)*\.[a-z]{2,5}(:[0-9]{1,5})?(\/.*)?)",
    re.IGNORECASE,
)
_RE_HTML = re.compile(r"<[a-z/][^>]*>", re.IGNORECASE)


@pytest.mark.parametrize("file", ["strings.json", "translations/en.json", "translations/de.json"])
@pytest.mark.parametrize("section", ["config", "options", "selector"])
def test_strings_follow_hassfest_rules(file: str, section: str) -> None:
    for path, text in _strings(translations(file)[section]):
        where = f"{file} {section}.{'.'.join(path)}"
        assert text == text.strip(), f"{where}: leading or trailing spaces"
        assert not _RE_URL.search(text), f"{where}: URL, use a placeholder"
        assert not _RE_HTML.search(text), f"{where}: HTML"
        assert not re.search(r"'{\w+}'", text), f"{where}: placeholder in single quotes"
        assert all(name.isidentifier() for name in placeholders(text)), where
        # Step, field, error and option keys are slugs (field names may be any string)
        keys = [key for i, key in enumerate(path) if i == 0 or path[i - 1] not in ("data", "data_description")]
        for key in keys:
            assert _RE_TRANSLATION_KEY.match(key), f"{where}: key {key}"
    for step in translations(file).get(section, {}).get("step", {}).values():
        for key in step.get("data_description", {}):
            assert key in step.get("data", {}), f"{file}: data_description {key} is not in data"
