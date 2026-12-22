"""The page when something goes wrong or a hand is too quick: a server fault is shown, a double-click on OK does the
thing once, and a value that is not a number is not silently replaced. Needs Playwright, like test_ui_smoke.py."""

import pytest

from test_ui_smoke import HELPERS, TOKEN, page, server  # noqa: F401


@pytest.fixture
def app(page, server):  # noqa: F811
    page.goto(f"{server}/?token={TOKEN}")
    page.wait_for_function("window.app && app.version >= 0")
    page.evaluate(HELPERS)
    page.evaluate("""async () => { await app.run('batch', {commands: [
        {name: 'new_part', args: {}}, {name: 'create_sketch', args: {plane: 'Front'}},
        {name: 'sketch_rectangle', args: {sketch: 'Sketch1', corner1: [0, 0], corner2: [60, 40]}},
        {name: 'extrude', args: {sketch: 'Sketch1', depth: 20}}]}); }""")
    yield page
    page.unroute("**/api/command")


def features(page):  # noqa: F811
    return page.evaluate("app.api('/api/state').then(s => s.model.features.map(f => f.name))")


def fillet_panel(page):  # noqa: F811
    page.evaluate("app.setSelection([]); app.feature('fillet'); app.pm.accept({kind: 'edge', label: 'Edge<1>', value: 'Edge1'})")
    return page.locator("#pm .pm-actions button[title=OK]")


def test_double_click_on_a_panels_ok_makes_one_feature(app):
    fillet_panel(app).evaluate("b => { b.click(); b.click(); }")  # (both before the server has answered the first)
    app.wait_for_function("!app.pm.active")
    assert features(app) == ["Sketch1", "Boss-Extrude1", "Fillet1"]


def test_double_click_on_a_dialogs_ok_runs_it_once(app):
    app.evaluate("window.n = 0; app.modal('Once', '<p>x</p>', async () => { n++; await new Promise(r => setTimeout(r, 300)); })")
    app.locator("#modal-box .primary").dblclick()
    app.locator("#modal").wait_for(state="hidden")
    assert app.evaluate("n") == 1


def test_a_dialog_opened_by_ok_stays_open(app):
    app.evaluate("app.modal('First', '<p>x</p>', async () => app.modal('Second', '<p>the result</p>'))")
    app.locator("#modal-box .primary").click()
    app.locator("#modal-box", has_text="the result").wait_for()
    app.wait_for_timeout(100)
    assert app.evaluate("T.open()")
    app.evaluate("T.close()")


def test_ok_with_no_number_asks_for_one(app):
    ok = fillet_panel(app)
    radius = app.locator("#pm input[type=number]")
    radius.fill("")
    ok.click()
    app.locator("#pm .pm-msg.err", has_text="Radius: enter a number").wait_for()
    assert features(app) == ["Sketch1", "Boss-Extrude1"]
    radius.fill("2")
    ok.click()
    app.wait_for_function("!app.pm.active")
    assert features(app)[-1] == "Fillet1"


@pytest.mark.parametrize("answer", ["fault", "gone"])
def test_a_command_the_server_cannot_answer_is_reported(app, answer):
    app.route("**/api/command", lambda r: r.abort() if answer == "gone" else r.fulfill(status=500, body="Internal Server Error"))
    app.evaluate("app.run('undo').catch(() => {})")
    words = "is not answering" if answer == "gone" else "could not answer"
    app.locator("#toasts .err", has_text=words).first.wait_for(timeout=3000)


def test_a_fault_in_a_dialog_is_reported(app):
    app.evaluate("app.modal('Bad', '<p>x</p>', async () => null.x)")
    app.locator("#modal-box .primary").click()
    app.locator("#toasts .err", has_text="Something went wrong").wait_for(timeout=3000)
    app.evaluate("T.close()")


def test_an_answer_for_a_closed_panel_is_not_shown_in_the_next(app):
    held = []
    app.route("**/api/preview", lambda r: held.append(r))
    fillet_panel(app)
    app.wait_for_timeout(400)
    app.evaluate("app.pmCancel()")
    fillet_panel(app)
    held[0].fulfill(json={"ok": False, "error": "from the fillet"})
    app.wait_for_timeout(200)
    assert "from the fillet" not in app.locator("#pm").inner_text()
    app.unroute("**/api/preview")
    app.evaluate("app.pmCancel()")


def test_another_document_does_not_inherit_an_open_panel(app):
    fillet_panel(app)
    app.evaluate("app.run('new_part', {name: 'Other'})")
    app.wait_for_function("app.model.name === 'Other'")
    assert not app.evaluate("!!app.pm.active")


def test_another_document_does_not_inherit_the_sketch_being_edited(app):
    app.evaluate("app.enterSketch('Sketch1')")
    app.wait_for_function("app.sk.active")
    app.evaluate("""app.run('batch', {commands: [{name: 'new_part', args: {name: 'Third'}},
        {name: 'create_sketch', args: {plane: 'Front'}}]})""")
    app.wait_for_function("app.model.name === 'Third'")
    app.wait_for_timeout(300)
    assert not app.evaluate("!!app.sk.active")


def test_closing_the_document_closes_its_panel(app):
    app.evaluate("app.run('new_part', {name: 'Fourth'})")
    app.wait_for_function("app.model.name === 'Fourth'")
    app.evaluate("app.feature('fillet')")
    assert app.evaluate("!!app.pm.active")
    app.evaluate("app.run('close_document', {name: 'Fourth'})")
    app.wait_for_function("app.model.name !== 'Fourth'")
    assert not app.evaluate("!!app.pm.active")


def test_a_new_name_keeps_the_sketch_open(app):
    """Save As gives the document another name: it is still the same document."""
    app.evaluate("app.enterSketch('Sketch1')")
    app.wait_for_function("app.sk.active")
    app.evaluate("""(async () => { const api = app.api.bind(app); // (the state as after a rename)
        app.api = async (p, b) => { const r = await api(p, b); if (p.split('?')[0] === '/api/state') { const was = r.model.name;
            r.model.name = 'Renamed'; r.documents.documents.find((d) => d.name === was).name = 'Renamed'; } return r; };
        await app.refreshOnce(); app.api = api; })()""")
    assert app.evaluate("app.model.name === 'Renamed' && !!app.sk.active")
    app.evaluate("app.exitSketch(true)")
