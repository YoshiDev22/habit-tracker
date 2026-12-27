"""The arrange mode of the board (⇄): columns move by dragging or with the arrows, and
stretch by their edge. Off, the board is the one of always; the result survives a reload."""
import asyncio
import json

import api
from api import call, login, wait_api
from cdp import Browser

BASE = api.BASE
CLOSE_WELCOME = "document.getElementById('habitsSetupModal').classList.add('hidden')"
results = []

SHOWN = "[...document.querySelectorAll('#boardColumns .board-column')].map(c => c.querySelector('.board-column-name').textContent)"
WIDTHS = "[...document.querySelectorAll('#boardColumns .board-column')].map(c => Math.round(c.getBoundingClientRect().width))"


def check(cond, label):
    results.append(("OK  " if cond else "FAIL") + " " + label)


def column(name):
    return f"[...document.querySelectorAll('#boardColumns .board-column')].find(c => c.querySelector('.board-column-name').textContent === {json.dumps(name)})"


async def main():
    login("yoshi@test.com")
    token = api.TOKEN
    board = call("GET", "/api/boards", expect=200)[1]["boards"][0]
    call("POST", f"/api/boards/{board['id']}/columns", {"name": "Revisión", "category": "doing"}, expect=201)
    board = call("GET", "/api/boards", expect=200)[1]["boards"][0]
    names = [c["name"] for c in board["columns"]]

    async def saved(order):
        body = await wait_api("/api/boards", lambda b: [c["name"] for c in b["boards"][0]["columns"]] == order)
        return [c["name"] for c in body["boards"][0]["columns"]] == order

    b = Browser()
    await b.start()

    async def center(js):
        return await b.js(f"(r => [r.x + r.width / 2, r.y + r.height / 2])(({js}).getBoundingClientRect())")

    async def mouse(kind, x, y, **extra):
        await b.send("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left",
                     buttons=0 if kind == "mouseReleased" else 1, clickCount=1, **extra)

    async def drag(start, to_x, release=True):
        x, y = start
        await mouse("mousePressed", x, y)
        for step in range(1, 9):
            await mouse("mouseMoved", x + (to_x - x) * step / 8, y)
        if release:
            await mouse("mouseReleased", to_x, y)

    async def open_board():
        await b.goto(BASE + "/", wait=2.5)
        await b.js(CLOSE_WELCOME)
        await b.js("document.getElementById('tabProjects').click()")
        await b.wait_for(f"{SHOWN}.length === {len(names)}")
        await asyncio.sleep(0.5)

    try:
        await b.viewport(1280, 900)
        await b.goto(BASE + "/api/health")   # same origin, without starting the app
        await b.js(f"localStorage.clear(); localStorage.setItem('access_token', {json.dumps(token)})")
        await open_board()
        check(await b.js("!document.querySelector('.column-edge, .column-move') && boardArrangeBar.classList.contains('hidden')"),
              "off, the board has nothing new but the button")
        even = await b.js(WIDTHS)
        header = await center(f"{column(names[0])}.querySelector('.board-column-name')")
        await drag(header, header[0] + 500)
        check(await b.js(SHOWN) == names, "off, dragging a column does nothing")

        # Dragging the first one to the third place
        await b.js("boardArrangeBtn.click()")
        st = await b.js("""({pressed: boardArrangeBtn.getAttribute('aria-pressed'), edges: document.querySelectorAll('.column-edge').length,
            inert: [...document.querySelectorAll('.board-cards')].every(l => l.inert), adds: [...document.querySelectorAll('.board-add')].some(f => f.offsetWidth)})""")
        check(st == {"pressed": "true", "edges": len(names), "inert": True, "adds": False}, f"on, the cards rest ({st})")
        header = await center(f"{column(names[0])}.querySelector('.board-column-name')")
        third = await center(column(names[2]))
        await drag(header, third[0] + 40, release=False)
        check(await b.js("!!document.querySelector('.column-drop-indicator') && getComputedStyle(document.querySelector('.board-column.dragging')).opacity === '0.5'"),
              "a line shows where it will land")
        await b.shot("board_arrange_drag_desktop", full=False)
        await mouse("mouseReleased", third[0] + 40, header[1])
        order = [names[1], names[2], names[0], *names[3:]]
        check(await b.js(SHOWN) == order and await saved(order), f"dropping it there moves it and saves ({order})")
        await b.wait_idle()

        # The arrows, several in a row, with the keyboard focus on the column that moves
        await b.js(f"{column(names[0])}.querySelector('[data-move=left]').click()")
        await b.js(f"{column(names[0])}.querySelector('[data-move=left]').click()")
        check(await b.js(SHOWN) == names and await saved(names), "the arrows move it back, two quick clicks included")
        await b.wait_idle()
        check(await b.js(f"document.activeElement === {column(names[0])}.querySelector('[data-move=right]')"),
              "the focus follows the column, also after saving")
        check(await b.js(f"{column(names[0])}.querySelector('[data-move=left]').disabled && {column(names[-1])}.querySelector('[data-move=right]').disabled"),
              "the first and the last one have nowhere to go")

        # Stretching the second one: its left edge stays, the ones after it share the rest
        before = await b.js(WIDTHS)
        left = await b.js(f"{column(names[1])}.getBoundingClientRect().left")
        edge = await center(f"{column(names[1])}.querySelector('.column-edge')")
        await drag(edge, edge[0] + 120)
        after = await b.js(WIDTHS)
        check(abs(after[1] - before[1] - 120) <= 2 and abs(after[0] - before[0]) <= 1
              and abs(await b.js(f"{column(names[1])}.getBoundingClientRect().left") - left) <= 1 and after[2] < before[2],
              f"stretching an edge changes that column and leaves the ones before it ({before} -> {after})")
        await b.shot("board_arrange_desktop", full=False)
        edge = await center(f"{column(names[1])}.querySelector('.column-edge')")
        await drag(edge, edge[0] - 900)
        check((await b.js(WIDTHS))[1] == 200, "never narrower than 200 px")
        await b.js(f"{column(names[1])}.querySelector('.column-edge').focus()")
        await b.js(f"{column(names[1])}.querySelector('.column-edge').dispatchEvent(new KeyboardEvent('keydown', {{key: 'ArrowRight', bubbles: true}}))")
        kept = await b.js(WIDTHS)
        check(kept[1] == 220, f"the arrow keys change it too ({kept})")

        # Escape leaves the mode; the widths stay, also after a reload
        await b.js("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
        check(await b.js("!document.querySelector('.column-edge') && boardArrangeBar.classList.contains('hidden')"), "Escape leaves the mode")
        await open_board()
        check(await b.js(WIDTHS) == kept, f"a reload keeps the widths ({await b.js(WIDTHS)})")

        # A hidden column keeps its place when another one moves
        await b.js(f"[...document.querySelectorAll('[data-filter-column]')].find(c => c.textContent.startsWith({json.dumps(names[1] + ' · ')})).click()")
        await b.js("boardArrangeBtn.click()")
        await b.js(f"{column(names[0])}.querySelector('[data-move=right]').click()")
        order = [names[1], names[2], names[0], *names[3:]]
        check(await saved(order), f"with one hidden, the order is of every column ({order})")
        await b.wait_idle()
        await b.js("document.querySelector('#boardFilters .filter-row .filter-clear').click()")

        # Back to the widths of always
        await b.js("boardArrangeReset.click()")
        check(await b.js(WIDTHS) == even and await b.js("boardArrangeReset.hidden"), f"Anchos de siempre brings them back ({await b.js(WIDTHS)})")
        await b.js("document.querySelector('[data-projects-view=list]').click()")
        check(await b.js("!arrangeState.on && boardArrangeBtn.classList.contains('hidden')"), "the list has no arrange mode")
        await b.js("document.querySelector('[data-projects-view=board]').click()")

        # A phone: one column at a time, only the arrows
        await b.viewport(390, 844, mobile=True)
        await open_board()
        await b.js("boardArrangeBtn.click()")
        current = "document.querySelector('.board-column.is-current')"
        name = await b.js(f"{current}.querySelector('.board-column-name').textContent")
        st = await b.js(f"""({{header: {current}.querySelector('.board-column-header').offsetHeight > 0,
            edge: getComputedStyle({current}.querySelector('.column-edge')).display,
            text: [...boardArrangeBar.querySelectorAll('p')].filter(p => p.offsetWidth).map(p => p.textContent),
            fits: document.documentElement.scrollWidth <= innerWidth + 1}})""")
        check(st == {"header": True, "edge": "none", "text": ["Mueve la columna con las flechas."], "fits": True},
              f"on a phone only the arrows show ({st})")
        await b.shot("board_arrange_phone", full=False)
        tabs = "[...document.querySelectorAll('.board-column-tab')].map(t => t.textContent.replace(/ \\d+$/, ''))"
        was = await b.js(tabs)
        move = "left" if was.index(name) else "right"
        await b.js(f"{current}.querySelector('[data-move={move}]').click()")
        now = await b.js(tabs)
        check(now != was and await b.js(f"{current}.querySelector('.board-column-name').textContent") == name and await saved(now),
              f"the tabs change order and the column stays on screen ({was} -> {now})")
        await b.js("document.getElementById('boardArrangeDone').click()")
        check(await b.js("!arrangeState.on"), "Listo leaves the mode")
        await b.wait_idle()
    finally:
        await b.close()

    print("\n".join(results))
    errors = [c for c in b.console if c.startswith(("[error]", "[exception]"))]
    print("console errors:", errors or "none")
    if any(r.startswith("FAIL") for r in results) or errors:
        raise AssertionError("\n".join(r for r in results if not r.startswith("OK")) + f"\nconsole errors: {errors}")


def test_board_arrange():
    asyncio.run(main())
