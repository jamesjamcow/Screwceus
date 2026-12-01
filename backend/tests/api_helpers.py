"""Request builders shared by the API tests."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient

# --- request builders ----------------------------------------------------------------------------

M3X12 = {"kind": "screw", "thread": "M3", "length_mm": 12, "head": None}
M3_NUT = {"kind": "nut", "thread": "M3", "length_mm": None, "head": None}
M3X12_KEY = "screw:M3:L12:-"
M3_NUT_KEY = "nut:M3:L-:-"
HOLES = [{"diameter_mm": 3.4, "count": 3}]
FINGERPRINT = {"bbox_mm": [40, 5, 20], "volume_mm3": 3500, "area_mm2": 2200, "face_count": 18, "holes": HOLES}


def document(document_id: str = "urn:adsk.wipprod:dm.lineage:doc1", name: str = "Drone Frame v14") -> dict:
    return {"cad_system": "fusion", "document_id": document_id, "name": name}


def body(anchor: str = "anchor-1", name: str = "Body1", component_name: str = "Left motor bracket",
         instance_count: int = 1) -> dict:
    return {"anchor": anchor, "name": name, "component_name": component_name, "instance_count": instance_count,
            "fingerprint": FINGERPRINT}


def add(spec: dict = M3X12, quantity: int | None = 3) -> dict:
    return {"op": "add", "items": [{"spec": spec, "quantity": quantity}]}


def set_(spec: dict = M3X12, quantity: int | None = 2) -> dict:
    return {"op": "set", "items": [{"spec": spec, "quantity": quantity}]}


def command_payload(intent: dict, *, capture_id: str | None = None, doc: dict | None = None,
                    body_in: dict | None | bool = True, holes: list | None = None, text: str = "") -> dict:
    if body_in is True:
        body_in = body()
    return {"capture_id": capture_id or str(uuid.uuid4()), "document": doc or document(),
            "body": body_in or None, "text": text, "intent": intent, "holes": HOLES if holes is None else holes}


def send(client: TestClient, headers: dict, intent: dict, **kwargs: Any):
    return client.post("/v1/commands", json=command_payload(intent, **kwargs), headers=headers)


def lines_of(response_json: dict) -> dict[str, int]:
    return {line["spec_key"]: line["quantity"] for line in response_json["body"]["lines"]}
