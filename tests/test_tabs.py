"""The order of the tabs, per account (BACKLOG 27)."""
from backend.tabs import TABS, resolve

DEFAULT = list(TABS)
CUSTOM = ["reports", "projects", "finance", "calendar", "costs"]


def test_order_is_saved_and_comes_with_the_user(api):
    _, created = api.call("POST", "/api/auth/register", {"email": "tabs@test.com", "password": "secret123"}, expect=200)
    assert created["tab_order"] == DEFAULT
    api.login("tabs@test.com")
    _, me = api.call("PUT", "/api/auth/me/tabs", {"order": CUSTOM}, expect=200)
    assert me["tab_order"] == CUSTOM
    _, me = api.call("GET", "/api/auth/me", expect=200)
    assert me["tab_order"] == CUSTOM
    _, me = api.call("PATCH", "/api/auth/me", {"display_name": "Yo"}, expect=200)
    assert me["tab_order"] == CUSTOM, "the app replaces currentUser with every one of these answers"
    _, me = api.call("PUT", "/api/auth/me/modules/habits", {"enabled": False}, expect=200)
    assert me["tab_order"] == CUSTOM, "a module that is off keeps its place"


def test_default_order_stores_nothing(api):
    api.login("tabs-default@test.com")
    api.call("PUT", "/api/auth/me/tabs", {"order": DEFAULT}, expect=200)
    api.call("PUT", "/api/auth/me/tabs", {"order": CUSTOM}, expect=200)
    _, data = api.call("GET", "/api/auth/me/export", expect=200)
    assert [row["tabs"] for row in data["tables"]["user_tab_orders"]] == [",".join(CUSTOM)]
    _, me = api.call("PUT", "/api/auth/me/tabs", {"order": DEFAULT}, expect=200)
    assert me["tab_order"] == DEFAULT
    _, data = api.call("GET", "/api/auth/me/export", expect=200)
    assert data["tables"]["user_tab_orders"] == []


def test_order_belongs_to_one_account(api):
    api.login("tabs-a@test.com")
    api.call("PUT", "/api/auth/me/tabs", {"order": CUSTOM}, expect=200)
    api.login("tabs-b@test.com")
    _, me = api.call("GET", "/api/auth/me", expect=200)
    assert me["tab_order"] == DEFAULT


def test_only_every_tab_once(api):
    api.login("tabs-bad@test.com")
    for order in ([], DEFAULT[:-1], DEFAULT + ["reports"], DEFAULT[:-1] + ["calendar"],
                  DEFAULT[:-1] + ["otra"], ["x" * 5000] * 5, ["calendar"] * 5000, "calendar", None):
        assert api.call("PUT", "/api/auth/me/tabs", {"order": order})[0] == 422, order


def test_stored_order_survives_new_and_removed_tabs():
    assert resolve(None) == DEFAULT
    # "costs" and "finance" arrived later: each one next to the tab before it by default
    assert resolve("reports,projects,calendar") == ["reports", "projects", "costs", "finance", "calendar"]
    assert resolve("old,reports,finance,costs,projects,calendar") == ["reports", "finance", "costs", "projects", "calendar"]
    assert resolve("reports") == ["calendar", "projects", "costs", "finance", "reports"]
