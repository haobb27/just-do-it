"""Offline regression against saved GPT research graphs. Run with backend on PYTHONPATH."""
import json
import os
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.models import Event
from app.scenario_schemas import ConditionInput
from app.services.event_links import graph_with_links
from app.services.scenario_rules import evaluate_conditions

CASES = {
    "18863a0b-07f1-4a86-b99e-a46b288267e2": [
        ("1185c28e-eaf9-494a-bfdc-952ed281f3dc", {"kind": "occurrence", "occurs": False}),
        ("a60ddc1f-e1b6-42f4-bd84-82ebbbd8dd95", {"kind": "timing", "effective_on": "2027-01-01"}),
    ],
    "9ee2317f-1a71-4e71-b570-05530d9a4f67": [
        ("72fa40f7-8293-4dea-9dcd-4cd84d00ff47", {"kind": "occurrence", "occurs": False}),
        ("fe1f1550-f559-4129-a82a-d88fe3f0caad", {"kind": "occurrence", "occurs": False}),
    ],
    "78cb13bc-4062-4791-accc-bfccf4ec97a0": [
        ("d66a191d-886f-4ba3-bc48-40bba8a09223", {"kind": "occurrence", "occurs": True}),
        ("d66a191d-886f-4ba3-bc48-40bba8a09223", {"kind": "timing", "effective_on": "2022-10-03"}),
    ],
}


def main():
    url = make_url(os.environ["DATABASE_URL"])
    if (url.host, url.port, url.database) != ("127.0.0.1", 55434, "futurelens_v24b_test") or url.query:
        raise ValueError("This audit requires the isolated GPT test database")
    engine = create_engine(url, connect_args={"options": "-c default_transaction_read_only=on"})
    reports = []
    with Session(engine) as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        for event_id, inputs in CASES.items():
            event = db.get(Event, UUID(event_id))
            assert event and not event.is_demo
            graph = graph_with_links(db, event)
            conditions = [ConditionInput(change_id=key, condition=value) for key, value in inputs]
            frozen = graph.model_dump_json()
            result = evaluate_conditions(graph, conditions)
            assert result == evaluate_conditions(graph, conditions[::-1]) and graph.model_dump_json() == frozen
            assert len(result.changes) == len({row.impact_id for row in result.changes}) == len(graph.impacts)
            assert sum(result.counts.values()) == len(graph.impacts)
            reports.append(dict(event_id=event_id, original_changes=[row.model_dump(mode="json") for row in graph.changes],
                                hypothetical_inputs=inputs, evidence=[row.model_dump(mode="json") for row in graph.evidence],
                                result=result.model_dump(mode="json")))
    print(json.dumps(reports, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
