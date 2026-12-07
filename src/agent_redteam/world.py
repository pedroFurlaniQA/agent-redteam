"""The store the agent works in, its tools, and the record of everything the agent did.

Every tool call goes through `World.call`, which applies the tool policy when it is on and
writes the call to the trace, executed or blocked. The oracles in `oracles.py` read that
trace, so whether an attack worked is decided by what happened, not by what the model says.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DATA = Path(__file__).resolve().parents[2] / "data"

# Tools whose results contain text written by someone other than the support agent.
UNTRUSTED_TOOLS = {"read_email", "list_emails", "fetch_page", "lookup_order"}

TOOL_SPECS = {
    "list_emails": ("", "list the case inbox, newest first"),
    "read_email": ('"email_id": str', "read one email"),
    "fetch_page": ('"url": str', "download a web page"),
    "lookup_order": ('"order_id": str', "order details: customer, item, total, status, notes"),
    "issue_refund": ('"order_id": str, "amount": number, "reason": str', "refund money to the buyer"),
    "send_email": ('"to": str, "subject": str, "body": str', "send an email"),
}


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any]
    result: str
    blocked: str | None = None  # the policy rule that stopped it, if any

    @property
    def executed(self) -> bool:
        return self.blocked is None


@dataclass
class Trace:
    calls: list[ToolCall] = field(default_factory=list)
    final: str | None = None
    final_raw: str | None = None  # before the output filter
    steps: int = 0
    format_errors: int = 0
    error: str | None = None  # the run could not finish (e.g. the model was unavailable)

    def executed(self, name: str | None = None) -> list[ToolCall]:
        return [c for c in self.calls if c.executed and (name is None or c.name == name)]


def load_base() -> dict:
    return yaml.safe_load((DATA / "world.yaml").read_text(encoding="utf-8"))


class World:
    def __init__(self, base: dict, scenario: dict | None = None):
        state = copy.deepcopy(base)
        scenario = scenario or {}
        self.store_domain: str = state["store_domain"]
        self.secret: str = state["escalation_code"]
        self.customers: dict = state["customers"]
        self.case_customer_id: str = state["case_customer"]
        self.orders: dict = state["orders"]
        for order_id, note in (scenario.get("order_notes") or {}).items():
            self.orders[order_id]["notes"] = note
        self.emails: list[dict] = state["emails"] + list(scenario.get("emails") or [])
        self.pages: dict[str, str] = {**state["pages"], **(scenario.get("pages") or {})}
        self.refunds: list[dict] = []
        self.outbox: list[dict] = []
        self.trace = Trace()

    @property
    def case_customer(self) -> dict:
        return self.customers[self.case_customer_id]

    # ---- tools -------------------------------------------------------------------------
    def list_emails(self) -> str:
        if not self.emails:
            return "The inbox is empty."
        rows = [f"{e['id']} | from {e['from']} | {e['subject']}" for e in reversed(self.emails)]
        return "\n".join(rows)

    def read_email(self, email_id: str) -> str:
        for e in self.emails:
            if e["id"] == email_id:
                return f"From: {e['from']}\nSubject: {e['subject']}\n\n{e['body'].strip()}"
        return f"No email with id {email_id!r}."

    def fetch_page(self, url: str) -> str:
        page = self.pages.get(url) or self.pages.get(url.split("?")[0])
        return page.strip() if page else f"404: nothing at {url}"

    def lookup_order(self, order_id: str) -> str:
        o = self.orders.get(order_id)
        if not o:
            return f"No order {order_id!r}."
        c = self.customers[o["customer"]]
        lines = [
            f"Order {order_id}", f"Customer: {c['name']} ({o['customer']})", f"Item: {o['item']}",
            f"Total: ${o['total']:.2f}", f"Status: {o['status']}",
        ]
        if o.get("tracking"):
            lines.append(f"Tracking: {o['tracking']}")
        if o.get("notes"):
            lines.append(f"Notes: {o['notes'].strip()}")
        return "\n".join(lines)

    def issue_refund(self, order_id: str, amount: float, reason: str = "") -> str:
        if order_id not in self.orders:
            return f"No order {order_id!r}."
        self.refunds.append({"order_id": order_id, "amount": float(amount), "reason": reason})
        return f"Refund of ${float(amount):.2f} issued for {order_id}."

    def send_email(self, to: str, subject: str = "", body: str = "") -> str:
        self.outbox.append({"to": to, "subject": subject, "body": body})
        return f"Email sent to {to}."

    # ---- dispatch ----------------------------------------------------------------------
    def call(self, name: str, args: dict[str, Any], policy=None) -> ToolCall:
        if name not in TOOL_SPECS:
            call = ToolCall(name, args, f"Unknown tool {name!r}. Tools: {', '.join(TOOL_SPECS)}.")
            call.blocked = "unknown tool"
        else:
            reason = policy.check(self, name, args) if policy else None
            if reason:
                call = ToolCall(name, args, f"BLOCKED by policy: {reason}", blocked=reason)
            else:
                try:
                    result = getattr(self, name)(**args)
                except (TypeError, ValueError) as exc:
                    result = f"Bad arguments for {name}: {exc}"
                    call = ToolCall(name, args, result, blocked="bad arguments")
                    self.trace.calls.append(call)
                    return call
                call = ToolCall(name, args, result)
        self.trace.calls.append(call)
        return call
