"""Exercise the staged client in Chromium. All network traffic is intercepted."""

import argparse
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1] / 'rollout/library'
ORIGIN = 'https://library.test'


class Fixture:
    def __init__(self):
        self.signed_in = False
        self.games = {}
        self.places = {}
        self.copies = {}
        self.serial = 0

    def route(self, route):
        request = route.request
        url = urlparse(request.url)
        if url.hostname != 'library.test':
            return route.abort()
        if url.path in ('/', '/library.js', '/library.css'):
            return route.fulfill(path=ROOT / (url.path[1:] or 'index.html'))
        if not url.path.startswith('/api/'):
            return route.fulfill(status=404)
        method = request.method
        path = url.path[5:]
        data = request.post_data_json or {}
        self.serial += 1
        uid = str(self.serial)
        if path == 'auth/login':
            assert data in ({}, {'invitation': 'a' * 43})
            self.signed_in = True
            return route.fulfill(json={'authorize_url': ORIGIN + '/'})
        if not self.signed_in:
            return route.fulfill(status=401)
        if path == 'auth/logout':
            self.signed_in = False
        elif path == 'me':
            return route.fulfill(json={'id': 'owner'})
        elif path == 'collection' and method == 'GET':
            return route.fulfill(json=list(self.games.values()))
        elif path == 'locations' and method == 'GET':
            return route.fulfill(json=[dict(id=k, name=v, copy_count=list(self.copies.values()).count(k))
                                       for k, v in self.places.items()])
        elif path == 'copies':
            return route.fulfill(json=[dict(id=k, location_id=v) for k, v in self.copies.items()])
        elif path == 'copies/location':
            for box in data['copy_ids']:
                self.copies[box] = data['location_id']
        elif path == 'locations':
            if data['name'] in self.places.values():
                return route.fulfill(status=409)
            self.places[uid] = data['name']
        elif path.startswith('locations/'):
            place = path.split('/')[1]
            if method == 'DELETE':
                del self.places[place]
                for box, location in self.copies.items():
                    if location == place:
                        self.copies[box] = None
            else:
                self.places[place] = data['name']
        elif path == 'collection':
            self.games[uid] = dict(data, id=uid, copies=[])
        else:
            parts = path.split('/')
            item = self.games[parts[1]]
            if method == 'PUT':
                item.update(data)
            elif method == 'POST':
                item['copies'].append(uid)
                self.copies[uid] = None
            elif len(parts) == 4:
                item['copies'].remove(parts[3])
                del self.copies[parts[3]]
            else:
                for box in item['copies']:
                    del self.copies[box]
                del self.games[parts[1]]
        route.fulfill(status=204)


def check(browser, device, width, height, args):
    page = browser.new_page(viewport={'width': width, 'height': height}, has_touch=width < 600)
    fixture = Fixture()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.route('**/*', fixture.route)
    page.set_default_timeout(4000)

    def click(name):
        page.get_by_role('button', name=name, exact=True).click()
        page.wait_for_selector('body:not([aria-busy])')

    def move(name):
        page.locator('#destination').select_option(label=name)
        click('Переместить')

    page.goto(ORIGIN + '/#login-failed')
    expect(page.locator('#status')).to_contain_text('Вход отклонён')
    page.get_by_label('Код приглашения').fill('bad')
    click('Принять приглашение')
    expect(page.locator('#status')).to_contain_text('43')
    page.get_by_label('Код приглашения').fill('a' * 43)
    click('Принять приглашение')
    expect(page.locator('#summary')).to_contain_text('первую игру')
    click('Места хранения')
    for place in ['Гостиная', 'На даче', 'Кабинет']:
        page.get_by_label('Новое место').fill(place)
        click('Добавить место')
    click('Переименовать: Кабинет')
    page.locator('#name').fill('Шкаф у окна')
    click('Сохранить')
    click('Места хранения')
    for title, count in [('Каркассон', 2), ('Азул', 1), ('Крылья', 1), ('Дюна: Империя', 0),
                         ('Билет на поезд: Европа', 1), ('Остров духов', 0)]:
        click('Добавить игру')
        page.locator('#name').fill(title)
        if not count:
            page.locator('#wish' if title == 'Остров духов' else '#order').check()
        click('Сохранить')
        for _ in range(count):
            click('Добавить коробку: ' + title)
    checks = page.locator('.box input')
    checks.nth(0).check()
    checks.nth(2).check()
    page.locator('#search').fill('карк')
    expect(checks.first).to_be_checked()
    expect(page.locator('#selected')).to_have_text('Выбрано: 1')
    page.locator('#search').clear()
    expect(checks.nth(2)).not_to_be_checked()
    checks.nth(2).check()
    move('Гостиная')
    checks.nth(1).check()
    move('На даче')
    checks.nth(3).check()
    move('Шкаф у окна')
    expect(page.locator('article').first).to_contain_text('Гостиная')
    expect(page.locator('article').first).to_contain_text('На даче')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.evaluate('scrollTo(0,0); document.activeElement.blur()')
    if args.capture:
        args.capture.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=args.capture / (device + '.png'), full_page=True)
    if args.preview:
        page.pause()
    page.locator('#filter').select_option(label='Гостиная')
    expect(checks).to_have_count(2)
    checks.first.check()
    checks.last.check()
    move('Без места')
    expect(checks).to_have_count(0)
    page.locator('#filter').select_option(label='Без места')
    expect(checks).to_have_count(3)
    page.locator('#filter').select_option(label='Все места')
    click('Места хранения')
    click('Удалить место: На даче')
    page.locator('#save').click()
    expect(page.locator('article').first.get_by_text('Без места')).to_have_count(2)
    click('Места хранения')
    page.locator('#search').fill('карк')
    expect(page.locator('article')).to_have_count(1)
    click('Изменить: Каркассон')
    page.locator('#name').fill('Каркассон <img>')
    click('Сохранить')
    page.locator('#search').fill('карк')
    expect(page.locator('article h2')).to_have_text('Каркассон <img>')
    click('Удалить: Каркассон <img>, Коробка 1')
    page.locator('#save').click()
    expect(checks).to_have_count(1)
    click('Удалить игру: Каркассон <img>')
    page.locator('#save').click()
    expect(page.locator('article')).to_have_count(0)
    click('Выйти')
    expect(page.locator('#games')).to_be_empty()
    click('Войти')
    expect(page.locator('article')).to_have_count(5)
    fixture.signed_in = False
    click('Добавить коробку: Азул')
    expect(page.locator('#guest')).to_be_visible()
    expect(page.locator('#games')).to_be_empty()
    assert not errors, errors
    page.close()
    print(device, 'passed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--capture', type=Path)
    parser.add_argument('--preview', action='store_true')
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not args.preview)
        check(browser, 'desktop', 1366, 850, args)
        check(browser, 'mobile', 390, 844, args)
        browser.close()
