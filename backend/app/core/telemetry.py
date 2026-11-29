import logging
from urllib.parse import urlsplit, urlunsplit

from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry._logs import set_logger_provider
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk._logs import LoggerProvider, LoggingHandler
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Span
from opentelemetry.util.re import parse_env_headers
from sqlalchemy.engine import Engine

from app.core.config import settings

logger = logging.getLogger(__name__)

# The uptime monitor pings "/" every few minutes; tracing it would only add noise.
EXCLUDED_URLS = r"^https?://[^/]+/$"

_URL_ATTRIBUTES = ("http.target", "http.url", "url.full")


def _strip_query(url: str) -> str:
    return urlunsplit(urlsplit(url)._replace(query=""))


def redact_query_string(span: Span, scope: dict) -> None:
    """Query strings can carry secrets (e.g. the adoptant magic-link token), so they are never exported."""
    if not span.is_recording() or not scope.get("query_string"):
        return

    attributes = getattr(span, "attributes", None) or {}
    for key in _URL_ATTRIBUTES:
        value = attributes.get(key)
        if isinstance(value, str):
            span.set_attribute(key, _strip_query(value))
    if "url.query" in attributes:
        span.set_attribute("url.query", "[redacted]")


def setup_telemetry(app: FastAPI, engine: Engine) -> bool:
    """Exports traces, metrics and logs over OTLP/HTTP. Returns whether telemetry was enabled."""
    if not settings.OTEL_EXPORTER_OTLP_ENDPOINT:
        logger.info("Telemetry disabled | OTEL_EXPORTER_OTLP_ENDPOINT is not set")
        return False

    endpoint = settings.OTEL_EXPORTER_OTLP_ENDPOINT.rstrip("/")
    headers = parse_env_headers(settings.OTEL_EXPORTER_OTLP_HEADERS, liberal=True)
    resource = Resource.create({
        "service.name": settings.OTEL_SERVICE_NAME,
        "deployment.environment": settings.ENVIRONMENT,
    })

    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces", headers=headers))
    )
    trace.set_tracer_provider(tracer_provider)

    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[
            PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics", headers=headers))
        ],
    )
    metrics.set_meter_provider(meter_provider)

    logger_provider = LoggerProvider(resource=resource)
    logger_provider.add_log_record_processor(
        BatchLogRecordProcessor(OTLPLogExporter(endpoint=f"{endpoint}/v1/logs", headers=headers))
    )
    set_logger_provider(logger_provider)
    logging.getLogger().addHandler(LoggingHandler(level=logging.INFO, logger_provider=logger_provider))

    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=tracer_provider,
        meter_provider=meter_provider,
        server_request_hook=redact_query_string,
        excluded_urls=EXCLUDED_URLS,
        exclude_spans=["receive", "send"],
    )
    SQLAlchemyInstrumentor().instrument(
        engine=engine, tracer_provider=tracer_provider, meter_provider=meter_provider
    )

    logger.info(
        "Telemetry enabled | endpoint=%s service=%s environment=%s",
        urlsplit(endpoint).netloc,
        settings.OTEL_SERVICE_NAME,
        settings.ENVIRONMENT,
    )
    return True
