"""Tests for adding and editing saved recipients."""
from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from homeassistant.data_entry_flow import UnknownFlow
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_capture_events
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMockResponse,
)

FLOW = "custom_components.evolution_api.subentry_flow"
SERVER = "https://evo.test"
FAMILY = {"id": "120363000000000001@g.us", "subject": "Family"}
WORK = {"id": "120363000000000002@g.us", "subject": "work"}
ALICE = {"remoteJid": "60111111111@s.whatsapp.net", "pushName": "Alice"}
BOB = {"remoteJid": "60122222222@s.whatsapp.net", "pushName": "bob"}
TYPED = "60133333333"


@pytest.fixture
def texts() -> dict[str, Any]:
    """Return the English texts of the recipient flow."""
    path = Path(__file__).parent.parent / "custom_components/evolution_api"
    text = json.loads((path / "translations/en.json").read_text(encoding="utf-8"))
    return text["config_subentries"]["recipient"]


async def _open(hass, entry, kind: str) -> dict[str, Any]:
    """Press Add recipient and choose a kind."""
    menu = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "recipient"), context={"source": "user"}
    )
    return await _submit(hass, menu, {"next_step_id": kind})


async def _edit(hass, entry, subentry) -> dict[str, Any]:
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, "recipient"),
        context={"source": "reconfigure", "subentry_id": subentry.subentry_id},
    )


async def _submit(hass, form, user_input) -> dict[str, Any]:
    result = await hass.config_entries.subentries.async_configure(
        form["flow_id"], user_input
    )
    if result["type"] in ("create_entry", "abort"):
        await hass.async_block_till_done()
    return result


async def _add(hass, entry, kind: str, user_input):
    """Save a recipient and return its subentry."""
    result = await _submit(hass, await _open(hass, entry, kind), user_input)
    assert result["type"] == "create_entry"
    return list(entry.subentries.values())[-1]


def _options(form) -> list[tuple[str, str]]:
    """Return (value, label) of each entry in the list."""
    config = form["data_schema"].schema["target"].config
    assert config["custom_value"] is True
    assert config["mode"] == "dropdown"
    return [(option["value"], option["label"]) for option in config["options"]]


def _prefilled(form) -> dict[str, Any]:
    return {
        str(key): key.description["suggested_value"]
        for key in form["data_schema"].schema
        if key.description and "suggested_value" in key.description
    }


def _saved(entry) -> list[tuple[str, dict, str]]:
    return [
        (item.title, dict(item.data), item.unique_id)
        for item in entry.subentries.values()
    ]


def _paths(api) -> list[str]:
    return [url.removeprefix(SERVER).split("?")[0] for _, url, _, _ in api.requests]


@pytest.fixture
def server(api):
    """Give the fake server some groups and contacts."""
    api.respond("get", f"{SERVER}/group/", json=[WORK, FAMILY])
    api.respond("post", f"{SERVER}/chat/findContacts/", json=[BOB, ALICE])
    return api


async def test_menu(hass, api, entry, setup_entry, texts) -> None:
    """The button asks for the kind of recipient."""
    await setup_entry(entry)

    menu = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "recipient"), context={"source": "user"}
    )

    assert menu["type"] == "menu"
    assert menu["menu_options"] == ["group", "person"]
    assert set(texts["step"][menu["step_id"]]["menu_options"]) == {"group", "person"}
    assert texts["initiate_flow"]["user"] == "Add recipient"
    assert api.requests == []


