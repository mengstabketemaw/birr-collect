"""The append-only record of what the agent did and why."""

from dataclasses import dataclass, field
from uuid import UUID, uuid4

CODE = "code"  # prompt_version when no model was involved


@dataclass
class Run:
    """One agent run: everything done in answer to one event."""
    event: str
    prompt_version: str = CODE
    id: UUID = field(default_factory=uuid4)

    def log(self, c, tool: str, input: dict, output: dict, *, customer_id=None, invoice_id=None,
            payment_event_id=None, approval_id=None) -> None:
        c.run(
            """insert into agent_actions (business_id, run_id, customer_id, invoice_id, payment_event_id,
                 event, prompt_version, tool, input, output, approval_id)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            c.business_id, self.id, customer_id, invoice_id, payment_event_id,
            self.event, self.prompt_version, tool, input, output, approval_id,
        )
