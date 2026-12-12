"""Главная на узком и широком экране. Локальная SPA с подставным API, без данных рабочей установки."""
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


HOST = os.getenv("PEREGOVORKA_URL", "http://127.0.0.1:5173")


def check(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 844}, has_touch=width < 600)
    page.add_init_script('localStorage.setItem("pg:cookieNotice", "1")')
    page.route_web_socket("**/api/**", lambda ws: None)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    user = dict(id="test1", display_name="Сотрудник", sam_account_name="test", is_admin=True)
    rooms = [dict(id=str(i), slug=f"test{i}", name=name, max_participants=8, auto_record=i == 1)
             for i, name in enumerate(["Северная", "Зал совещаний"])]
    now = datetime.now(timezone.utc)
    meetings = [dict(id=f"m{i}", name=name, kind="scheduled", url=f"/m/test{i}", can_join=True, mine=i == 0,
                     start=(now + timedelta(minutes=10)).isoformat(), end=(now + timedelta(hours=1)).isoformat(),
                     invitees=dict(count=1, names=["Сотрудник"], can_list=True))
                for i, name in enumerate(["Планёрка", "Совет"])]
    responses = {"/auth/me": {"user": user, "csrf_token": "mock"}, "/calls": {"items": []},
                 "/legal/pending": {"items": []}, "/public/privacy": {"cookie_text": ""},
                 "/rooms": rooms, "/rooms/upcoming": {"server_time": now.isoformat(), "items": meetings},
                 "/rooms/m0/invitees": {"items": [{"name": "Участник"}]}, "/calendar/status": {"available": True},
                 "/rooms/temporary/policy": {"enabled": True, "can_create": True},
                 "/rooms/peer/policy": {"enabled": True, "can_create": True}}
    failures = {"/rooms/m0/invitees": 503}

    def respond(route):
        path = urlsplit(route.request.url).path.removeprefix("/api/v1")
        if path in failures:
            return route.fulfill(status=failures[path], json={"detail": "Повторите запрос"})
        route.fulfill(json=responses.get(path, {}))

    def refresh():
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")

    page.route("**/api/**", respond)
    page.goto(HOST)
    counts = page.locator(".chips .n")
    expect(counts).to_have_text(["3", "1", "2", "0", "0", "2"])
    expect(page.locator(".next-meeting")).to_have_attribute("href", "/m/test0")
    assert page.locator(".next-meeting").bounding_box()["y"] >= page.locator(".hero-calendar").evaluate(
        "e => e.getBoundingClientRect().bottom") or width > 600
    if width == 390:
        assert page.locator(".upc-go").first.evaluate(
            "e => e.getBoundingClientRect().bottom < document.querySelector('.rail').getBoundingClientRect().top")
    page.locator(".upc-head input").check()
    expect(counts.first).to_have_text("4")
    page.locator(".upc-head input").uncheck()
    page.keyboard.press("Control+k")
    search = page.locator(".rooms-toolbar input")
    expect(search).to_be_focused()
    search.fill("ПЛАНЕРКА")
    expect(counts.first).to_have_text("1")
    search.press("Escape")
    expect(counts.first).to_have_text("3")
    search.fill("несуществующая")
    page.locator(".directory-empty button").click()
    expect(search).to_be_focused()
    people = page.locator(".upc-people.link")
    people.focus()
    people.press("Enter")
    expect(page.locator(".upc-pop p")).to_contain_text("Повторите запрос")
    page.keyboard.press("Escape")
    failures.clear()
    people.press("Enter")
    expect(page.locator(".upc-pop-list")).to_contain_text("Участник")
    people.press("Tab")
    expect(page.locator(".upc-pop")).to_be_focused()
    page.keyboard.press("Escape")
    expect(people).to_be_focused()
    people.press("Enter")
    expect(page.locator(".upc-pop-list")).to_be_visible()
    meetings[0]["invitees"]["can_list"] = False
    refresh()
    expect(page.locator(".upc-pop")).to_have_count(0)
    expect(people).to_have_count(0)
    page.locator(".room-pin").last.click()
    expect(page.locator(".rc-title h2").first).to_have_text("Зал совещаний")
    page.get_by_role("button", name="Список", exact=True).click()
    page.reload()
    first = page.locator(".rm-name").first
    expect(first).to_have_text("Зал совещаний")
    expect(page.locator(".rm").first.get_by_text("Запись сразу")).to_be_visible()
    failures["/rooms"] = 503
    refresh()
    expect(page.locator(".directory-error")).to_contain_text("последние доступные данные")
    expect(first).to_have_text("Зал совещаний")
    failures.clear()
    page.locator(".directory-error button").click()
    expect(page.locator(".directory-error")).to_have_count(0)
    failures["/rooms"] = 403
    refresh()
    expect(page.locator(".directory-error")).to_be_visible()
    expect(first).to_have_count(0)
    failures.clear()
    user["id"] = "test2"
    page.reload()
    expect(first).to_have_text("Северная")
    expect(page.locator('.room-pin[aria-pressed=true]')).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    expect.set_options(timeout=8000)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("BROWSER_PATH"))
        for size in (1366, 390, 320):
            check(browser, size)
            print("OK", size)
        browser.close()
