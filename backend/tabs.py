"""
The order of the app's tabs, per account (BACKLOG 27). An account without a row
in user_tab_orders sees them as in TABS, so the default order stores nothing.
"""
# Every tab, in its default order. "finance" is a link to its own page, not a
# view, but it moves with the rest. Hidden ones (a module that is off) keep
# their place for when they come back.
TABS = ("calendar", "projects", "costs", "finance", "reports")


def resolve(stored=None):
    """The full order from what was stored ("reports,calendar,…"). A tab the
    stored order doesn't know (added in a later version) goes right after the
    one that precedes it by default; one that no longer exists is dropped."""
    order = [tab for tab in (stored or "").split(",") if tab in TABS]
    for index, tab in enumerate(TABS):
        if tab not in order:
            order.insert(order.index(TABS[index - 1]) + 1 if index else 0, tab)
    return order