async def test_group_list_is_fetched_once(hass, server, entry, setup_entry) -> None:
    """Groups are fetched when none are stored, then offered from storage."""
    await setup_entry(entry)

    form = await _open(hass, entry, "group")

    assert form["type"] == "form"
    assert not form["errors"]
    assert _paths(server) == ["/group/fetchAllGroups/main"]
    assert _options(form) == [(FAMILY["id"], "Family"), (WORK["id"], "work")]

    server.clear()
    form = await _open(hass, entry, "group")
    assert _options(form) == [(FAMILY["id"], "Family"), (WORK["id"], "work")]
    result = await _submit(hass, form, {"target": FAMILY["id"]})

    assert result["type"] == "create_entry"
    assert _saved(entry) == [
        ("Family", {"target": FAMILY["id"], "kind": "group"}, FAMILY["id"])
    ]
    # Saving reloads the entry, which polls the connection.
    assert not [path for path in _paths(server) if "connectionState" not in path]


async def test_groups_of_unknown_source(
    hass, server, entry, setup_entry, hass_storage
) -> None:
    """A stored list that may be another server's is replaced, never offered."""
    key = f"evolution_api_data_{entry.entry_id}"
    hass_storage[key] = {
        "version": 1,
        "key": key,
        "data": {"groups": [{"id": "120363999999999999@g.us", "subject": "Other"}]},
    }
    await setup_entry(entry)
    server.respond("get", f"{SERVER}/group/", status=500, text="broken")

    form = await _open(hass, entry, "group")
    assert _options(form) == []
    assert form["errors"] == {"base": "list_not_loaded"}

    server.respond("get", f"{SERVER}/group/", json=[FAMILY])
    form = await _open(hass, entry, "group")
    assert _options(form) == [(FAMILY["id"], "Family")]


async def test_refresh_list(hass, server, entry, setup_entry) -> None:
    """Refreshing needs no target, keeps the input, and fetches once."""
    await setup_entry(entry)
    form = await _open(hass, entry, "group")
    server.respond("get", f"{SERVER}/group/", json=[FAMILY])
    server.clear()

    form = await _submit(hass, form, {"name": "Home", "refresh": True})

    assert form["type"] == "form"
    assert not form["errors"]
    assert _paths(server) == ["/group/fetchAllGroups/main"]
    assert _options(form) == [(FAMILY["id"], "Family")]
    assert _prefilled(form) == {"name": "Home"}

    # The list on screen stays when a later refresh fails.
    server.respond("get", f"{SERVER}/group/", status=500, text="broken")
    form = await _submit(hass, form, {"target": FAMILY["id"], "refresh": True})
    assert form["errors"] == {"base": "list_not_loaded"}
    assert _options(form) == [(FAMILY["id"], "Family")]
    assert _prefilled(form) == {"target": FAMILY["id"]}

    result = await _submit(hass, form, {"target": FAMILY["id"], "refresh": False})
    assert result["type"] == "create_entry"


async def test_group_labels(hass, api, entry, setup_entry) -> None:
    """Odd entries do no harm, and groups with one name can be told apart."""
    twin = {"id": "120363000000000003@g.us", "subject": "Family"}
    nameless = {"id": "120363000000000004@g.us"}
    api.respond(
        "get",
        f"{SERVER}/group/",
        json=[
            twin,
            FAMILY,
            FAMILY,
            nameless,
            {"id": "60123456789-1600000000@g.us", "subject": 5},
            {"id": 7, "subject": "Number"},
            {"id": "x@s.whatsapp.net", "subject": "Person"},
            {"subject": "No ID"},
            "text",
            None,
        ],
    )
    await setup_entry(entry)

    form = await _open(hass, entry, "group")

    assert _options(form) == [
        (nameless["id"], nameless["id"]),
        ("60123456789-1600000000@g.us", "60123456789-1600000000@g.us"),
        (FAMILY["id"], f"Family ({FAMILY['id']})"),
        (twin["id"], f"Family ({twin['id']})"),
    ]
    result = await _submit(hass, form, {"target": twin["id"], "name": " "})
    assert result["title"] == "Family"
    # The groups sensor survives the odd entries as well.
    assert hass.states.get("sensor.evolution_api_main_groups").state == "8"


