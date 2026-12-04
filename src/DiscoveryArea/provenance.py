from __future__ import annotations

from typing import Mapping
from shared.methods_report import (
    PROVENANCE_SCHEMA_VERSION, CitationRecord, MethodsReport, MethodsReportExporter,
    citation_payloads, checksum_payload, deduplicate_citations, eidora_citation_payload,
    _citation_records, _mapping, _value, _humanize, _implementation_text, setting_rows,
    PCA_CITATION, author_year,
)
from EmbeddingsArea.model_attribution import ModelAttribution


class ProjectionProvenanceReportService:
    """Render immutable projection provenance as manuscript-friendly text."""

    def build(self, label: str, provenance: Mapping[str, object]) -> MethodsReport:
        if int(provenance.get("schema_version") or 0) != PROVENANCE_SCHEMA_VERSION:
            raise ValueError("This projection predates methods and citation provenance; rerun it to create a report.")
        method = _mapping(provenance.get("method"))
        embedding = _mapping(provenance.get("embedding"))
        selection = _mapping(provenance.get("selection"))
        normalization = _mapping(provenance.get("normalization"))
        parameters = _mapping(method.get("effective_parameters"))
        model_citations = _citation_records(embedding.get("citations"))
        method_citations = _citation_records(provenance.get("citations"))
        citations = deduplicate_citations([
            *[citation for citation in model_citations if citation.role == "model"],
            *[citation for citation in method_citations if citation.role != "software"],
            *[citation for citation in model_citations if citation.role != "model"],
            *[citation for citation in method_citations if citation.role == "software"],
        ])
        item_count = int(selection.get("item_count") or 0)
        model_name = str(embedding.get("model_name") or embedding.get("model_id") or "not recorded")
        if model_name in {"Imported", "Imported embeddings"}:
            model_name = "not recorded"
        attribution = ModelAttribution.from_record(model_name, embedding)
        model_name = attribution.name
        has_embedding = bool(embedding.get("model_name") or embedding.get("model_id") or embedding.get("preprocessing") or embedding.get("source"))
        method_name = str(method.get("name") or method.get("id") or "projection")
        if method.get("id") == "pca" and parameters.get("incremental"):
            method_name = "Incremental PCA"
        if has_embedding:
            model_references = [citation for citation in citations if citation.role == "model"]
            if model_name == "not recorded":
                prose = f"Embeddings for {item_count:,} items were used; the generating model was not recorded."
            elif embedding.get("source") == "import":
                prose = f"Imported embeddings for {item_count:,} items were attributed to {model_name}{author_year(model_references)}."
            else:
                prose = f"Embeddings for {item_count:,} items were generated using {model_name}{author_year(model_references)}{attribution.methods_suffix()}."
        else:
            prose = ""
        salient_keys = {
            "umap": ("metric", "n_neighbors", "min_dist"),
            "umap_05": ("metric", "n_neighbors", "min_dist"),
            "tsne": ("metric", "perplexity"),
            "opentsne": ("metric", "perplexity"),
            "pca": ("whiten",),
            "pacmap": ("distance", "n_neighbors", "mid_near_ratio", "further_ratio"),
            "trimap": ("distance", "n_inliers", "n_outliers", "n_random"),
            "mds": ("mode", "metric"),
        }.get(str(method.get("id")), ())
        salient_items = [(key, parameters[key]) for key in salient_keys if key in parameters]
        parameter_labels = {"metric": "distance", "n_neighbors": "neighbors", "min_dist": "minimum distance"}
        salient = ", ".join(f"{parameter_labels.get(key, key.replace('_', ' '))}={_value(value)}"
                            for key, value in salient_items)
        repeatability = str(method.get("repeatability") or "unknown")
        from EmbeddingsArea.provenance import preprocessing_summary, postprocessing_summary
        preparation = preprocessing_summary(embedding.get("preprocessing"))
        processing = postprocessing_summary(embedding.get("postprocessing"))
        if preparation or processing:
            prose += " " + " ".join(value for value in (preparation, processing) if value)
        if embedding.get("l2_normalized") is True and "L2-normalized" not in processing:
            prose += " Vectors were L2-normalized."
        if embedding.get("fusion"):
            prose += f" Input modalities were combined using {str(embedding['fusion']).replace('_', ' ')}."
        steps = method.get("derived_steps") or []
        for step in steps:
            if str(step).startswith("PCA pre-reduction"):
                prose += " The projection pipeline included " + str(step).rstrip(".") + "."
        if parameters.get("apply_pca") and not any(str(step).startswith("PCA pre-reduction") for step in steps):
            prose += " PCA preprocessing was enabled in the projection algorithm."
        method_references = [citation for citation in citations if citation.role in {"method", "algorithm"}]
        prose += (f" {'Embeddings' if has_embedding else f'Coordinates for {item_count:,} items'} were "
                  f"{'projected to two dimensions' if has_embedding else 'processed'} using {method_name}{author_year(method_references)}.")
        if salient:
            prose += f" Projection settings were {salient}."
        if method.get("id") in {"tsne", "opentsne"}:
            additional = ", ".join(f"{key.replace('_', ' ')}={_value(parameters[key])}"
                                   for key in ("learning_rate", "init", "early_exaggeration", "max_iter", "n_iter")
                                   if key in parameters)
            if additional:
                prose += f" Additional t-SNE settings were {additional}."
        application = "EIDORA" + (f" {provenance['eidora_version']}" if provenance.get("eidora_version") else "")
        prose += f" Analysis and visualization used {application}."
        prose = prose.strip()
        if any(isinstance(step, dict) and step.get("id") == "pca" for step in embedding.get("postprocessing") or []):
            citations = deduplicate_citations([*citations, CitationRecord.from_payload(PCA_CITATION)])

        rows: list[tuple[str, str]] = []
        overview = list(attribution.overview()) if has_embedding else []
        overview.extend([("Projection", method_name + (f" · {salient}" if salient else "")),
                         ("Projection input", f"{item_count:,} items")])
        if preparation or processing:
            overview.append(("Preparation", " ".join(value for value in (preparation, processing) if value)))
        if embedding.get("l2_normalized") is True and "L2-normalized" not in processing:
            overview.append(("Normalization", "L2"))
        if embedding.get("fusion"):
            overview.append(("Modality combination", str(embedding['fusion']).replace('_', ' ')))
        if has_embedding:
            rows.append(("Embedding model", model_name))
        rows.append(("Projection method", method_name))
        rows.extend((_humanize(key), _value(value)) for key, value in parameters.items())
        requested = _mapping(method.get("requested_parameters"))
        for key, value in requested.items():
            if key not in parameters or value != parameters[key]:
                rows.append((f"Requested / {_humanize(key)}", _value(value)))
        for step in method.get("derived_steps", []) if isinstance(method.get("derived_steps"), list) else []:
            rows.append(("Derived step", str(step)))
        if embedding.get("parameters"):
            rows.extend(setting_rows("Embedding run settings", embedding["parameters"]))
        preprocessing = embedding.get("preprocessing")
        if preprocessing:
            rows.extend(setting_rows("Embedding preprocessing", preprocessing))
        postprocessing = embedding.get("postprocessing")
        if postprocessing:
            rows.extend(setting_rows("Embedding postprocessing", postprocessing))
        filter_snapshot = _mapping(selection.get("filter"))
        if filter_snapshot:
            rows.append(("Filter", str(filter_snapshot.get("label") or "Recorded filter")))
            filter_label = str(filter_snapshot.get("label") or "Recorded filter")
            overview.append(("Selection before projection", filter_label))
            prose += f" The projection input was selected using the filter “{filter_label}”."
            if filter_snapshot.get("rules"):
                rows.extend(setting_rows("Projection input filter", filter_snapshot["rules"]))

        reproducibility = [
            ("EIDORA version", str(provenance.get("eidora_version") or "not recorded")),
            ("Projection implementation", _implementation_text(method)),
        ]
        if has_embedding:
            reproducibility.extend([
                ("Embedding model", model_name),
                *attribution.details(),
                ("Model package fingerprint", str(embedding.get("package_fingerprint") or "not recorded")),
                ("Embedding input signature", str(embedding.get("input_signature") or "not recorded")),
                ("Execution providers", _value(embedding.get("execution_providers") or []) or "not recorded"),
                ("Final execution mode", str(embedding.get("final_execution_mode") or "not recorded")),
            ])
        reproducibility.extend([
            ("Item count", f"{item_count:,}"),
            ("Item checksum", str(selection.get("metadata_checksum") or "not recorded")),
            ("Repeatability", repeatability.replace("_", " ")),
            ("Coordinate normalization", _value(normalization) if normalization else "not recorded"),
        ])
        warnings = tuple(str(value) for value in provenance.get("missing", []) if str(value).strip())
        if has_embedding and model_name == "not recorded":
            warnings = (*warnings, "The generating model was not recorded.")
        caption_model = f"{model_name} " if model_name != "not recorded" else ""
        return MethodsReport(
            title=f"{label} — Methods and Citations",
            methods_text=prose,
            parameter_rows=tuple(rows),
            references=citations,
            reproducibility_rows=tuple(reproducibility),
            warnings=warnings,
            scope=f"Projection: {label} and its source embeddings" if has_embedding else f"Projection: {label}",
            overview_rows=tuple(overview),
            caption_summary=(f"{method_name} projection of {caption_model}embeddings for {item_count:,} items."
                             if has_embedding else f"{method_name} coordinates for {item_count:,} items."),
        )

    save_pair = staticmethod(MethodsReportExporter.save_pair)
