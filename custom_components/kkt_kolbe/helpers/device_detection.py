"""Device detection helpers for KKT Kolbe integration."""

from __future__ import annotations

import logging
from typing import Any

_LOGGER = logging.getLogger(__name__)


def detect_device_type_from_api(device: dict[str, Any]) -> tuple[str, str]:
    """Detect device type from Tuya API response.

    Uses multiple detection methods in order of accuracy:
    1. Tuya product_id match against KNOWN_DEVICES
    2. Device ID pattern matching
    3. Tuya category-based detection
    4. Keyword-based fallback

    Args:
        device: Device dict from Tuya API containing category, product_name,
                product_id, id, and name fields.

    Returns:
        Tuple of (device_type, internal_product_name)
        - device_type: Internal device key for entity lookup
        - internal_product_name: Product name for matching in KNOWN_DEVICES
    """
    from ..device_types import KNOWN_DEVICES
    from ..device_types import find_device_by_device_id
    from ..device_types import find_device_by_product_name

    tuya_category = device.get("category", "").lower()
    api_product_name = device.get("product_name", "Unknown Device")
    product_id = device.get("product_id", "")
    device_id = device.get("id", "")
    device_name = device.get("name", "").lower()

    _LOGGER.debug(
        "Device detection: product_id=%s, device_id=%s, category=%s, product_name=%s",
        product_id,
        device_id[:12] if device_id else "N/A",
        tuya_category,
        api_product_name,
    )

    # Method 1: Match by Tuya product_id (most accurate)
    if product_id:
        device_info = find_device_by_product_name(product_id)
        if device_info:
            for device_key, info in KNOWN_DEVICES.items():
                if product_id in info.get("product_names", []):
                    _LOGGER.debug("Detected device by product_id: %s (%s)", device_key, product_id)
                    return (device_key, product_id)

    # Method 2: Match by device_id pattern
    if device_id:
        device_info = find_device_by_device_id(device_id)
        if device_info:
            for device_key, info in KNOWN_DEVICES.items():
                device_ids = info.get("device_ids", [])
                product_names = info.get("product_names", [])
                # Check exact match
                if isinstance(device_ids, list) and device_id in device_ids:
                    product_name = (
                        str(product_names[0]) if isinstance(product_names, list) and product_names else device_key
                    )
                    _LOGGER.debug("Detected device by device_id: %s", device_key)
                    return (device_key, product_name)
                # Check pattern match
                patterns = info.get("device_id_patterns", [])
                if isinstance(patterns, list):
                    for pattern in patterns:
                        if isinstance(pattern, str) and device_id.startswith(pattern):
                            product_name = (
                                str(product_names[0])
                                if isinstance(product_names, list) and product_names
                                else device_key
                            )
                            _LOGGER.debug("Detected device by device_id pattern: %s (%s*)", device_key, pattern)
                            return (device_key, product_name)

    # Method 3: Category-based detection
    search_text = f"{api_product_name} {device_name}".lower()

    if tuya_category == "kfj":  # Oven category
        return ("eb8313hc_oven", "be8ooigdvjvy1q4a")
    elif tuya_category == "dcl":  # Cooktop category
        return ("ind7705hc_cooktop", "p8volecsgzdyun29")
    elif tuya_category == "yyj":  # Hood category
        if "easy" in search_text and "hcm" in search_text:
            return ("easy_hcm_hood", "xfw4ckzxljs4ncta")
        elif "solo" in search_text:
            return ("solo_hcm_hood", "bgvbvjwomgbisd8x")
        elif "ecco" in search_text:
            return ("ecco_hcm_hood", "gwdgkteknzvsattn")
        elif "flat" in search_text:
            return ("flat_hood", "luoxakxm2vm9azwu")
        elif "hermes" in search_text:
            return ("hermes_style_hood", "ypaixllljc2dcpae")
        else:
            return ("default_hood", "default_hood")

    # Method 4: Keyword-based fallback
    if any(kw in search_text for kw in ["oven", "backofen", "eb831", "elektroherd"]):
        return ("eb8313hc_oven", "be8ooigdvjvy1q4a")
    elif "ind" in search_text or "cooktop" in search_text or "kochfeld" in search_text:
        return ("ind7705hc_cooktop", "p8volecsgzdyun29")
    elif any(kw in search_text for kw in ["hood", "hermes", "style", "ecco", "solo", "hcm", "dunst", "abzug"]):
        if "easy" in search_text and "hcm" in search_text:
            return ("easy_hcm_hood", "xfw4ckzxljs4ncta")
        elif "solo" in search_text:
            return ("solo_hcm_hood", "bgvbvjwomgbisd8x")
        elif "ecco" in search_text:
            return ("ecco_hcm_hood", "gwdgkteknzvsattn")
        return ("default_hood", "default_hood")

    # Default: unknown
    return ("auto", api_product_name)


