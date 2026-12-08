"""Synthetic acceptance for hand entry, the resident roster and the one-page tour sheet."""

import re
import zlib
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_api import BASE, build_test_app, post, referral_data
from test_ratings_tours_regs import add_community

BRAND = {
    "brand_name": "Synthetic Senior Placement",
    "brand_site": "example.test",
    "territory": "Synthetic County",
    "advisor_name": "Synthetic Advisor",
    "advisor_contact": "advisor@example.test",
}
STEP_TWO = {
    "resident_name": "Margaret Thompson",
    "resident_age": 82,
    "payment_type": "Private pay",
    "mobility": "Uses a walker",
    "toileting": "Needs some assistance",
    "memory": "Some memory loss",
    "medications": "Needs reminders",
    "bathing": "Standby assistance",
    "eating": "Independent",
    "sleep": "Sleeps through the night",
    "tour_focus": "Show the walking route to the dining room.",
}


@pytest.fixture
def clock(monkeypatch):
    for module in ("api", "store", "tools"):
        monkeypatch.setattr(f"vhin_placement.{module}.now", lambda: BASE)


@pytest.fixture
def desk(tmp_path, clock):
    app, _ = build_test_app(tmp_path, service_config=BRAND)
    with TestClient(app) as client:
        yield client


def resident(client, **changes):
    body = referral_data(
        name="Dana Thompson", location="Valrico, FL", budget_cents=520000, care_needs="PRIVATE: toured Other Home last month", **{**STEP_TWO, **changes}
    )
    response = post(client, "/referrals", body)
    assert response.status_code == 201, response.text
    return response.json()


def pdf_text(content):
    assert content.startswith(b"%PDF-1.4") and content.rstrip().endswith(b"%%EOF")
    pages = len(re.findall(rb"/Type /Page\b", content))
    text = []
    for stream in re.findall(rb"stream\n(.*?)\nendstream", content, re.S):
        for chunk in re.findall(rb"<([0-9a-f]+)> Tj", zlib.decompress(stream)):
            text.append(bytes.fromhex(chunk.decode()).decode("cp1252"))
    return pages, " | ".join(text)


def test_hand_entered_resident_needs_no_form_reference(desk):
    body = {"name": "Synthetic Caller", "resident_name": "Synthetic Resident"}
    key = str(uuid4())
    first = post(desk, "/referrals", body, key=key)
    assert first.status_code == 201, first.text
    assert first.json()["source_ref"].startswith("manual:")
    assert post(desk, "/referrals", body, key=key).json()["id"] == first.json()["id"]  # a retry is the same record
    second = post(desk, "/referrals", body)
    assert second.status_code == 201 and second.json()["id"] != first.json()["id"]  # a new entry is a new record
    form = post(desk, "/referrals", referral_data(source_ref="synthetic-form:77"))
    assert form.json()["source_ref"] == "synthetic-form:77"
    assert post(desk, "/referrals", {**body, "resident_age": 12}).status_code == 422


