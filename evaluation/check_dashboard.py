"""Exercise the local simulator in Chromium with a disposable database."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def exercise(browser, url):
    page = browser.new_page(viewport={"width": 1280, "height": 880})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(15000)
    page.goto(url)

    def capture(name, selector):
        if os.getenv("SCREEN_DIR"):
            path = Path(os.environ["SCREEN_DIR"]) / (name + ".png")
            page.locator(selector).screenshot(path=path)

    def login(user):
        page.fill("#login [name=username]", user)
        page.fill("#login [name=password]", user + "-demo")
        page.click("#login button")
        page.wait_for_function("online && Boolean(reading?.mode)")

    def view(name):
        page.click(f'[data-view="{name}"]')
        assert page.locator(f'[data-panel="{name}"]').first.is_visible()

    capture("login", "#sign-in")
    login("quanly")
    page.wait_for_function("rooms.length === 2 && rooms.every(room => room.online && room.reading)")
    capture("rooms", "#overview")
    capture("live", "#room-detail")
    view("settings")
    page.wait_for_selector('#vacancy-settings')
    capture("thresholds", "#config-card")
    page.fill('[name=vacancy_seconds]', '5')
    page.click('#config button')
    page.wait_for_function("reading.config.vacancy_seconds === 5")
    page.click("#account-management summary")
    page.wait_for_selector("#account-list tr")
    capture("accounts", "#account-management")
    page.click("#sim-controls summary")
    page.click('[data-scenario="hot"]')
    page.wait_for_function("reading.scenario === 'hot' && reading.profile === 'vacant' && !reading.fan")
    page.click('[data-scenario="occupied"]')
    page.wait_for_function("reading.profile === 'occupied' && reading.fan_reason === 'temperature' && reading.fan")
    page.click('[data-scenario="empty"]')
    page.wait_for_function("reading.profile === 'vacant' && !reading.fan")
    page.click('[data-scenario="high"]')
    page.wait_for_function("reading.fan && document.querySelector('#fan-context').textContent.includes('vượt')")
    view("live")
    page.click('[data-mode="manual"]')
    page.wait_for_function("reading.mode === 'manual' && document.querySelector('#fan-context').textContent.includes('thủ công')")
    page.click('[data-fan="false"]')
    page.wait_for_function("!reading.fan")
    capture("manual", "#room-detail")
    view("schedule")
    page.fill('#timetable-form [name=title]', 'IoT và ứng dụng')
    for key, offset in [('start', 600), ('end', 4200)]:
        value = page.evaluate(f'dateValue(Date.now()/1000 + {offset}).slice(0,16)')
        page.fill(f'#timetable-form [name={key}]', value)
    page.click('#class-save')
    page.wait_for_selector('#predictions li')
    assert not page.locator('#predictions button').count()
    capture("schedule", "#room-detail")
    view("history")
    page.wait_for_selector("#charts svg")
    capture("history", '[data-panel="history"]')
    page.set_viewport_size({"width": 375, "height": 800})
    for name in ("live", "schedule", "history", "settings"):
        view(name)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
    page.click("#logout")
    page.wait_for_selector("#sign-in")
    login("giangvien")
    assert page.is_hidden("#settings-button") and page.is_hidden("#sim-controls")
    view("schedule")
    assert page.is_hidden("#timetable-form")
    assert not errors, errors


if __name__ == "__main__":
    with socket.socket() as web, socket.socket() as mqtt:
        web.bind(("127.0.0.1", 0))
        mqtt.bind(("127.0.0.1", 0))
        ports = [str(sock.getsockname()[1]) for sock in (web, mqtt)]
    url = "http://127.0.0.1:" + ports[0]
    with tempfile.TemporaryDirectory() as data:
        server = subprocess.Popen(
            [sys.executable, "run.py", "--web-port", ports[0], "--mqtt-port", ports[1]],
            cwd=ROOT, env={**os.environ, "DATA_DIR": data}, stdout=subprocess.DEVNULL,
            stderr=subprocess.STDOUT)
        try:
            for _ in range(60):
                try:
                    with urlopen(url, timeout=1):
                        break
                except OSError:
                    time.sleep(.2)
            with sync_playwright() as driver:
                browser = driver.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
                exercise(browser, url)
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=15)