async def test_person_list(hass, server, entry, setup_entry) -> None:
    """Only named contacts with a phone number are offered."""
    server.respond(
        "post",
        f"{SERVER}/chat/findContacts/",
        json=[
            BOB,
            ALICE,
            {"remoteJid": "60144444444@s.whatsapp.net"},
            {"remoteJid": "60144444444@s.whatsapp.net", "pushName": None},
            {"remoteJid": "60144444444@s.whatsapp.net", "pushName": " "},
            {"remoteJid": "60144444444@s.whatsapp.net", "pushName": 5},
            {"remoteJid": "99999999999@lid", "pushName": "Hidden"},
            {"remoteJid": FAMILY["id"], "pushName": "Family"},
            {"remoteJid": "0@s.whatsapp.net", "pushName": "WhatsApp"},
            {"remoteJid": None, "pushName": "Nobody"},
            {"pushName": "Nobody"},
            "text",
            None,
        ],
    )
    await setup_entry(entry)

    form = await _open(hass, entry, "person")

    assert server.requests == [
        ("POST", f"{SERVER}/chat/findContacts/main", "key-1", {})
    ]
    assert _options(form) == [
        ("60111111111", "Alice (60111111111)"),
        ("60122222222", "bob (60122222222)"),
    ]
    assert "refresh" not in form["data_schema"].schema
    server.clear()

    result = await _submit(hass, form, {"target": "60111111111"})

    assert result["type"] == "create_entry"
    assert _saved(entry) == [
        ("Alice", {"target": "60111111111", "kind": "person"}, "60111111111")
    ]
    assert "/chat/whatsappNumbers/main" not in _paths(server)


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"status": 500, "text": "broken"}, id="error"),
        pytest.param({"exc": aiohttp.ClientError()}, id="unreachable"),
        pytest.param({"exc": TimeoutError()}, id="timeout"),
        pytest.param({"text": "<html>"}, id="not-json"),
        pytest.param({"json": {"message": "no"}}, id="not-a-list"),
    ],
)
@pytest.mark.parametrize(
    ("kind", "typed", "target"),
    [
        ("group", "120363000000000000", "120363000000000000@g.us"),
        ("person", "+60 13-333 3333", TYPED),
    ],
)
async def test_typing_works_without_list(
    hass, api, entry, setup_entry, texts, answer, kind, typed, target
) -> None:
    """Whatever the server does, a value can be typed and saved."""
    await setup_entry(entry)
    api.respond("get", f"{SERVER}/group/", **answer)
    api.respond("post", f"{SERVER}/chat/", **answer)

    form = await _open(hass, entry, kind)

    assert form["type"] == "form"
    assert _options(form) == []
    assert form["errors"] == {"base": "list_not_loaded"}
    assert "list_not_loaded" in texts["error"]

    result = await _submit(hass, form, {"target": typed, "name": " Typed "})

    assert result["type"] == "create_entry"
    assert _saved(entry) == [("Typed", {"target": target, "kind": kind}, target)]


@pytest.mark.parametrize(
    ("kind", "user_input", "errors"),
    [
        ("group", {"target": "120363000000000000"}, {"name": "name_required"}),
        ("person", {"target": TYPED, "name": " "}, {"name": "name_required"}),
        ("group", {"name": "Name"}, {"target": "target_required"}),
        ("person", {"target": " ", "name": "Name"}, {"target": "target_required"}),
        ("group", {"target": "Family"}, {"target": "invalid_group"}),
        ("person", {"target": "Alice"}, {"target": "invalid_number"}),
    ],
)
async def test_form_errors(
    hass, server, entry, setup_entry, texts, kind, user_input, errors
) -> None:
    """The form says what to correct, keeps the input, and sends nothing."""
    await setup_entry(entry)
    form = await _open(hass, entry, kind)
    server.clear()

    result = await _submit(hass, form, user_input)

    assert result["type"] == "form"
    assert result["errors"] == errors
    assert set(errors.values()) <= set(texts["error"])
    assert _prefilled(result) == user_input
    assert len(_options(result)) == 2
    assert server.requests == []


