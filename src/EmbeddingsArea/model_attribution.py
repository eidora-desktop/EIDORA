"""Publication attribution from recorded model and package identities."""
from __future__ import annotations

from dataclasses import dataclass
import re

from shared.methods_report import _mapping


def model_zoo_url(repository: object) -> str:
    value = str(repository or "").strip().removeprefix("https://huggingface.co/").rstrip("/")
    # Internal package IDs and upstream repositories are not Model Zoo URLs.
    return f"https://huggingface.co/{value}" if re.fullmatch(r"EIDORA/[A-Za-z0-9_.-]+", value) else ""


@dataclass(frozen=True)
class ModelAttribution:
    name: str
    checkpoint: str
    source_revision: str
    source_url: str
    package_url: str
    package_version: str
    package_revision: str
    eidora_conversion: bool

    @classmethod
    def from_record(cls, name: str, record: dict) -> "ModelAttribution":
        metadata = _mapping(record.get("model_metadata"))
        source = _mapping(metadata.get("provenance"))
        package_url = model_zoo_url(metadata.get("package_repository"))
        return cls(
            str(source.get("original_name") or name),
            str(source.get("source_model") or source.get("base_model") or source.get("source_weights") or ""),
            str(source.get("source_revision") or ""),
            str(source.get("source_repository") or source.get("original_model_url") or ""),
            package_url, str(record.get("model_version") or ""),
            str(metadata.get("package_revision") or ""),
            bool(package_url or str(source.get("exporter_version") or "").startswith("eidora-onnx")),
        )

    def overview(self) -> tuple[tuple[str, str], ...]:
        rows = [("Model", self.name)]
        if self.checkpoint:
            rows.append(("Checkpoint", self.checkpoint))
        if self.eidora_conversion:
            package = f"[{self.package_url.removeprefix('https://huggingface.co/')}]({self.package_url})" if self.package_url else "EIDORA"
            rows.append(("ONNX package", package))
        return tuple(rows)

    def methods_suffix(self) -> str:
        if not self.eidora_conversion:
            return ""
        attribution = "ONNX package by EIDORA"
        if self.package_url:
            attribution = f"[{attribution}]({self.package_url})"
        return f", provided as an {attribution}"

    def details(self) -> tuple[tuple[str, str], ...]:
        return tuple((label, value) for label, value in (
            ("Upstream checkpoint", self.checkpoint), ("Upstream revision", self.source_revision),
            ("Upstream repository", self.source_url), ("ONNX package", self.package_url),
            ("ONNX package version", self.package_version), ("ONNX package revision", self.package_revision),
        ) if value)
