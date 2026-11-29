import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core import telemetry
from app.database import engine


@pytest.fixture
def traced_client():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    app = FastAPI()

    @app.get("/")
    def root():
        return {"ok": True}

    @app.get("/verify")
    def verify(token: str):
        return {"ok": True}

    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=provider,
        server_request_hook=telemetry.redact_query_string,
        excluded_urls=telemetry.EXCLUDED_URLS,
        exclude_spans=["receive", "send"],
    )
    return TestClient(app), exporter


def test_setup_telemetry_is_disabled_without_endpoint(monkeypatch):
    monkeypatch.setattr(telemetry.settings, "OTEL_EXPORTER_OTLP_ENDPOINT", "")

    assert telemetry.setup_telemetry(FastAPI(), engine) is False


def test_query_string_secrets_are_not_exported(traced_client):
    client, exporter = traced_client

    client.get("/verify?token=super-secret-token")

    spans = exporter.get_finished_spans()
    assert spans
    exported_values = [str(value) for span in spans for value in span.attributes.values()]
    assert not any("super-secret-token" in value for value in exported_values)
    assert any(value.endswith("/verify") for value in exported_values)


def test_root_health_check_is_not_traced(traced_client):
    client, exporter = traced_client

    client.get("/")
    client.head("/")

    assert exporter.get_finished_spans() == ()