@pytest.mark.parametrize("extra", [{"number": TYPED}, {}])
async def test_number_check(hass, server, entry, setup_entry, texts, extra) -> None:
    """A typed number that is not on WhatsApp is refused.

    A lone answer that does not repeat the number is about the one asked for.
    """
    await setup_entry(entry)
    form = await _open(hass, entry, "person")
    server.clear()
    server.respond(
        "post",
        f"{SERVER}/chat/whatsappNumbers/",
        json=[{"jid": f"{TYPED}@s.whatsapp.net", "exists": False, **extra}],
    )

    result = await _submit(hass, form, {"target": f"+{TYPED}", "name": "Carol"})

    assert result["errors"] == {"target": "not_on_whatsapp"}
    assert "not_on_whatsapp" in texts["error"]
    assert server.requests == [
        ("POST", f"{SERVER}/chat/whatsappNumbers/main", "key-1", {"numbers": [TYPED]})
    ]
    assert not entry.subentries


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param({"status": 500, "text": "broken"}, id="error"),
        pytest.param({"exc": TimeoutError()}, id="timeout"),
        pytest.param({"text": "<html>"}, id="not-json"),
        pytest.param({"json": {"exists": False}}, id="not-a-list"),
        pytest.param({"json": [None, {"number": TYPED}]}, id="no-verdict"),
        pytest.param({"json": [{"number": "1", "exists": False}]}, id="other"),
        pytest.param({"json": [{"exists": False}, {"exists": True}]}, id="two"),
        pytest.param(
            {"json": [{"number": TYPED, "exists": True, "jid": "601@s.whatsapp.net"}]},
            id="other-jid",
        ),
    ],
)
async def test_unclear_number_check_saves(
    hass, server, entry, setup_entry, answer
) -> None:
    """Only a clear no stops a number, which is saved as it was entered."""
    await setup_entry(entry)
    server.respond("post", f"{SERVER}/chat/whatsappNumbers/", **answer)

    subentry = await _add(hass, entry, "person", {"target": TYPED, "name": "Carol"})

    assert subentry.data["target"] == TYPED


async def test_duplicate(hass, server, entry, entry_two, setup_entry, texts) -> None:
    """A recipient is saved once per server."""
    await setup_entry(entry)
    await setup_entry(entry_two)
    await _add(hass, entry, "person", {"target": "60111111111"})

    form = await _open(hass, entry, "person")
    result = await _submit(hass, form, {"target": "+60111111111"})

    assert result["type"] == "abort"
    assert result["reason"] == "already_configured"
    assert "already_configured" in texts["abort"]
    assert len(entry.subentries) == 1

    await _add(hass, entry_two, "person", {"target": "60111111111", "name": "A"})


async def test_edit(hass, server, entry, setup_entry, texts) -> None:
    """Editing changes the recipient in place."""
    await setup_entry(entry)
    subentry = await _add(hass, entry, "person", {"target": TYPED, "name": "Carol"})

    form = await _edit(hass, entry, subentry)
    assert form["step_id"] == "person"
    assert _prefilled(form) == {"target": TYPED, "name": "Carol"}
    server.clear()

    # Only the name changes, so the number is not checked again.
    result = await _submit(hass, form, {"target": TYPED, "name": "Caroline"})
    assert (result["type"], result["reason"]) == ("abort", "reconfigure_successful")
    assert "reconfigure_successful" in texts["abort"]
    assert "/chat/whatsappNumbers/main" not in _paths(server)
    assert _saved(entry) == [("Caroline", {"target": TYPED, "kind": "person"}, TYPED)]

    form = await _edit(hass, entry, subentry)
    await _submit(hass, form, {"target": "60122222222"})
    assert list(entry.subentries) == [subentry.subentry_id]
    assert _saved(entry) == [
        ("bob", {"target": "60122222222", "kind": "person"}, "60122222222")
    ]


