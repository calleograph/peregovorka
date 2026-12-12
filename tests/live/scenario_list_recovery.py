"""Локальная SPA с подставным API. Запуск при работающем npm run dev: python tests/live/scenario_list_recovery.py."""
import os
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright


HOST = os.getenv("PEREGOVORKA_URL", "http://127.0.0.1:5173")
USER = {"id": "test", "display_name": "Сотрудник", "sam_account_name": "test", "is_admin": False}


def meeting(i, name):
    return {"id": str(i), "room_id": str(i), "room_name": name, "started_at": "2026-10-01T10:00:00Z",
            "ended_at": "2026-10-01T10:30:00Z", "participants": [], "segments": 0, "protocols": 0}


def check(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 800}, has_touch=width < 500)
    page.add_init_script('localStorage.setItem("pg:cookieNotice", "1")')
    page.route_web_socket("**/api/**", lambda ws: None)
    calls, errors = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def respond(route):
        url = urlsplit(route.request.url)
        path = url.path.removeprefix("/api/v1")
        data = {"/auth/me": {"user": USER, "csrf_token": "mock"}, "/calls": {"items": []},
                "/legal/pending": {"items": []}, "/public/privacy": {"cookie_text": ""}}.get(path, {})
        if path in ("/meetings", "/meetings/search"):
            params = parse_qs(url.query)
            assert "q" not in params
            offset = int(params["offset"][0])
            q = route.request.post_data_json["q"] if path.endswith("/search") else ""
            calls.append((q, offset))
            if q == "Комната 30":
                return route.fulfill(status=405, json={"detail": "Сервер прежней версии"})
            if q:
                data = [meeting(101, "Группа 50%_А")] if q == "50%_А" else []
            elif offset == 0:
                data = [meeting(i, f"Комната {i}") for i in range(30)]
                data[0]["participants"] = [{"user_id": str(i), "display_name": f"Участник {i}"} for i in range(7)]
            elif calls.count(("", 30)) == 1:
                return route.fulfill(status=503, json={"detail": "Временный сбой"})
            else:
                data = [meeting(29, "Комната 29"), meeting(30, "Комната 30")]
        route.fulfill(json=data)

    page.route("**/api/v1/**", respond)
    page.goto(HOST + "/history")
    rows = page.locator(".hist-table tbody tr")
    footer = page.locator(".list-footer")
    expect(rows).to_have_count(30)
    expand = rows.first.locator(".h-expand")
    expect(expand).to_have_text("+ 3 участника")
    expand.click()
    expect(rows.first).to_contain_text("Участник 6")
    expand.press("Enter")
    expect(rows.first).not_to_contain_text("Участник 6")
    expect(rows.first.get_by_role("button", name="Админ")).to_have_count(0)
    download = rows.nth(4).get_by_role("button", name="Скачать")
    download.evaluate("el => el.scrollIntoView({block:'end'})")
    download.press("Enter")
    panel = page.locator(".menu-pop")
    expect(panel).to_be_visible()
    assert panel.evaluate("el => {const r = el.getBoundingClientRect(); return r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight}")
    page.keyboard.press("ArrowDown")
    expect(panel.locator("a").nth(1)).to_be_focused()
    page.keyboard.press("Escape")
    expect(download).to_be_focused()
    expect(panel).not_to_be_visible()
    footer.scroll_into_view_if_needed()
    expect(footer).to_contain_text("Временный сбой")
    expect(footer).not_to_contain_text("Показано всё")
    retry = footer.get_by_role("button", name="Повторить загрузку")
    if width < 500:
        retry.tap()
    else:
        retry.press("Enter")
    expect(rows).to_have_count(31)
    assert calls[-2:] == [("", 30), ("", 30)], calls
    search = page.get_by_label("Поиск по истории")
    search.fill("50")
    search.fill("  50%_А  ")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("Группа 50%_А")
    assert calls[-1] == ("50%_А", 0) and ("50", 0) not in calls
    search.fill("другая комната")
    expect(footer).to_contain_text("Ничего не найдено")
    expect(rows).to_have_count(0)
    page.get_by_role("button", name="Показать все встречи").click()
    expect(search).to_have_value("")
    expect(rows).to_have_count(30)
    search.fill("Комната 30")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("Комната 30")
    assert calls[-3:] == [("Комната 30", 0), ("", 0), ("", 30)]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors, errors
    page.close()