def detect_device_type_from_device_id(device_id: str) -> tuple[str, str, str]:
    """Detect device type from device_id only (for discovery without API).

    Uses device_id patterns from KNOWN_DEVICES to identify device type
    when no API data is available.

    Args:
        device_id: The Tuya device ID (20+ character alphanumeric string).

    Returns:
        Tuple of (device_type, product_name, friendly_name)
        - device_type: Internal device key
        - product_name: Product name for KNOWN_DEVICES lookup
        - friendly_name: Human-readable device name
    """
    from ..device_types import KNOWN_DEVICES

    if not device_id:
        return ("auto", "auto", "KKT Kolbe Device")

    # Check each known device for matches
    for device_key, info in KNOWN_DEVICES.items():
        device_ids = info.get("device_ids", [])
        product_names = info.get("product_names", [])
        friendly_name = str(info.get("name", device_key))

        # Check exact device_id match
        if isinstance(device_ids, list) and device_id in device_ids:
            product_name = str(product_names[0]) if isinstance(product_names, list) and product_names else device_key
            _LOGGER.debug("Detected device by exact device_id: %s", device_key)
            return (device_key, product_name, friendly_name)

        # Check device_id pattern match
        patterns = info.get("device_id_patterns", [])
        if isinstance(patterns, list):
            for pattern in patterns:
                if isinstance(pattern, str) and device_id.startswith(pattern):
                    product_name = (
                        str(product_names[0]) if isinstance(product_names, list) and product_names else device_key
                    )
                    _LOGGER.debug("Detected device by pattern %s*: %s", pattern, device_key)
                    return (device_key, product_name, friendly_name)

    # No match found
    return ("auto", "auto", "KKT Kolbe Device")


def friendly_type_for(device_type: str, fallback: str = "KKT Kolbe Device") -> str:
    """Return the model name of a KNOWN_DEVICES key, or the fallback."""
    from ..device_types import KNOWN_DEVICES

    info = KNOWN_DEVICES.get(device_type)
    return str(info.get("name", device_type)) if info else fallback


def is_kkt_api_device(device: dict[str, Any]) -> bool:
    """Whether a Tuya IoT Platform device looks like a KKT Kolbe appliance.

    Matches by name keywords or by the Tuya category of hoods, cooktops and
    ovens. Used by every IoT Platform path so they list the same devices.
    """
    text = f"{device.get('product_name', '')} {device.get('name', '')}".lower()
    category = str(device.get("category", "")).lower()
    return any(keyword in text for keyword in _API_KEYWORDS) or category in ("yyj", "dcl", "kfj")


_API_KEYWORDS = ("kkt", "kolbe", "range", "hood", "induction")
_SHARING_KEYWORDS = (
    "kkt",
    "kolbe",
    "hermes",
    "ecco",
    "solo",
    "flat",
    "easy",
    "ploom",
    "eb831",
    "backofen",
    "elektroherd",
)


def is_kkt_device(device: Any) -> tuple[bool, str | None]:
    """Check if a SmartLife (Tuya sharing) device is a KKT Kolbe device.

    Detection order: product_id in KNOWN_DEVICES, device_id (pattern), product
    name starting with "KKT", then appliance category plus name keywords.

    Returns:
        (True, device_type) for a known model, (True, None) for a KKT device
        of an unknown model, (False, None) otherwise.
    """
    from ..device_types import KNOWN_DEVICES

    product_id = getattr(device, "product_id", None)
    if product_id:
        for device_key, info in KNOWN_DEVICES.items():
            if product_id in info.get("product_names", []):
                return (True, device_key)

    device_id = getattr(device, "device_id", None)
    if device_id:
        device_type, _, _ = detect_device_type_from_device_id(device_id)
        if device_type != "auto":
            return (True, device_type)

    product_name = getattr(device, "product_name", "") or ""
    if product_name.upper().startswith("KKT"):
        _LOGGER.info("KKT device of unknown model: %s (product_id=%s)", product_name, product_id)
        return (True, None)

    if getattr(device, "category", None) in ("yyj", "dcl", "kfj"):
        search_text = f"{product_name} {getattr(device, 'name', '') or ''}".lower()
        if any(keyword in search_text for keyword in _SHARING_KEYWORDS):
            return (True, None)

    return (False, None)