@pytest.mark.parametrize(
    ("kind", "old", "new"),
    [("person", "60111111111", "60122222222"), ("group", FAMILY["id"], WORK["id"])],
)
async def test_edit_picking_another_replaces_the_name(
    hass, server, entry, setup_entry, kind, old, new
) -> None:
    """The prefilled name does not end up on somebody else."""
    await setup_entry(entry)
    subentry = await _add(hass, entry, kind, {"target": old})

    form = await _edit(hass, entry, subentry)
    result = await _submit(hass, form, {**_prefilled(form), "target": new})

    assert result["reason"] == "reconfigure_successful"
    assert _saved(entry) == [
        ("bob" if kind == "person" else "work", {"target": new, "kind": kind}, new)
    ]


@pytest.mark.parametrize(
    ("kind", "old", "typed", "target"),
    [
        ("person", "60111111111", "+60 13-333 3333", TYPED),
        ("group", FAMILY["id"], "120363000000000009", "120363000000000009@g.us"),
    ],
)
async def test_edit_typing_another_asks_about_the_name(
    hass, server, entry, setup_entry, texts, kind, old, typed, target
) -> None:
    """An unchanged name for a typed target has to be confirmed once."""
    await setup_entry(entry)
    subentry = await _add(hass, entry, kind, {"target": old})
    before = _saved(entry)

    form = await _edit(hass, entry, subentry)
    user_input = {**_prefilled(form), "target": typed}
    server.clear()
    result = await _submit(hass, form, user_input)

    assert result["type"] == "form"
    assert result["errors"] == {"name": "name_unchanged"}
    assert "name_unchanged" in texts["error"]
    assert _prefilled(result) == user_input
    assert server.requests == []
    assert _saved(entry) == before

    # Confirming is for this target only.
    other = {**user_input, "target": typed[:-1] + "8"}
    result = await _submit(hass, form, other)
    assert result["errors"] == {"name": "name_unchanged"}
    result = await _submit(hass, form, user_input)
    assert result["errors"] == {"name": "name_unchanged"}

    result = await _submit(hass, form, user_input)
    assert result["reason"] == "reconfigure_successful"
    assert _saved(entry) == [(before[0][0], {"target": target, "kind": kind}, target)]


@pytest.mark.parametrize("target", ["60122222222", TYPED])
async def test_edit_keeps_a_changed_name(
    hass, server, entry, setup_entry, target
) -> None:
    """A name the user entered is used for a picked and a typed target."""
    await setup_entry(entry)
    subentry = await _add(hass, entry, "person", {"target": "60111111111"})

    form = await _edit(hass, entry, subentry)
    result = await _submit(hass, form, {"target": target, "name": "Boss"})

    assert result["reason"] == "reconfigure_successful"
    assert _saved(entry) == [("Boss", {"target": target, "kind": "person"}, target)]


async def test_edit_submitted_unchanged(hass, server, entry, setup_entry) -> None:
    """Submitting the prefilled form changes and asks nothing."""
    await setup_entry(entry)
    subentry = await _add(
        hass, entry, "person", {"target": "60111111111", "name": "Mum"}
    )
    before = _saved(entry)

    form = await _edit(hass, entry, subentry)
    result = await _submit(hass, form, _prefilled(form))

    assert result["reason"] == "reconfigure_successful"
    assert _saved(entry) == before


async def test_refused_number_check(hass, server, entry, setup_entry) -> None:
    """A check answered with an error that says so is a clear answer too."""
    await setup_entry(entry)
    form = await _open(hass, entry, "person")
    server.respond(
        "post",
        f"{SERVER}/chat/whatsappNumbers/",
        status=400,
        json={"response": {"message": [{"number": TYPED, "exists": False}]}},
    )

    result = await _submit(hass, form, {"target": TYPED, "name": "Carol"})

    assert result["errors"] == {"target": "not_on_whatsapp"}
    assert not entry.subentries