def test_roster_shows_stage_care_needs_and_next_step(desk):
    incomplete = post(desk, "/referrals", {"name": "Lee Park", "resident_name": "Sam Park"}).json()
    ready = resident(desk)
    home = add_community(desk, "Synthetic Oaks")
    roster = desk.get("/api/vhin/state").json()["roster"]
    assert roster["active_count"] == 2 and roster["by_stage"]["New"] == 2
    cards = {card["id"]: card for card in roster["residents"]}
    assert cards[incomplete["id"]]["next_step"].startswith("Finish intake: responsible contact, preferred area, budget")
    card = cards[ready["id"]]
    assert card["resident"] == "Margaret Thompson" and card["initials"] == "M.T." and card["family_contact"] == "Synthetic Adult Child"
    assert card["stage_label"] == "New lead" and card["next_step"] == "Review the intake and mark qualified."
    assert "Mobility & transfers: Uses a walker" in card["care_summary"] and card["age"] == 82
    assert card["tour_sheet_pdf_path"] == f"/api/vhin/referrals/{ready['id']}/tour-sheet.pdf"
    assert post(desk, f"/referrals/{ready['id']}/transition", {"status": "Qualified", "human_confirmed": True}).status_code == 200
    qualified = next(c for c in desk.get("/api/vhin/state").json()["roster"]["residents"] if c["id"] == ready["id"])
    assert qualified["stage_label"] == "Looking for placement" and qualified["next_step"] == "Pick up to 3 communities and plan tours."
    start = BASE + timedelta(days=2)
    tour = post(
        desk,
        "/tours",
        {"referral_id": ready["id"], "community_id": home["id"], "start_at": start.isoformat(), "end_at": (start + timedelta(hours=1)).isoformat()},
    )
    assert tour.status_code == 201, tour.text
    touring = next(c for c in desk.get("/api/vhin/state").json()["roster"]["residents"] if c["id"] == ready["id"])
    assert touring["next_step"].startswith("Tour ") and "Synthetic Oaks" in touring["next_step"]
    version = desk.get(f"/api/vhin/referrals/{ready['id']}").json()["version"]
    noted = desk.patch(
        f"/api/vhin/referrals/{ready['id']}",
        json={"expected_version": version, "next_step": "Call the daughter Friday"},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert noted.status_code == 200, noted.text
    own = next(c for c in desk.get("/api/vhin/state").json()["roster"]["residents"] if c["id"] == ready["id"])
    assert own["next_step"] == "Call the daughter Friday" and own["next_step_source"] == "advisor"
    assert post(desk, f"/referrals/{incomplete['id']}/contact-events", {"event": "stop"}).status_code == 200
    after = desk.get("/api/vhin/state").json()["roster"]
    assert after["active_count"] == 1 and after["total_count"] == 2
    assert desk.get("/api/vhin/state").json()["brand"] == {
        "name": "Synthetic Senior Placement",
        "site": "example.test",
        "territory": "Synthetic County",
        "advisor_name": "Synthetic Advisor",
        "advisor_contact": "advisor@example.test",
    }


def test_tour_sheet_carries_step_two_facts_and_nothing_private(desk):
    row = resident(desk)
    page = desk.get(f"/api/vhin/referrals/{row['id']}/tour-sheet")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert page.headers["cache-control"] == "no-store" and "default-src 'none'" in page.headers["content-security-policy"]
    shown = (
        "Synthetic Senior Placement",
        "example.test",
        "Resident M.T.",
        "82 years old",
        "Valrico, FL",
        "$5,200/mo",
        "Private pay",
        "Uses a walker",
        "Needs some assistance",
        "Some memory loss",
        "Needs reminders",
        "Standby assistance",
        "Independent",
        "Sleeps through the night",
        "Show the walking route",
        "Synthetic Advisor",
        "Within 30 days",
    )
    hidden = (row["id"] + "<", "Margaret", "Thompson", "Dana", row["email"], "555-0100", "PRIVATE", "Other Home", "Synthetic Adult Child")
    assert all(value in page.text for value in shown), [value for value in shown if value not in page.text]
    assert all(value not in page.text for value in hidden), [value for value in hidden if value in page.text]
    named = desk.get(f"/api/vhin/referrals/{row['id']}/tour-sheet?name=first")
    assert "Margaret T." in named.text and "Thompson" not in named.text
    assert desk.get(f"/api/vhin/referrals/{row['id']}/tour-sheet?name=full").status_code == 422
    pdf = desk.get(f"/api/vhin/referrals/{row['id']}/tour-sheet.pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.headers["cache-control"] == "no-store"
    assert pdf.headers["content-disposition"] == 'inline; filename="tour-sheet-MT.pdf"'
    pages, text = pdf_text(pdf.content)
    assert pages == 1
    assert all(
        value in text
        for value in ("Synthetic Senior Placement", "Resident M.T.", "82 years old", "$5,200/mo", "Uses a walker", "RESIDENT TOUR SHEET", "Synthetic Advisor")
    ), text
    assert all(value not in text for value in ("Margaret", "Thompson", "Dana", "555-0100", "PRIVATE", "Other Home", row["email"])), text


def test_tour_sheet_fails_closed_on_contacts_blanks_and_other_workspaces(tmp_path, clock):
    allowed, _ = build_test_app(tmp_path)
    with TestClient(allowed) as client:
        row = post(
            client,
            "/referrals",
            referral_data(
                name="Secret Caller",
                location="Oak Street, Apt 4B, Brandon, FL",
                timing="Call 813-555-0199 first",
                mobility="ask daughter at d@example.test",
            ),
        ).json()
        route = f"/api/vhin/referrals/{row['id']}/tour-sheet"
        page = client.get(route)
        assert page.status_code == 200
        assert "Brandon, FL" in page.text and "Placement desk" in page.text and page.text.count("To confirm") >= 9
        # Caller-only records (no resident_name) never expose the family caller's name or initials, nor non-numeric streets.
        assert all(value not in page.text for value in ("Secret", "Caller", "S.C.", "Oak Street", "Apt 4B", "813-555-0199", "d@example.test"))
        named_caller = client.get(route + "?name=first")
        assert all(value not in named_caller.text for value in ("Secret", "Caller", "S.C."))
        pdf_resp = client.get(route + ".pdf")
        assert pdf_resp.headers["content-disposition"] == 'inline; filename="tour-sheet-resident.pdf"'
        _, text = pdf_text(pdf_resp.content)
        leaked = ("Secret", "Caller", "S.C.", "Oak Street", "Apt 4B", "813-555-0199", "d@example.test")
        assert "Age to confirm" in text and all(value not in text for value in leaked)
        po_data = referral_data(
            source_ref="synthetic:pobox",
            email="po@example.test",
            phone="+1 (813) 555-0188",
            location="P.O. Box 42, Main Ave",
        )
        po_row = post(client, "/referrals", po_data).json()
        po_page = client.get(f"/api/vhin/referrals/{po_row['id']}/tour-sheet")
        assert "Box 42" not in po_page.text and "Main Ave" not in po_page.text
        st_pete_data = referral_data(
            source_ref="synthetic:stpete",
            email="sp@example.test",
            phone="+1 (813) 555-0189",
            location="Oak St East, St. Petersburg, FL",
        )
        st_pete_row = post(client, "/referrals", st_pete_data).json()
        st_pete_page = client.get(f"/api/vhin/referrals/{st_pete_row['id']}/tour-sheet")
        assert "St. Petersburg, FL" in st_pete_page.text and "Oak St" not in st_pete_page.text
        st_louis_data = referral_data(
            source_ref="synthetic:stlouispark",
            email="slp@example.test",
            phone="+1 (813) 555-0190",
            location="St. James St, St. Louis Park, MN",
        )
        st_louis_row = post(client, "/referrals", st_louis_data).json()
        st_louis_page = client.get(f"/api/vhin/referrals/{st_louis_row['id']}/tour-sheet")
        assert "St. Louis Park, MN" in st_louis_page.text and "St. James" not in st_louis_page.text
        hyphen_st_data = referral_data(
            source_ref="synthetic:hyphenst",
            email="hs@example.test",
            phone="+1 (813) 555-0191",
            location="Main-St., Brandon, FL",
        )
        hyphen_st_row = post(client, "/referrals", hyphen_st_data).json()
        hyphen_st_page = client.get(f"/api/vhin/referrals/{hyphen_st_row['id']}/tour-sheet")
        assert "Brandon, FL" in hyphen_st_page.text and "Main-St." not in hyphen_st_page.text
        assert client.get("/api/vhin/referrals/missing/tour-sheet").status_code == 404
        assert client.get("/api/vhin/referrals/missing/tour-sheet.pdf").status_code == 404
    for config, expected in (({"organization_id": "unrelated"}, 403), ({"user_id": "unlisted"}, 403), ({"principal": False}, 401)):
        disallowed, _ = build_test_app(tmp_path, **config)
        with TestClient(disallowed) as client:
            for path in (route, route + ".pdf", "/api/vhin/tour-sheets", "/api/vhin/tour-sheets.pdf"):
                assert client.get(path).status_code == expected, path


def test_all_active_residents_print_one_page_each_and_a_tour_adds_its_time(desk):
    assert desk.get("/api/vhin/tour-sheets.pdf").status_code == 404
    assert "No active residents yet" in desk.get("/api/vhin/tour-sheets").text
    rows = [
        resident(
            desk,
            resident_name=f"Resident Number{index}",
            email=f"family{index}@example.test",
            phone=f"+1 (813) 555-{200 + index:04d}",
            source_ref=f"synthetic:{index}",
        )
        for index in range(8)
    ]
    assert post(desk, f"/referrals/{rows[7]['id']}/contact-events", {"event": "stop"}).status_code == 200
    pages, text = pdf_text(desk.get("/api/vhin/tour-sheets.pdf").content)
    assert pages == 7 and text.count("RESIDENT TOUR SHEET") == 7 and "Resident R.N." in text
    assert desk.get("/api/vhin/tour-sheets").text.count('<article class="sheet">') == 7
    home = add_community(desk, "Synthetic Oaks")
    assert post(desk, f"/referrals/{rows[0]['id']}/transition", {"status": "Qualified", "human_confirmed": True}).status_code == 200
    start = BASE + timedelta(days=3)
    tour = post(
        desk,
        "/tours",
        {"referral_id": rows[0]["id"], "community_id": home["id"], "start_at": start.isoformat(), "end_at": (start + timedelta(hours=1)).isoformat()},
    ).json()
    preview = desk.get(f"/api/vhin/referrals/{rows[0]['id']}/tour-sheet?tour_id={tour['id']}")
    assert preview.status_code == 200
    assert f"tour-sheet.pdf?name=initials&amp;tour_id={tour['id']}" in preview.text
    assert f"tour-sheet?name=first&amp;tour_id={tour['id']}" in preview.text
    _, with_tour = pdf_text(desk.get(f"/api/vhin/referrals/{rows[0]['id']}/tour-sheet.pdf?tour_id={tour['id']}").content)
    assert "Synthetic Oaks" in with_tour and "TOUR TIME" in with_tour and "4:00 PM ET" in with_tour
    assert desk.get(f"/api/vhin/referrals/{rows[1]['id']}/tour-sheet.pdf?tour_id={tour['id']}").status_code == 404
    foreign = resident(desk, resident_name="李雷 韩梅梅", email="family-x@example.test", phone="+1 (813) 555-0990", source_ref="synthetic:nonlatin")
    plain = desk.get(f"/api/vhin/referrals/{foreign['id']}/tour-sheet.pdf")
    assert plain.status_code == 200 and plain.headers["content-disposition"] == 'inline; filename="tour-sheet-resident.pdf"'
    unbroken = desk.patch(
        f"/api/vhin/referrals/{foreign['id']}", json={"expected_version": foreign["version"], "mobility": "x" * 200}, headers={"Idempotency-Key": str(uuid4())}
    )
    assert unbroken.status_code == 200 and pdf_text(desk.get(f"/api/vhin/referrals/{foreign['id']}/tour-sheet.pdf").content)[0] == 1
    long_focus = "Please show the quiet dining table, the garden path and the nurse station. " * 20
    version = desk.get(f"/api/vhin/referrals/{rows[1]['id']}").json()["version"]
    assert (
        desk.patch(
            f"/api/vhin/referrals/{rows[1]['id']}",
            json={"expected_version": version, "tour_focus": long_focus[:400]},
            headers={"Idempotency-Key": str(uuid4())},
        ).status_code
        == 200
    )
    assert pdf_text(desk.get(f"/api/vhin/referrals/{rows[1]['id']}/tour-sheet.pdf").content)[0] == 1


def test_a_couple_shares_one_family_contact_and_a_closed_search_leaves_the_active_list(desk):
    father = resident(desk, resident_name="Synthetic Father")
    mother = post(
        desk, "/referrals", referral_data(**{**STEP_TWO, "resident_name": "Synthetic Mother", "source_ref": "synthetic:mother"})
    )  # same phone and email, another person
    assert mother.status_code == 201, mother.text
    again = post(desk, "/referrals", referral_data(**{**STEP_TWO, "resident_name": "synthetic father", "source_ref": "synthetic:again"}))
    assert again.status_code == 409 and again.json()["detail"]["duplicate_ids"] == [father["id"]]
    unnamed = post(desk, "/referrals", referral_data(source_ref="synthetic:unnamed"))
    assert unnamed.status_code == 409 and len(unnamed.json()["detail"]["duplicate_ids"]) == 2  # no resident named, so the contact rule holds
    roster = desk.get("/api/vhin/state").json()["roster"]
    assert roster["active_count"] == 2 and roster["closed_count"] == 0
    path, version = f"/api/vhin/referrals/{father['id']}", father["version"]
    closed = desk.patch(
        path, json={"expected_version": version, "closed_reason": "Moved in elsewhere", "next_step": "old note"}, headers={"Idempotency-Key": str(uuid4())}
    )
    assert closed.status_code == 200, closed.text
    roster = desk.get("/api/vhin/state").json()["roster"]
    card = next(c for c in roster["residents"] if c["id"] == father["id"])
    assert roster["active_count"] == 1 and roster["closed_count"] == 1 and roster["residents"][-1]["id"] == father["id"]
    assert card["active"] is False and card["stage_label"] == "Closed" and card["next_step"] == "Closed: Moved in elsewhere"
    assert pdf_text(desk.get("/api/vhin/tour-sheets.pdf").content)[0] == 1  # only the active resident prints in the batch
    assert desk.get(f"{path}/tour-sheet.pdf").status_code == 200  # a single sheet is still available
    reopened = desk.patch(path, json={"expected_version": version + 1, "closed_reason": None}, headers={"Idempotency-Key": str(uuid4())})
    assert reopened.status_code == 200 and desk.get("/api/vhin/state").json()["roster"]["active_count"] == 2
    # Stopping one member of a couple who share a phone/email suppresses BOTH from the active roster and batch exports.
    assert post(desk, f"/referrals/{father['id']}/contact-events", {"event": "stop"}).status_code == 200
    stopped_roster = desk.get("/api/vhin/state").json()["roster"]
    assert stopped_roster["active_count"] == 0
    assert all(card["active"] is False and card["contact_status"] == "stopped" for card in stopped_roster["residents"])
    assert desk.get("/api/vhin/tour-sheets.pdf").status_code == 404
    assert "No active residents yet" in desk.get("/api/vhin/tour-sheets").text


def test_pre_upgrade_referral_retry_matches_legacy_digest(tmp_path, clock):
    import hashlib

    from vhin_placement.store import encode

    app, service = build_test_app(tmp_path, service_config=BRAND)
    legacy_payload = {
        "name": "Legacy Caller",
        "phone": "+1 (813) 555-0190",
        "email": "legacy@example.test",
        "responsible_contact": "Adult Child",
        "location": "Valrico, FL",
        "budget_cents": 500000,
        "care_needs": "Assisted living",
        "timing": "30 days",
        "source_ref": "legacy-form:1",
        "contact_preference": "email",
        "attention": "routine",
    }
    idem_key = "legacy-retry-key-1"
    store = service.store_for("owner")
    existing_ref = {**legacy_payload, "id": "legacy-ref-1", "status": "New", "contact_status": "active", "version": 1, "created_at": BASE.isoformat()}
    legacy_source_digest = hashlib.sha256(encode(legacy_payload).encode()).hexdigest()
    legacy_retry_digest = hashlib.sha256(encode(["referral.create", legacy_payload]).encode()).hexdigest()
    with store.transaction() as conn:
        conn.execute("INSERT INTO records VALUES ('referral', ?, ?)", (existing_ref["id"], encode(existing_ref)))
        conn.execute(
            "INSERT INTO records VALUES ('source', ?, ?)",
            (legacy_payload["source_ref"], encode({"id": legacy_payload["source_ref"], "digest": legacy_source_digest, "referral_id": existing_ref["id"]})),
        )
        conn.execute("INSERT INTO retries VALUES (?, ?, ?)", (encode(["owner", idem_key]), legacy_retry_digest, encode(existing_ref)))
    with TestClient(app) as client:
        # Exact retry with same Idempotency-Key succeeds (no false 409).
        r1 = post(client, "/referrals", legacy_payload, key=idem_key)
        assert r1.status_code == 201 and r1.json()["id"] == "legacy-ref-1"
        # Exact retry with new Idempotency-Key hits source_ref dedupe and still succeeds (no false 409).
        r2 = post(client, "/referrals", legacy_payload, key="fresh-key-2")
        assert r2.status_code == 201 and r2.json()["id"] == "legacy-ref-1"
        # Genuinely modified retry still fails with 409.
        r3 = post(client, "/referrals", {**legacy_payload, "location": "Tampa, FL"}, key=idem_key)
        assert r3.status_code == 409
        r4 = post(client, "/referrals", {**legacy_payload, "resident_name": "Added Name"}, key="fresh-key-3")
        assert r4.status_code == 409
