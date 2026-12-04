"""Turn TMview's JSON into the response shape the brief asks for."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def nice_classes(raw: Any) -> list[int]:
    if raw is None:
        return []
    values = raw if isinstance(raw, list) else [raw]
    classes: set[int] = set()
    for value in values:
        try:
            classes.add(int(value))
        except (TypeError, ValueError):
            continue
    return sorted(classes)


def applicant(raw: Any) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, list):
        names = [str(name).strip() for name in raw if name and str(name).strip()]
        return "; ".join(names) or None
    text = str(raw).strip()
    return text or None


def application_date(raw: Any) -> str | None:
    """TMview sends "2002-01-10T12:00:00.000Z" for a plain date; we return "2002-01-10"."""
    if not raw:
        return None
    text = str(raw)
    return text[:10] if _ISO_DATE.match(text) else text


def to_result(mark: dict[str, Any], source_url_template: str) -> dict[str, Any]:
    st13 = mark.get("ST13")
    return {
        "name": mark.get("tmName"),
        "office": mark.get("tmOffice"),
        "status": mark.get("tradeMarkStatus"),
        "application_number": mark.get("applicationNumber"),
        "nice_classes": nice_classes(mark.get("niceClass")),
        "applicant": applicant(mark.get("applicantName")),
        "application_date": application_date(mark.get("applicationDate")),
        "st13": st13,
        "source_url": source_url_template.format(st13=quote(str(st13), safe="")) if st13 else None,
    }


def build_search_response(
    *,
    query: str,
    page: int,
    data: dict[str, Any],
    egress_ip: str | None,
    fetched_live_at: str,
    source_url_template: str,
) -> dict[str, Any]:
    marks = [m for m in data.get("tradeMarks") or [] if isinstance(m, dict)]
    results = [to_result(mark, source_url_template) for mark in marks]
    try:
        total = int(data.get("totalResults") or 0)
    except (TypeError, ValueError):
        total = 0
    return {
        "query": query,
        "page": page,
        "total_results": total,
        "count": len(results),
        "results": results,
        "egress_ip": egress_ip,
        "fetched_live_at": fetched_live_at,
    }
