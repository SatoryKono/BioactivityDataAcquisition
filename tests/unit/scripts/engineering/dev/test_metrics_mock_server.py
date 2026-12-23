"""Security regressions for the local HTTPS mock metrics entrypoint."""

from __future__ import annotations

import http.client
import http.server
import runpy
import shutil
import ssl
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import closing
from functools import partial
from pathlib import Path
from unittest.mock import MagicMock, Mock

import prometheus_client
import pytest

from scripts.engineering.common.repo_paths import resolve_repo_root

pytestmark = pytest.mark.unit

_SCRIPT = resolve_repo_root() / "scripts/engineering/dev/metrics_mock_server.py"


def _run_script(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", [str(_SCRIPT), *args])
    monkeypatch.setattr(sys, "path", sys.path.copy())
    runpy.run_path(str(_SCRIPT), run_name="__main__")


def _mock_metrics(monkeypatch: pytest.MonkeyPatch) -> None:
    for metric_type in ("Counter", "Gauge", "Histogram"):
        monkeypatch.setattr(prometheus_client, metric_type, Mock())


def test_mock_metrics_command_binds_only_ipv4_loopback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http_server = MagicMock()
    context_factory = Mock()
    server = http_server.return_value.__enter__.return_value
    socket = server.socket
    context = context_factory.return_value
    wrapped_socket = context.wrap_socket.return_value

    def assert_wrapped_socket() -> None:
        assert server.socket is wrapped_socket

    server.serve_forever.side_effect = assert_wrapped_socket

    monkeypatch.setattr(http.server, "HTTPServer", http_server)
    monkeypatch.setattr(ssl, "SSLContext", context_factory)
    _mock_metrics(monkeypatch)

    _run_script(monkeypatch, "--certfile", "cert.pem", "--keyfile", "key.pem")

    assert http_server.call_args.args[0] == ("127.0.0.1", 8000)
    context_factory.assert_called_once_with(ssl.PROTOCOL_TLS_SERVER)
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2
    context.load_cert_chain.assert_called_once_with(
        Path("cert.pem"), Path("key.pem"), password=""
    )
    context.wrap_socket.assert_called_once_with(socket, server_side=True)
    server.serve_forever.assert_called_once_with()


@pytest.mark.parametrize("missing_argument", ["--certfile", "--keyfile"])
def test_mock_metrics_requires_both_tls_paths(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    missing_argument: str,
) -> None:
    _mock_metrics(monkeypatch)
    http_server = Mock()
    monkeypatch.setattr(http.server, "HTTPServer", http_server)
    supplied_argument = (
        "--keyfile" if missing_argument == "--certfile" else "--certfile"
    )

    with pytest.raises(SystemExit) as exc:
        _run_script(monkeypatch, supplied_argument, "unused.pem")

    assert exc.value.code == 2
    assert missing_argument in capsys.readouterr().err
    http_server.assert_not_called()


@pytest.mark.parametrize("create_invalid_files", [False, True])
def test_mock_metrics_rejects_invalid_tls_before_binding(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    create_invalid_files: bool,
) -> None:
    certfile = tmp_path / "cert.pem"
    keyfile = tmp_path / "key.pem"
    if create_invalid_files:
        certfile.write_text("invalid certificate", encoding="utf-8")
        keyfile.write_text("invalid key", encoding="utf-8")
    _mock_metrics(monkeypatch)
    http_server = Mock()
    monkeypatch.setattr(http.server, "HTTPServer", http_server)

    with pytest.raises(SystemExit) as exc:
        _run_script(monkeypatch, "--certfile", str(certfile), "--keyfile", str(keyfile))

    assert exc.value.code == 2
    assert "Unable to load TLS certificate and private key" in capsys.readouterr().err
    http_server.assert_not_called()


@pytest.fixture
def tls_identity(tmp_path: Path) -> Iterator[tuple[Path, Path]]:
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("OpenSSL CLI is required to generate a disposable test certificate")
    certfile = tmp_path / "cert.pem"
    keyfile = tmp_path / "key.pem"
    try:
        subprocess.run(
            [
                openssl,
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-keyout",
                str(keyfile),
                "-out",
                str(certfile),
                "-subj",
                "/CN=127.0.0.1",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        yield certfile, keyfile
    finally:
        keyfile.unlink(missing_ok=True)
        certfile.unlink(missing_ok=True)


def test_mock_metrics_serves_verified_https_and_rejects_plaintext(
    monkeypatch: pytest.MonkeyPatch, tls_identity: tuple[Path, Path]
) -> None:
    certfile, keyfile = tls_identity
    registry = prometheus_client.CollectorRegistry()
    monkeypatch.setattr(prometheus_client, "REGISTRY", registry)
    for metric_type in ("Counter", "Gauge", "Histogram"):
        constructor = getattr(prometheus_client, metric_type)
        monkeypatch.setattr(
            prometheus_client, metric_type, partial(constructor, registry=registry)
        )

    real_http_server = http.server.HTTPServer

    def create_server(address, handler):
        assert address == ("127.0.0.1", 8000)
        # Use a free port to allow independent test workers and local dev servers.
        server = real_http_server((address[0], 0), handler)
        serve = server.serve_forever

        def exercise_tls() -> None:
            assert isinstance(server.socket, ssl.SSLSocket)
            assert server.socket.getsockname()[0] == "127.0.0.1"
            assert server.socket.context.minimum_version == ssl.TLSVersion.TLSv1_2
            worker = threading.Thread(target=serve, daemon=True)
            worker.start()
            try:
                _check_endpoints(server.server_port, certfile)
            finally:
                server.shutdown()
                worker.join(timeout=5)
            assert not worker.is_alive()

        server.serve_forever = exercise_tls
        return server

    monkeypatch.setattr(http.server, "HTTPServer", create_server)
    _run_script(monkeypatch, "--certfile", str(certfile), "--keyfile", str(keyfile))


def _check_endpoints(port: int, certfile: Path) -> None:
    trusted = ssl.create_default_context(cafile=str(certfile))
    trusted.maximum_version = ssl.TLSVersion.TLSv1_2
    with closing(
        http.client.HTTPSConnection("127.0.0.1", port, context=trusted, timeout=5)
    ) as client:
        client.connect()
        assert isinstance(client.sock, ssl.SSLSocket)
        assert client.sock.version() == "TLSv1.2"
        client.request("GET", "/health")
        response = client.getresponse()
        assert response.status == 200
        assert response.read() == b'{"status":"healthy"}'
        client.request("GET", "/metrics")
        response = client.getresponse()
        assert response.status == 200
        assert b"bioetl_records_processed_total" in response.read()

    untrusted = ssl.create_default_context()
    with closing(
        http.client.HTTPSConnection("127.0.0.1", port, context=untrusted, timeout=5)
    ) as client:
        with pytest.raises(ssl.SSLCertVerificationError):
            client.connect()

    with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as client:
        with pytest.raises(OSError):
            client.request("GET", "/health")
            client.getresponse()