def journal_test(browser):
    page = browser.new_page(viewport={"width": 1366, "height": 900})
    page.add_init_script('localStorage.setItem("pg:cookieNotice", "1")')
    page.route_web_socket("**/api/**", lambda ws: None)
    calls, errors, delayed = [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def respond(route):
        url = urlsplit(route.request.url)
        path = url.path.removeprefix("/api/v1")
        data = {"/auth/me": {"user": {**USER, "is_admin": True}, "csrf_token": "mock"}, "/calls": {"items": []},
                "/legal/pending": {"items": []}, "/public/privacy": {"cookie_text": ""},
                "/admin/setup/status": {"show": False}, "/admin/attention": {"counts": {"warning": 0, "critical": 0}},
                "/admin/journal/facets": {"users": [], "rooms": [], "categories": []}}.get(path, {})
        if path == "/admin/journal/stats":
            return route.fulfill(status=503, json={"detail": "Нет показателей"})
        if path == "/admin/journal":
            params = parse_qs(url.query)
            if "q" in params:
                return route.fulfill(json={"items": [], "next_cursor": None})
            if "before_id" not in params and 201 in calls:
                assert params["after_id"] == ["300"]
                delayed.append(route)
                return
            before = int(params.get("before_id", [301])[0])
            calls.append(before)
            rows = [{"id": i, "at": "2026-10-01T10:00:00Z", "level": "info", "message": f"Событие {i}"}
                    for i in range(before - 1, before - 101, -1)]
            data = {"items": rows, "next_cursor": rows[-1]["id"] if before > 101 else None}
        route.fulfill(json=data)

    page.route("**/api/v1/**", respond)
    page.goto(HOST + "/admin?tab=journal")
    pane = page.locator(".journal-scroll")
    expect(pane.locator("tbody tr")).to_have_count(100)
    expect(pane.locator("tbody .journal-message").first).to_have_css("display", "table-cell")
    timestamp = pane.locator("tbody .nowrap button").first
    expect(timestamp).to_have_css("font-size", "13px")
    timestamp.press("Enter")
    expect(pane.locator(".detail")).to_contain_text("Событие 300")
    timestamp.press("Enter")
    expect(pane.locator(".detail")).to_have_count(0)
    pixel = page.get_by_label("Пиксельный шрифт")
    pixel.check()
    expect(pane).to_have_class("journal-scroll pixel")
    pixel.uncheck()
    dense = page.get_by_label("Компактно", exact=True)
    dense.check()
    expect(timestamp).to_have_css("font-size", "12px")
    dense.uncheck()
    assert pane.evaluate("e => e.scrollWidth <= e.clientWidth || getComputedStyle(e).overflowX === 'auto'")
    pane.scroll_into_view_if_needed()
    page.wait_for_timeout(800)
    assert 201 not in calls
    pane.evaluate("el => el.scrollTop = el.scrollHeight")
    expect(pane.locator("tbody tr")).to_have_count(200)
    assert calls[-1] == 201
    with page.expect_request("**/api/v1/admin/journal?*", timeout=15000):
        page.get_by_label("Автообновление", exact=True).check()
    page.get_by_label("Поиск по журналу").fill("нет совпадений")
    expect(pane).to_contain_text("По этим условиям записей нет")
    delayed[0].fulfill(json={"items": [{"id": 400, "level": "info", "message": "Старый фильтр"}], "next_cursor": None})
    page.wait_for_timeout(300)
    expect(pane.locator("tbody tr")).to_have_count(0)
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    expect.set_options(timeout=15000)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("BROWSER_PATH"))
        for size in (1366, 390):
            check(browser, size)
            print("OK", size)
        journal_test(browser)
        print("OK journal")
        browser.close()
