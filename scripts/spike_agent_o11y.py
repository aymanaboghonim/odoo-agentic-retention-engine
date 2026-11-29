"""Spike #190: does a metadata-only generation span show up in Grafana Agent Observability?

Sends one synthetic span with the attributes the engine's `aorte.llm.call` span already
exports (model, provider, operation, tokens, cost; no prompt or completion text), plus the
documented opt-in `agento11y.record=true` and the recommended `gen_ai.conversation.id` and
`gen_ai.agent.name`. It goes through plain OpenTelemetry OTLP/HTTP to the stack's normal
OTLP gateway, not through the engine's allowlist (which would drop the opt-in key).

    GRAFANA_OTLP_ENDPOINT=https://otlp-gateway-prod-us-east-2.grafana.net/otlp \
      uv run --no-sync python scripts/spike_agent_o11y.py send \
      --token-file ~/.config/aorte/grafana-otlp-token

    # then read the trace back from Tempo (Viewer token, stack URL from a private file)
    uv run --no-sync python scripts/spike_agent_o11y.py tempo --trace-id <id> \
      --stack-url-file ~/.config/aorte/grafana-stack-url \
      --read-token-file ~/.config/aorte/grafana-billing-read-token

Tokens are read from files and never printed. The data is synthetic.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections.abc import Mapping
from pathlib import Path
from urllib.request import Request, urlopen

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import SpanKind

SERVICE = "aorte-agent-o11y-spike"
AGENT = "aorte-proposal"
MODEL = "gpt-6-luna"  # the engine's model name (proposal_provider.MODEL); never called here
# Keys that would carry message text; the probe must never set them (data rule, ADR-0029).
CONTENT_KEYS = frozenset(
    {
        "gen_ai.input.messages",
        "gen_ai.output.messages",
        "gen_ai.system_instructions",
        "langfuse.observation.input",
        "langfuse.observation.output",
    }
)


def probe_attributes(conversation_id: str) -> dict[str, str | int | float | bool]:
    """The engine's generation metadata, plus the Agent Observability opt-in."""
    return {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "openai",
        "gen_ai.request.model": MODEL,
        "gen_ai.usage.input_tokens": 680,
        "gen_ai.usage.output_tokens": 120,
        "gen_ai.usage.cost": 0.000145,
        "gen_ai.conversation.id": conversation_id,
        "gen_ai.agent.name": AGENT,
        "agento11y.record": True,
    }


def _read(path: Path) -> str:
    return path.expanduser().read_text(encoding="utf-8").strip()


def send(endpoint: str, token: str, exporter: SpanExporter | None = None) -> tuple[str, bool]:
    """Export one span; returns (trace ID, export succeeded)."""
    inner = exporter or OTLPSpanExporter(
        endpoint=endpoint.rstrip("/") + "/v1/traces",
        headers={"Authorization": f"Basic {token}"},
        timeout=15,
    )
    results: list[bool] = []

    class Recording(SpanExporter):
        def export(self, spans):  # type: ignore[no-untyped-def]
            result = inner.export(spans)
            results.append(result is SpanExportResult.SUCCESS)
            return result

        def shutdown(self) -> None:
            inner.shutdown()

    provider = TracerProvider(
        resource=Resource({"service.name": SERVICE, "deployment.environment.name": "eval"})
    )
    provider.add_span_processor(SimpleSpanProcessor(Recording()))
    tracer = provider.get_tracer("aorte.spike")
    conversation = f"spike-{uuid.uuid4()}"
    with tracer.start_as_current_span(
        f"chat {MODEL}", kind=SpanKind.CLIENT, attributes=probe_attributes(conversation)
    ) as span:
        trace_id = format(span.get_span_context().trace_id, "032x")
    provider.shutdown()
    return trace_id, bool(results) and all(results)


def tempo_attributes(stack_url: str, read_token: str, trace_id: str) -> Mapping[str, object]:
    """Read the trace back through the Tempo data source proxy; returns the span attributes."""
    request = Request(
        f"{stack_url.rstrip('/')}/api/datasources/proxy/uid/grafanacloud-traces/api/traces/{trace_id}",
        headers={"Authorization": f"Bearer {read_token}", "Accept": "application/json"},
    )
    with urlopen(request, timeout=20) as response:  # noqa: S310 (https stack URL from a file)
        body = json.load(response)
    found: dict[str, object] = {}
    for batch in body.get("batches", []):
        for scope in batch.get("scopeSpans", []):
            for item in scope.get("spans", []):
                for attribute in item.get("attributes", []):
                    value = attribute.get("value", {})
                    found[attribute["key"]] = next(iter(value.values()), None)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("send")
    s.add_argument("--endpoint", default="https://otlp-gateway-prod-us-east-2.grafana.net/otlp")
    s.add_argument("--token-file", type=Path, required=True)
    t = sub.add_parser("tempo")
    t.add_argument("--trace-id", required=True)
    t.add_argument("--stack-url-file", type=Path, required=True)
    t.add_argument("--read-token-file", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "send":
        trace_id, ok = send(args.endpoint, _read(args.token_file))
        print(f"stage=send status={'ok' if ok else 'failed'} trace_id={trace_id}")
        return 0 if ok else 1
    found = tempo_attributes(_read(args.stack_url_file), _read(args.read_token_file), args.trace_id)
    keys = sorted(k for k in found if k.startswith(("gen_ai.", "agento11y.")))
    print(f"stage=tempo status={'ok' if keys else 'missing'} keys={','.join(keys)}")
    return 0 if keys else 1


if __name__ == "__main__":
    sys.exit(main())
