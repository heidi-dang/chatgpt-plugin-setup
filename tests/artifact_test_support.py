"""Test-only deterministic protocol fixtures and real loopback TLS servers."""
import contextlib
import http.server
import os
from pathlib import Path
import ssl
import tempfile
import threading
from unittest.mock import patch
from test_artifact_network import make_certificate

@contextlib.contextmanager
def protocol_fixture(module, opener):
    # Pure in-memory responses only. Never use this helper for socket tests.
    # Exercise the real protocol/partial/cache processing without pickling a
    # callable or forking a multithreaded process. Lifecycle tests use TLS.
    def transfer(fd, artifact, offset, size, deadline, etag_fd=None, expected_etag=None, lease_fd=None):
        remaining = deadline - module._TRUE_MONOTONIC()
        return module._perform_transfer(fd, artifact, opener, offset, size,
                                        module.time.monotonic() + remaining,
                                        etag_fd, expected_etag)
    with patch.object(module, "_run_subprocess_worker", side_effect=transfer):
        yield

def fixture_resume(module, directory, artifact, opener, cache, **options):
    with protocol_fixture(module, opener):
        return module.resume(directory, artifact, None, cache, **options)

def fixture_acquire(module, directory, manifest, *, opener, **options):
    with protocol_fixture(module.resume, opener):
        return module.acquire_all(directory, manifest, **options)

def fixture_prepare(module, *args, opener, **options):
    with protocol_fixture(module.resume, opener):
        return module.prepare_authenticated(*args, **options)

@contextlib.contextmanager
def tls_server(handler):
    with tempfile.TemporaryDirectory() as tmp:
        cert, key = make_certificate(Path(tmp))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.dict(os.environ, {"SSL_CERT_FILE": str(cert)}):
                yield server.server_address[1]
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