async def test_edit_checks_a_new_number(hass, server, entry, setup_entry) -> None:
    """A changed number is checked like a new one."""
    await setup_entry(entry)
    subentry = await _add(hass, entry, "person", {"target": "60111111111"})
    server.respond(
        "post",
        f"{SERVER}/chat/whatsappNumbers/",
        json=[{"number": TYPED, "exists": False}],
    )

    form = await _edit(hass, entry, subentry)
    result = await _submit(hass, form, {"target": TYPED, "name": "Alicia"})

    assert result["errors"] == {"target": "not_on_whatsapp"}
    assert _saved(entry)[0][2] == "60111111111"


async def test_edit_group(hass, server, entry, setup_entry) -> None:
    """A group is edited with the group list."""
    await setup_entry(entry)
    subentry = await _add(hass, entry, "group", {"target": FAMILY["id"]})

    form = await _edit(hass, entry, subentry)
    assert form["step_id"] == "group"
    assert _prefilled(form) == {"target": FAMILY["id"], "name": "Family"}
    await _submit(hass, form, {"target": WORK["id"], "name": "Office"})

    assert _saved(entry) == [
        ("Office", {"target": WORK["id"], "kind": "group"}, WORK["id"])
    ]


async def test_edit_to_existing_recipient(
    hass, server, entry, setup_entry, texts
) -> None:
    """Editing cannot make two recipients the same."""
    await setup_entry(entry)
    await _add(hass, entry, "person", {"target": "60111111111"})
    subentry = await _add(hass, entry, "person", {"target": "60122222222"})
    before = _saved(entry)

    form = await _edit(hass, entry, subentry)
    result = await _submit(hass, form, {"target": "60111111111", "name": "Bob"})

    assert result["type"] == "form"
    assert result["errors"] == {"target": "already_configured"}
    assert "already_configured" in texts["error"]
    assert _saved(entry) == before