def get_device_type_options() -> list[dict[str, str]]:
    """Generate device type options from KNOWN_DEVICES.

    Creates a sorted list of device options for UI selectors,
    organized by category with specific devices first and
    generic/default options last.

    Returns:
        List of dicts with 'value' and 'label' keys for selector options.
    """
    from ..const import CATEGORY_COOKTOP
    from ..const import CATEGORY_HOOD
    from ..const import CATEGORY_OVEN
    from ..device_types import KNOWN_DEVICES

    options: list[dict[str, str]] = []
    hoods: list[dict[str, str]] = []
    cooktops: list[dict[str, str]] = []
    ovens: list[dict[str, str]] = []
    default_options: list[dict[str, str]] = []

    for device_key, device_info in KNOWN_DEVICES.items():
        category = device_info.get("category", "")
        name = str(device_info.get("name", device_key))

        if device_key == "default_hood":
            default_options.append(
                {"value": device_key, "label": "Default Hood - Generic Range Hood (if model unknown)"}
            )
        elif category == CATEGORY_HOOD:
            hoods.append({"value": device_key, "label": name})
        elif category == CATEGORY_COOKTOP:
            cooktops.append({"value": device_key, "label": name})
        elif category == CATEGORY_OVEN:
            ovens.append({"value": device_key, "label": name})

    # Sort alphabetically
    hoods.sort(key=lambda x: x["label"])
    cooktops.sort(key=lambda x: x["label"])
    ovens.sort(key=lambda x: x["label"])

    # Build final list: specific hoods, cooktops, ovens, then defaults
    options.extend(hoods)
    options.extend(cooktops)
    options.extend(ovens)
    options.extend(default_options)

    return options


def detect_device_type_from_product_key(product_key: str, device_id: str = "") -> tuple[str, str]:
    """Detect device type from product key (from UDP discovery).

    Uses the product_key broadcast by Tuya devices to identify the device type.
    Falls back to device_id pattern matching if product_key doesn't match.

    Args:
        product_key: The productKey from UDP broadcast.
        device_id: Optional device ID for fallback pattern matching.

    Returns:
        Tuple of (device_type, friendly_name)
    """
    from ..device_types import KNOWN_DEVICES

    if not product_key:
        # Try device_id fallback
        if device_id:
            device_type, _, friendly_name = detect_device_type_from_device_id(device_id)
            return (device_type, friendly_name)
        return ("auto", "KKT Kolbe Device")

        # Check if product_key matches any known device's product_names
    for device_key, info in KNOWN_DEVICES.items():
        product_names = info.get("product_names", [])
        if isinstance(product_names, list) and product_key in product_names:
            friendly_name = str(info.get("name", device_key))
            _LOGGER.debug("Detected device by product_key: %s -> %s", product_key, friendly_name)
            return (device_key, friendly_name)

    # Try keyword-based detection from product_key
    product_lower = product_key.lower()

    if any(kw in product_lower for kw in ["oven", "backofen", "eb831", "elektroherd", "kfj"]):
        return ("eb8313hc_oven", "KKT Kolbe EB8313HC Oven")

    if "ind" in product_lower or "cooktop" in product_lower or "dcl" in product_lower:
        return ("ind7705hc_cooktop", "IND7705HC Induction Cooktop")

    if any(kw in product_lower for kw in ["hermes", "style", "hood", "yyj"]):
        return ("hermes_style_hood", "HERMES & STYLE Hood")

    if any(kw in product_lower for kw in ["solo", "ecco", "flat"]):
        if "solo" in product_lower:
            return ("solo_hcm_hood", "SOLO HCM Hood")
        elif "ecco" in product_lower:
            return ("ecco_hcm_hood", "ECCO HCM Hood")
        elif "flat" in product_lower:
            return ("flat_hood", "FLAT Hood")

    # Try device_id fallback
    if device_id:
        device_type, _, friendly_name = detect_device_type_from_device_id(device_id)
        if device_type != "auto":
            return (device_type, friendly_name)

    return ("auto", "KKT Kolbe Device")
