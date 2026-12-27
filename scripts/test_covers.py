"""Offline browser smoke tests: python -m unittest scripts.test_covers."""

import json
import unittest
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "http://localhost"
GAMES = json.loads((ROOT / "data/games.json").read_text())


def variants(index):
    return [
        {
            "src": f"/images/covers/{index:064x}-{size}.webp",
            "width": size,
            "height": size if index % 2 else size // 2,
        }
        for size in (320, 640, 960)
    ]


class CoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 1280, "height": 800})
        self.addCleanup(self.page.close)
        self.requests = []
        self.page.route("**/*", self.route)
        self.covers = {game["image"]: variants(i) for i, game in enumerate(GAMES["own"])}

    def route(self, route):
        path = route.request.url.removeprefix(ORIGIN)
        self.requests.append(path)
        if path.startswith("https:"):
            return route.abort()
        if path == "/images/manifest.json":
            if self.covers is None:
                return route.fulfill(status=503)
            return route.fulfill(json={"covers": self.covers})
        if path.startswith("/images/covers/"):
            if path == variants(1)[0]["src"]:
                return route.fulfill(status=404)
            return route.fulfill(path=ROOT / "assets/favicon-32x32.png")
        if path in {"/index.html", "/main.js", "/styles.css"}:
            return route.fulfill(path=ROOT / "rollout/covers" / path.lstrip("/"))
        return route.fulfill(path=ROOT / path.lstrip("/"))

    def open_collection(self):
        self.page.goto(ORIGIN + "/index.html")
        expect(self.page.locator("#loader")).to_have_count(0)
        expect(self.page.locator(".game")).to_have_count(sum(map(len, GAMES.values())))
        self.assertEqual(self.requests.count("/data/games.json"), 1)
        self.assertEqual(self.requests.count("/images/manifest.json"), 1)
        self.assertEqual([url for url in self.requests if url.startswith("https:")],
                         ["https://umami.alchemmist.xyz/script.js"])

    def test_responsive_mosaic(self):
        self.covers[GAMES["own"][2]["image"]][0]["src"] = "https://example.com/image.webp"
        self.open_collection()
        cards = self.page.locator("#ownMosaic .game")
        expect(cards.first.locator("img")).to_have_attribute("fetchpriority", "high")
        expect(cards.last.locator("img")).to_have_attribute("loading", "lazy")
        expect(cards.nth(1).locator(".overlay")).to_have_css("opacity", "1")
        expect(cards.first).to_have_css("height", "160px")
        expect(cards.nth(4)).to_have_css("top", "160px")
        self.assertLess(sum(url.startswith("/images/covers/") for url in self.requests), len(self.covers))
        self.page.set_viewport_size({"width": 390, "height": 844})
        expect(cards.first).to_have_css("width", "195px")
        expect(cards.nth(2)).to_have_css("top", "97.5px")

    def test_missing_manifest(self):
        self.covers = None
        self.open_collection()
        expect(self.page.locator(".game img")).to_have_count(0)
        expect(self.page.locator(".overlay").first).to_have_css("opacity", "1")
        expect(self.page.locator(".title a").first).to_have_text(GAMES["own"][0]["name"])