@pytest.mark.parametrize(("kind", "target"), [("group", FAMILY["id"]), ("person", TYPED)])
async def test_entry_not_loaded(
    hass, server, entry, setup_entry, kind, target
) -> None:
    """Recipients can be typed while the server is not loaded."""
    await setup_entry(entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    server.clear()

    form = await _open(hass, entry, kind)
    assert form["type"] == "form"
    assert form["errors"] == {"base": "list_not_loaded"}
    if kind == "group":
        form = await _submit(hass, form, {"refresh": True})
        assert form["errors"] == {"base": "list_not_loaded"}
    result = await _submit(hass, form, {"target": target, "name": "Name"})

    assert result["type"] == "create_entry"
    assert server.requests == []


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("source", ["user", "reconfigure"])
async def test_slow_server_shows_progress(
    hass, server, entry, setup_entry, hass_client, monkeypatch, texts, source, fails
) -> None:
    """A slow list shows progress, then the form, as the browser sees it."""
    await setup_entry(entry)
    subentry = await _add(hass, entry, "person", {"target": "60111111111"})
    assert await async_setup_component(hass, "config", {})
    client = await hass_client()
    monkeypatch.setattr(f"{FLOW}.PROGRESS_AFTER", 0)
    monkeypatch.setattr(f"{FLOW}.PROGRESS_AT_LEAST", 0)
    events = async_capture_events(hass, "data_entry_flow_progressed")
    answer = asyncio.Event()

    async def _slow(method, url, data):
        await answer.wait()
        if fails:
            raise TimeoutError
        return AiohttpClientMockResponse(method, url, json=[ALICE])

    server.respond("post", f"{SERVER}/chat/findContacts/", side_effect=_slow)
    base = "/api/config/config_entries/subentries/flow"
    body: dict[str, Any] = {"handler": [entry.entry_id, "recipient"]}
    if source == "reconfigure":
        body["subentry_id"] = subentry.subentry_id

    result = await (await client.post(base, json=body)).json()
    url = f"{base}/{result['flow_id']}"
    if source == "user":
        response = await client.post(url, json={"next_step_id": "person"})
        result = await response.json()

    assert result["type"] == "progress"
    assert result["progress_action"] in texts["progress"]
    # Reopening the page while waiting changes nothing.
    assert (await (await client.get(url)).json())["type"] == "progress"
    assert events == []

    answer.set()
    await hass.async_block_till_done()

    assert [event.data["flow_id"] for event in events] == [result["flow_id"]]
    form = await (await client.get(url)).json()
    assert (form["type"], form["step_id"]) == ("form", "person")
    assert bool(form["errors"]) is fails
    options = form["data_schema"][0]["selector"]["select"]["options"]
    assert len(options) == (0 if fails else 1)

    response = await client.post(url, json={"target": TYPED, "name": "Carol"})
    assert (await response.json())["type"] == (
        "create_entry" if source == "user" else "abort"
    )
    await hass.async_block_till_done()
    assert _saved(entry)[-1][:1] == ("Carol",)


async def test_progress_stays_long_enough(
    hass, server, entry, setup_entry, monkeypatch
) -> None:
    """The form does not become ready before the browser listens for it."""
    await setup_entry(entry)
    monkeypatch.setattr(f"{FLOW}.PROGRESS_AFTER", 0)
    monkeypatch.setattr(f"{FLOW}.PROGRESS_AT_LEAST", 0.2)
    events = async_capture_events(hass, "data_entry_flow_progressed")

    async def _slow(method, url, data):
        await asyncio.sleep(0.02)
        return AiohttpClientMockResponse(method, url, json=[ALICE])

    server.respond("post", f"{SERVER}/chat/findContacts/", side_effect=_slow)
    result = await _open(hass, entry, "person")
    assert result["type"] == "progress"

    await asyncio.sleep(0.08)
    assert events == []
    await hass.async_block_till_done()
    assert len(events) == 1


async def test_closing_while_waiting(
    hass, server, entry, setup_entry, monkeypatch, caplog
) -> None:
    """Closing the dialog stops the request."""
    await setup_entry(entry)
    monkeypatch.setattr(f"{FLOW}.PROGRESS_AFTER", 0)
    stopped = asyncio.Event()

    async def _never(method, url, data):
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    server.respond("get", f"{SERVER}/group/", side_effect=_never)
    result = await _open(hass, entry, "group")
    assert result["type"] == "progress"

    hass.config_entries.subentries.async_abort(result["flow_id"])
    await hass.async_block_till_done()

    assert stopped.is_set()
    assert "ERROR" not in caplog.text


async def test_closing_before_progress_shows(hass, server, entry, setup_entry) -> None:
    """Closing the dialog stops the request in the first seconds as well."""
    await setup_entry(entry)
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def _never(method, url, data):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    server.respond("get", f"{SERVER}/group/", side_effect=_never)
    menu = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "recipient"), context={"source": "user"}
    )
    opening = hass.async_create_task(_submit(hass, menu, {"next_step_id": "group"}))
    await started.wait()

    hass.config_entries.subentries.async_abort(menu["flow_id"])

    async with asyncio.timeout(1):
        await stopped.wait()
        # Newer versions report that the flow is gone.
        with suppress(UnknownFlow):
            await opening
    assert hass.config_entries.subentries.async_progress() == []


async def test_bad_reply_keeps_stored_groups_in_form(
    hass, server, entry, setup_entry, hass_storage
) -> None:
    """Refreshing the list on the form does not lose the stored one."""
    await setup_entry(entry)
    form = await _open(hass, entry, "group")
    server.respond("get", f"{SERVER}/group/", json={"message": "no"})

    form = await _submit(hass, form, {"refresh": True})

    assert form["errors"] == {"base": "list_not_loaded"}
    assert len(_options(form)) == 2
    assert hass.states.get("sensor.evolution_api_main_groups").state == "2"
    stored = hass_storage[f"evolution_api_data_{entry.entry_id}"]["data"]
    assert stored["groups"] == [WORK, FAMILY]
