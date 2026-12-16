"""Print the Mermaid diagram of the compiled Sukoon Fiber LangGraph.

Compiles the real graph wiring with offline test doubles (no credentials, no
database/model calls) and prints LangGraph's own Mermaid rendering.

Usage: uv run python scripts/graph_mermaid.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from sukoon.fakes import FakeChatModel  # noqa: E402
from sukoon.graph import build_graph  # noqa: E402

REQUIRED_MERMAID_FRAGMENTS = (
    "ingress(ingress)",
    "triage(triage)",
    "check_outage(check_outage)",
    "check_tickets(check_tickets)",
    "fault(fault)",
    "status(status)",
    "refuse(refuse)",
    "billing(billing)",
    "__start__ --> ingress",
    "ingress -.-> refuse",
    "ingress -.-> status",
    "ingress -.-> triage",
    "triage -.-> billing",
    "triage -.-> check_outage",
    "triage -.-> check_tickets",
    "triage -.-> refuse",
    "triage -.-> status",
    "check_outage --> fault",
    "check_tickets --> fault",
    "fault --> outage_watch",
    "outage_watch --> __end__",
    "billing --> __end__",
    "status --> __end__",
    "refuse --> __end__",
)


class _UnusedRepository:
    """Placeholder: compilation never calls repository methods."""


def render_graph_mermaid() -> str:
    graph = build_graph(_UnusedRepository(), FakeChatModel())  # type: ignore[arg-type]
    return graph.get_graph().draw_mermaid()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    mermaid = render_graph_mermaid()
    missing = [fragment for fragment in REQUIRED_MERMAID_FRAGMENTS if fragment not in mermaid]
    if missing:
        print(f"Mermaid diagram is missing expected fragments: {missing}")
        return 1
    print(mermaid)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
