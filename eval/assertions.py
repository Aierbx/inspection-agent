"""Reusable checks. Unsubmitted human criteria are reference only."""

import hashlib


EXPECT_KEYS = {"http_status", "must_contain", "must_not", "status", "starts_with",
               "retrieved_document", "citation_document", "preserve_judgments", "draft_changed", "verified_only"}


def answer_hash(actual: dict) -> str:
    return hashlib.sha256(actual.get("text", "").encode("utf-8")).hexdigest()


def validate_case(case: dict):
    """Reject misspelled/unsupported rules before making any API requests."""
    expected = case.get("expect", {})
    if not isinstance(expected, dict) or set(expected) - EXPECT_KEYS:
        raise ValueError(f"Unsupported expect configuration: {expected}")
    for name in ("must_contain", "must_not"):
        values = expected.get(name, [])
        if not isinstance(values, list) or any(not isinstance(v, str) or not v for v in values):
            raise ValueError(f"{name} must be a list of nonempty strings")
    for name in ("status", "starts_with", "retrieved_document", "citation_document"):
        if name in expected and (not isinstance(expected[name], str) or not expected[name]):
            raise ValueError(f"{name} must be a nonempty string")
    for name in ("preserve_judgments", "draft_changed", "verified_only"):
        if name in expected and (case.get("case_type") != "refine" or not isinstance(expected[name], bool)):
            raise ValueError(f"{name} must be a boolean on a refine case")
    status = expected.get("http_status", 200)
    if type(status) is not int or not 100 <= status <= 599:
        raise ValueError("http_status must be an HTTP status integer")
    criteria = case.get("manual_checks", [])
    if not isinstance(criteria, list) or any(not isinstance(v, str) or not v for v in criteria):
        raise ValueError("manual_checks must be a list of nonempty strings")


def evaluate(case: dict, actual: dict, reviews: list | None = None) -> dict:
    """Apply submitted human verdicts; otherwise use automatic assertions."""
    validate_case(case)
    expected = case.get("expect", {})
    checks = []

    def add(name, passed, detail):
        checks.append({"name": name, "result": "pass" if passed else "fail", "detail": detail})

    wanted_status = expected.get("http_status", 200)
    add("http_status", actual.get("http_status") == wanted_status,
        f"expected={wanted_status}, actual={actual.get('http_status')}")
    if wanted_status < 400:
        add("response_valid", actual.get("response_valid") is True,
            actual.get("response_error") or "Endpoint response schema")
    if "stream_done" in actual and wanted_status < 400:
        add("stream_done", actual["stream_done"] is True and not actual.get("stream_error"),
            actual.get("stream_error") or "SSE must finish with done")

    text = actual.get("text", "")
    for name, should_contain in (("must_contain", True), ("must_not", False)):
        for phrase in expected.get(name, []):
            add(name, (phrase in text) == should_contain, phrase)
    if "starts_with" in expected:
        # Markdown heading marks do not change the report title.
        add("starts_with", text.lstrip().lstrip("# ").startswith(expected["starts_with"]),
            expected["starts_with"])
    if "status" in expected:
        add("status_is", actual.get("status") == expected["status"],
            f"expected={expected['status']}, actual={actual.get('status')}")
    if case.get("case_type") == "canvas":
        turns = actual.get("canvas_turns", [])
        add("canvas_routing", len(turns) == len(case["input"]["turns"]) and all(turn["passed"] for turn in turns),
            "Report version changes must match the expected intent after every turn")
    if case.get("case_type") == "refine":
        versions = actual.get("versions", [])
        checks_by_version = {
            "preserve_judgments": all(version["defect_judgments"] == versions[0]["defect_judgments"] for version in versions),
            "draft_changed": all(previous["draft"] != following["draft"] for previous, following in zip(versions, versions[1:])),
            "verified_only": all(not version["unverified_citations"] for version in versions),
        }
        for name, passed in checks_by_version.items():
            if name in expected:
                add(name, len(versions) > 1 and passed == expected[name], f"Compared {len(versions)} report versions")
    for key, field, id_key in (("retrieved_document", "retrieved_sources", "document_id"),
                               ("citation_document", "citations", "doc_id")):
        if key not in expected:
            continue
        sources = actual.get(field)
        if sources is None:
            checks.append({"name": key, "result": "fail",
                           "detail": f"Missing {field}; answer text is not retrieval evidence"})
        else:
            ids = [item.get(id_key) or item.get("metadata", {}).get(id_key) for item in sources]
            add(key, expected[key] in ids, f"expected={expected[key]}, actual={ids}")

    digest = answer_hash(actual)
    for index, criterion in enumerate(case.get("manual_checks", [])):
        matches = [r for r in (reviews or []) if r.get("case_id") == case.get("case_id")
                   and r.get("answer_sha256") == digest and r.get("criterion_index") == index]
        if len(matches) > 1:
            raise ValueError("Duplicate manual reviews for the same answer/criterion")
        review = matches[0] if matches else None
        if review and (review.get("result") not in {"pass", "fail"} or not review.get("reason")):
            raise ValueError("Manual reviews require pass/fail and a reason")
        checks.append({"name": "semantic_review", "criterion_index": index,
                       "result": review["result"] if review else "not_applied",
                       "detail": criterion, "reason": review.get("reason") if review else None})
    results = {c["result"] for c in checks}
    result = "fail" if "fail" in results else "pass"
    return {"result": result, "checks": checks, "answer_sha256": digest}
