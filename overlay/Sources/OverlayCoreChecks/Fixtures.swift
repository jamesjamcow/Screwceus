// JSON fixtures shaped exactly like docs/contracts.md section 3.

enum Fixtures {
    static let fullContext = """
    {
      "service": {"backend": "ok", "fusion": "ok", "pending_writes": 2},
      "document": {"cad_system": "fusion", "document_id": "urn:adsk.wipprod:dm.lineage:abc123",
                   "name": "Drone Frame v14", "timeline_at_end": true},
      "project": {"id": 7, "name": "Drone Frame v14"},
      "selection": {
        "kind": "body",
        "body": {
          "token": "tok-1", "anchor": "4f1c2b9e-0000-4000-8000-000000000001",
          "name": "Body1", "component_name": "Left motor bracket", "instance_count": 2,
          "holes": [{"diameter_mm": 3.4, "count": 2}, {"diameter_mm": 5.5, "count": 1}],
          "status": "live",
          "lines": [
            {"spec_key": "screw:M3:L12:socket", "label": "M3×12 screw", "quantity": 3, "instance_count": 2,
             "total": 6, "drift": "holes 3×Ø3.4 → 2×Ø3.4",
             "drift_fix": {"label": "set to 2",
                           "intent": {"op": "set", "items": [{"spec": {"kind": "screw", "thread": "M3",
                                      "length_mm": 12.0, "head": "socket"}, "quantity": 2}]}}},
            {"spec_key": "nut:M3:-:-", "label": "M3 nut", "quantity": 2, "instance_count": 2,
             "total": 4, "drift": null, "drift_fix": null}
          ]
        }
      },
      "issues": [
        {"id": "missing:4f1c2b9e-0000-4000-8000-000000000009", "kind": "missing",
         "message": "Bracket is gone — 'Bracket (1)' looks identical",
         "anchor": "4f1c2b9e-0000-4000-8000-000000000009",
         "actions": [{"action": "relink", "label": "Relink to Bracket (1)", "token": "tok-9"},
                     {"action": "retire", "label": "Retire", "token": null}]},
        {"id": "similar:tok-3", "kind": "similar", "message": "Body3 looks like Left motor bracket",
         "anchor": null,
         "actions": [{"action": "copy", "label": "Copy fasteners", "token": "tok-3"},
                     {"action": "dismiss", "label": "Dismiss", "token": null}]}
      ],
      "bom": [{"spec_key": "screw:M3:L12:socket", "label": "M3×12 screw", "total": 6},
              {"spec_key": "nut:M3:-:-", "label": "M3 nut", "total": 4}]
    }
    """

    static let emptyContext = """
    {"service": {"backend": "unauthenticated", "fusion": "unavailable", "pending_writes": 0},
     "document": null, "project": null, "selection": {"kind": "none", "body": null},
     "issues": [], "bom": []}
    """

    static let untrackedContext = """
    {"service": {"backend": "offline", "fusion": "busy", "pending_writes": 1},
     "document": {"cad_system": "fusion", "document_id": null, "name": "Untitled", "timeline_at_end": false},
     "project": null,
     "selection": {"kind": "body", "body": {"token": "t", "anchor": null, "name": "Body1",
                   "component_name": "Untitled", "instance_count": 1, "holes": [], "status": "untracked",
                   "lines": []}},
     "issues": [], "bom": []}
    """

    static let addIntent = """
    {"op": "add", "items": [{"spec": {"kind": "screw", "thread": "M3", "length_mm": 12.0, "head": "socket"},
                             "quantity": 3}]}
    """

    static let okPreview = """
    {"ok": true, "source": "grammar", "intent": \(addIntent), "summary": "+3 M3×12 screw",
     "warnings": [{"code": "more_than_holes", "message": "3 screws but only 2 Ø3.4 holes"}],
     "suggestion": {"label": "did you mean M3×10?",
                    "intent": {"op": "add", "items": [{"spec": {"kind": "screw", "thread": "M3",
                               "length_mm": 10.0, "head": null}, "quantity": 3}]},
                    "summary": "+3 M3×10 screw"},
     "error": null, "can_ask_claude": false}
    """

    static let errorPreview = """
    {"ok": false, "source": null, "intent": null, "summary": null, "warnings": [],
     "suggestion": null, "error": "didn't understand 'fancy'", "can_ask_claude": true}
    """

    static let claudePreview = """
    {"ok": true, "source": "claude", "intent": {"op": "remove", "specs": [{"kind": "nut", "thread": "M3",
     "length_mm": null, "head": null}]}, "summary": "−M3 nut", "warnings": [], "suggestion": null,
     "error": null, "can_ask_claude": false}
    """

    static var actionResult: String {
        """
        {"ok": true, "message": "Left motor bracket: +3 M3×12 screw", "pending": false, "context": \(fullContext)}
        """
    }

    static let pendingActionResultNoContext = """
    {"ok": false, "message": "Select exactly one body", "pending": false}
    """

    static let login = """
    {"verification_uri_complete": "http://localhost:8000/connect?code=ABCD-EFGH", "user_code": "ABCD-EFGH"}
    """

    static let undoIntent = #"{"op": "undo"}"#
    static let clearIntent = #"{"op": "clear"}"#
}
