"""Перед входом в комнату. Запуск при работающем Vite: python tests/live/scenario_prejoin_retry.py.
API и ответы Permissions подставные. Захват и освобождение потоков проверяются на тестовых устройствах Chromium.
"""
import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


HOST = os.getenv("PEREGOVORKA_URL", "http://127.0.0.1:5173")
SETUP = """
localStorage.setItem("pg:cookieNotice", "1")
window.tracks = []
// Изменение доступа без события change, например после возврата в браузер.
navigator.permissions.query = async () => Object.assign(new EventTarget(), {state: window.access})
const capture = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
navigator.mediaDevices.getUserMedia = async constraints => {
    if (window.delayMic && constraints.audio) {
        window.delayMic = false
        return new Promise((_, reject) => {
            window.failOld = () => reject(new DOMException("Device removed", "NotFoundError"))
        })
    }
    const stream = await capture(constraints)
    window.tracks.push(...stream.getTracks())
    return stream
}
"""


def check(browser, mode, width):
    page = browser.new_page(viewport={"width": width, "height": 844})
    errors = []
    page.on("pageerror", lambda e: errors.append(e.stack))
    page.route_web_socket("**/api/**", lambda ws: None)
    access = "denied" if mode in ("permissions", "leader") else "granted"
    page.add_init_script(SETUP + f"window.access = '{access}'")
    room = {"id": "test", "name": "Планёрка", "slug": "test", "camera_allowed": mode == "permissions",
            "room_type": "presentation" if mode in ("viewer", "leader") else "regular", "can_manage": mode == "leader"}
    replies = {
        "/auth/me": {"user": {"id": "u", "sam_account_name": "employee", "display_name": "Сотрудник", "is_admin": False}, "csrf_token": "mock"},
        "/public/privacy": {"cookie_text": ""}, "/calls": {"items": []}, "/legal/pending": {"items": []},
        "/rooms/resolve/test": {**room, "canonical": True, "room": room},
    }
    page.route("**/api/v1/**", lambda r: r.fulfill(json=replies.get(urlsplit(r.request.url).path.removeprefix("/api/v1"), {})))
    page.goto(HOST + "/rooms/test")
    panel = page.locator(".precheck")
    ready = panel.get_by_text("работает", exact=True)

    def shot(state):
        if folder := os.getenv("SMOKE_OUT"):
            page.screenshot(path=Path(folder) / f"prejoin-{mode}-{state}-{width}.png", full_page=True, animations="disabled")

    if mode == "viewer":
        expect(page.locator(".pj-chips")).to_contain_text("в режиме зрителя")
        expect(panel).to_have_count(0)
        assert not page.evaluate("tracks.length")
    else:
        if access == "denied":
            retry = panel.get_by_role("button", name="Проверить снова")
            expect(retry).to_be_visible()
            facts = page.locator(".pj-chips")
            expect(facts).to_contain_text("без микрофона" if mode == "leader" else "Микрофон заблокирован")
            if mode == "leader":
                expect(page.locator(".pj-micstate")).not_to_contain_text("сразу будет слышно")
                page.get_by_role("radio", name="Выключен").click()
            if mode == "permissions":
                expect(retry).to_be_in_viewport(ratio=1)
            shot("denied")
            page.evaluate("window.access = 'granted'")
            retry.click()
            expect(retry).not_to_be_visible()
            if mode == "leader":
                expect(facts).to_contain_text("микрофон выключен")
                expect(page.get_by_role("radio", name="Выключен")).to_be_checked()
            else:
                expect(facts).to_contain_text("Микрофон включится сразу")
                page.wait_for_function("tracks.some(t => t.kind === 'video' && t.readyState === 'ended')", timeout=5000)
        else:
            probe = panel.get_by_role("button", name="Проверить микрофон")
            page.evaluate("window.delayMic = true")
            probe.click()
            page.wait_for_function("!!window.failOld")
            probe.click()
            page.evaluate("failOld()")
        expect(ready).to_be_visible()
        expect(panel.get_by_role("button", name="Разрешить доступ")).to_have_count(0)
        shot("active")
        expect(panel.get_by_role("alert")).to_have_count(0)
        assert page.evaluate("tracks.filter(t => t.readyState === 'live').map(t => t.kind)") == ["audio"]
        # stop() сам событие ended не посылает. При отключении устройства его присылает браузер.
        page.evaluate("() => { const t = tracks.find(t => t.kind === 'audio'); t.stop(); t.dispatchEvent(new Event('ended')) }")
        expect(ready).not_to_be_visible()
        expect(panel.get_by_role("button", name="Проверить микрофон")).to_be_enabled()
        expect(page.get_by_role("button", name="Войти в переговорку")).to_be_enabled()
        shot("disconnected")
    assert not errors, errors
    page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("BROWSER_PATH"), args=[
            "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required"
        ])
        for scenario, size in (("viewer", 390), ("race", 1366), ("permissions", 390), ("leader", 1366)):
            check(browser, scenario, size)
            print("OK", scenario)
        browser.close()
