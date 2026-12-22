"""scripts/spike_agent_o11y.py (#190). Hermetic: a fake exporter, no network."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import telemetry  # noqa: E402
from engine.proposal_provider import get_profile  # noqa: E402
from scripts import spike_agent_o11y as spike  # noqa: E402

# Keys the probe adds on top of the engine allowlist: the documented opt-in and the two
# recommended grouping keys (Agent Observability OpenTelemetry setup page).
AGENT_O11Y_ONLY = {"agento11y.record", "gen_ai.conversation.id", "gen_ai.agent.name"}


class Fake(SpanExporter):
    def __init__(self) -> None:
        self.spans: list[ReadableSpan] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.spans.extend(spans)
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None


def test_probe_is_metadata_only_and_matches_the_engine_span() -> None:
    attributes = spike.probe_attributes("spike-1")
    assert not set(attributes) & spike.CONTENT_KEYS  # never message text (ADR-0029)
    assert set(attributes) - AGENT_O11Y_ONLY <= set(telemetry.SPAN_ATTRIBUTES)
    assert attributes["agento11y.record"] is True
    assert spike.MODEL == get_profile("luna-low").model


def test_send_exports_one_client_span() -> None:
    fake = Fake()
    trace_id, ok = spike.send("https://example.test/otlp", "unused", exporter=fake)
    assert ok
    assert len(fake.spans) == 1
    span = fake.spans[0]
    assert format(span.context.trace_id, "032x") == trace_id
    assert span.resource.attributes["service.name"] == spike.SERVICE
    assert span.attributes is not None
    assert span.attributes["gen_ai.request.model"] == spike.MODEL
