#!/usr/bin/env python3
"""Local-only HTTPS Prometheus metrics server with sample BioETL data."""

import argparse
import secrets
import ssl
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent / "src"))

from prometheus_client import REGISTRY, Counter, Gauge, Histogram, generate_latest

RNG = secrets.SystemRandom()

# Create custom metrics matching BioETL schema
RECORDS_PROCESSED = Counter(
    "bioetl_records_processed_total",
    "Total records processed",
    ["pipeline", "run_id", "stage", "status"],
)

PROCESSING_TIME = Histogram(
    "bioetl_processing_duration_seconds", "Processing duration", ["pipeline", "stage"]
)

ERROR_RATE = Gauge("bioetl_error_rate", "Error rate", ["pipeline", "stage"])


class MetricsHandler(BaseHTTPRequestHandler):
    """HTTP handler for metrics endpoint."""

    def do_GET(self):
        """Handle GET requests."""
        if self.path == "/metrics":
            # Generate synthetic data
            self._generate_synthetic_metrics()

            metrics_output = generate_latest(REGISTRY)

            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(metrics_output)))
            self.end_headers()
            self.wfile.write(metrics_output)
        elif self.path == "/health":
            response = b'{"status":"healthy"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)
        else:
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Not Found")

    def _generate_synthetic_metrics(self):
        """Generate synthetic BioETL metrics."""
        pipelines = ["uniprot", "pubmed", "pubchem", "chembl"]
        run_id = f"run-{int(time.time() / 3600)}"  # Same run_id per hour
        stages = ["bronze", "silver", "gold"]

        for pipeline in pipelines:
            for stage in stages:
                # Increment counters with realistic numbers
                records = RNG.randint(100, 1000)
                RECORDS_PROCESSED.labels(
                    pipeline=pipeline, run_id=run_id, stage=stage, status="success"
                ).inc(records)

                # Small error rate
                if RNG.random() > 0.95:
                    RECORDS_PROCESSED.labels(
                        pipeline=pipeline, run_id=run_id, stage=stage, status="error"
                    ).inc(RNG.randint(1, 10))

                # Processing time
                PROCESSING_TIME.labels(pipeline=pipeline, stage=stage).observe(
                    RNG.uniform(0.5, 5.0)
                )

                # Error rate
                ERROR_RATE.labels(pipeline=pipeline, stage=stage).set(
                    RNG.uniform(0, 0.05)
                )

    def log_message(self, format, *args):
        """Suppress HTTP server logs."""
        del format, args


def main() -> None:
    """Start the loopback metrics server using the supplied TLS identity."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--certfile", required=True, type=Path, help="PEM certificate")
    parser.add_argument("--keyfile", required=True, type=Path, help="PEM private key")
    args = parser.parse_args()

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        context.load_cert_chain(args.certfile, args.keyfile, password="")
    except (OSError, ValueError) as exc:
        parser.error(f"Unable to load TLS certificate and private key: {exc}")

    with HTTPServer(("127.0.0.1", 8000), MetricsHandler) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        print("BioETL mock metrics on https://127.0.0.1:8000/metrics", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down...", flush=True)


if __name__ == "__main__":
    main()
