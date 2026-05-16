import json
import os
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

from .models import ColumnDigest, SourceCandidate


class RunArtifactWriter:
    def __init__(self, base_dir: str = ".runs/column") -> None:
        self.base_dir = base_dir

    def write_column_run(
        self,
        issue: str,
        date_from: date,
        date_to: date,
        raw_candidates: Iterable[SourceCandidate],
        selected_candidates: Iterable[SourceCandidate],
        digest: ColumnDigest,
        html: str,
        dedupe_report: Iterable[Dict[str, Any]] = None,
        model_payload: Optional[Dict[str, Any]] = None,
        model_response_raw: str = "",
        model_response_json: Optional[Dict[str, Any]] = None,
        model_error: str = "",
        publish_report: Optional[Dict[str, Any]] = None,
    ) -> str:
        run_dir = os.path.join(self.base_dir, safe_name(issue))
        os.makedirs(run_dir, exist_ok=True)
        raw_list = list(raw_candidates)
        selected_list = list(selected_candidates)
        self._write_json(
            run_dir,
            "raw_candidates.json",
            {
                "issue": issue,
                "date_from": date_from,
                "date_to": date_to,
                "count": len(raw_list),
                "by_source": _group_candidates(raw_list),
                "items": raw_list,
            },
        )
        self._write_json(
            run_dir,
            "selected_candidates.json",
            {
                "issue": issue,
                "date_from": date_from,
                "date_to": date_to,
                "count": len(selected_list),
                "items": selected_list,
            },
        )
        market_items = [
            item
            for item in raw_list
            if item.content_type == "market_snapshot" or item.source in {"money_market", "coingecko"}
        ]
        knowledge_items = [item for item in selected_list if item.content_type == "knowledge" or item.evergreen or item.source == "knowledge_cards"]
        dedupe_list = list(dedupe_report or [])
        self._write_json(
            run_dir,
            "market_snapshot.json",
            {
                "issue": issue,
                "date_from": date_from,
                "date_to": date_to,
                "count": len(market_items),
                "items": market_items,
            },
        )
        self._write_json(
            run_dir,
            "knowledge_cards.json",
            {
                "issue": issue,
                "date_from": date_from,
                "date_to": date_to,
                "count": len(knowledge_items),
                "items": knowledge_items,
            },
        )
        self._write_json(
            run_dir,
            "dedupe_report.json",
            {
                "issue": issue,
                "date_from": date_from,
                "date_to": date_to,
                "count": len(dedupe_list),
                "items": dedupe_list,
            },
        )
        if model_payload is not None:
            self._write_json(run_dir, "model_request.json", sanitize(model_payload))
        if model_response_raw:
            self._write_text(run_dir, "model_response_raw.txt", model_response_raw)
        if model_response_json is not None:
            self._write_json(run_dir, "model_response.json", model_response_json)
        self._write_json(run_dir, "digest.json", digest)
        self._write_text(run_dir, "preview.html", html)
        if publish_report is not None:
            self._write_json(run_dir, "publish_report.json", publish_report)
            self._write_text(run_dir, "publish_report.txt", format_publish_report(publish_report))
        self._write_json(
            run_dir,
            "manifest.json",
            {
                "issue": issue,
                "date_from": date_from,
                "date_to": date_to,
                "generated_by": digest.metadata.get("generated_by", ""),
                "model_error": model_error,
                "raw_candidates": len(raw_list),
                "selected_candidates": len(selected_list),
            },
        )
        return run_dir

    def write_publish_result(self, run_dir: str, result: Dict[str, Any]) -> None:
        self._write_json(run_dir, "publish_result.json", result)

    def _write_json(self, run_dir: str, filename: str, value: Any) -> None:
        with open(os.path.join(run_dir, filename), "w", encoding="utf-8") as handle:
            json.dump(to_jsonable(value), handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")

    def _write_text(self, run_dir: str, filename: str, value: str) -> None:
        with open(os.path.join(run_dir, filename), "w", encoding="utf-8") as handle:
            handle.write(value)
            if value and not value.endswith("\n"):
                handle.write("\n")


def to_jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if is_dataclass(value):
        return to_jsonable(asdict(value))
    if isinstance(value, dict):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    return value


def sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        sanitized = {}
        for key, item in value.items():
            lowered = str(key).lower()
            if any(secret in lowered for secret in ("api_key", "authorization", "password", "secret")):
                sanitized[key] = "[redacted]"
            else:
                sanitized[key] = sanitize(item)
        return sanitized
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    return value


def safe_name(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in value)


def _group_candidates(candidates: List[SourceCandidate]) -> Dict[str, List[SourceCandidate]]:
    grouped: Dict[str, List[SourceCandidate]] = {}
    for candidate in candidates:
        grouped.setdefault(candidate.source, []).append(candidate)
    return grouped


def format_publish_report(report: Dict[str, Any]) -> str:
    lines = [
        "发布前报告",
        "issue: %s" % report.get("issue", ""),
        "title: %s" % report.get("title", ""),
        "generated_by: %s" % report.get("generated_by", ""),
        "html_chars: %s" % report.get("html_chars", ""),
        "raw_candidates: %s" % report.get("raw_candidates", ""),
        "selected_candidates: %s" % report.get("selected_candidates", ""),
        "can_create_draft: %s" % report.get("can_create_draft", False),
    ]
    reasons = report.get("blocking_reasons") or []
    if reasons:
        lines.append("blocking_reasons:")
        lines.extend("- %s" % reason for reason in reasons)
    if report.get("preview_html"):
        lines.append("preview_html: %s" % report["preview_html"])
    sources = report.get("selected_by_source") or {}
    if sources:
        lines.append("selected_by_source:")
        for source, count in sorted(sources.items()):
            lines.append("- %s: %s" % (source, count))
    sections = report.get("sections") or []
    if sections:
        lines.append("sections:")
        for section in sections:
            lines.append("- %s: %s items" % (section.get("title", section.get("key", "")), section.get("items", 0)))
    return "\n".join(lines) + "\n"
