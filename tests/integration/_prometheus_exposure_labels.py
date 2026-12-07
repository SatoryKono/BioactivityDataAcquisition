"""Metric label discovery for Prometheus configuration tests."""

from pathlib import Path
import re

import yaml


def add_exposure_scrape_label(label_sets: dict[str, frozenset[str]]) -> None:
    """Add only the source label attached by the deployed scrape configuration."""
    scrape_config = yaml.safe_load(Path("grafana/prometheus.yml").read_text("utf-8"))
    for scrape in scrape_config["scrape_configs"]:
        for relabel in scrape.get("metric_relabel_configs", ()):
            if relabel.get("source_labels") != ["__name__"]:
                continue
            if relabel.get("target_label") != "exposure_source":
                continue
            metric_name_pattern = re.compile(relabel["regex"])
            for name, labels in label_sets.items():
                if metric_name_pattern.fullmatch(name):
                    label_sets[name] = labels | {"exposure_source"}
