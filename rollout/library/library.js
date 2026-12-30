const $ = (id) => document.getElementById(id);
const dialog = document.querySelector('dialog');
const chosen = new Set();
let games = [],
  places = [],
  boxes = new Map(),
  busy = false,
  save;

function node(tag, text, style) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (style) el.className = style;
  return el;
}

function action(text, handler, label, style) {
  const button = node('button', text, style);
  button.type = 'button';
  button.onclick = handler;
  if (label) button.setAttribute('aria-label', label);
  return button;
}

async function api(path, method = 'GET', body) {
  const response = await fetch('/api/' + path, {
    method,
    cache: 'no-store',
    redirect: 'error',
    signal: AbortSignal.timeout(15000),
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: JSON.stringify(body),
  });
  if (!response.ok) throw Object.assign(new Error(), { status: response.status });
  if (response.status !== 204) return response.json();
}

function signedOut(message) {
  dialog.close();
  $('library').hidden = $('logout').hidden = $('retry').hidden = true;
  $('guest').hidden = false;
  $('status').textContent = message;
  games = [];
  places = [];
  boxes.clear();
  chosen.clear();
  $('games').replaceChildren();
  $('place-list').replaceChildren();
  $('filter').replaceChildren();
  $('destination').replaceChildren();
  $('places').hidden = true;
  $('manage').setAttribute('aria-expanded', 'false');
  $('search').value = '';
  $('editor').reset();
  $('create-place').reset();
  $('join').reset();
  selection();
  $('warning').textContent = $('dialog-title').textContent = $('summary').textContent = '';
  save = null;
}

async function run(task) {
  if (busy) return;
  busy = true;
  const active = document.activeElement;
  $('status').textContent = $('error').textContent = '';
  document.body.setAttribute('aria-busy', 'true');
  for (const target of document.querySelectorAll('main,header,dialog')) target.inert = true;
  try {
    await task();
  } catch (error) {
    if (error.status === 401) return signedOut('Сеанс завершён. Войдите снова.');
    const messages = {
      403: 'Не удалось подтвердить доступ. Проверьте приглашение и войдите снова.',
      404: 'Данные изменились. Обновите коллекцию.',
      409: 'Такое место уже есть. Укажите другое название.',
      422: 'Проверьте введённые данные.',
    };
    $(dialog.open ? 'error' : 'status').textContent =
      messages[error.status] || 'Нет ответа от сервера. Проверьте подключение и обновите данные.';
    $('retry').hidden = error.status === 409 || error.status === 422;
    if (!dialog.open) $('status').scrollIntoView({ block: 'nearest' });
  } finally {
    for (const target of document.querySelectorAll('main,header,dialog')) target.inert = false;
    document.body.removeAttribute('aria-busy');
    busy = false;
    if (active.isConnected && !active.closest('[hidden]')) active.focus({ preventScroll: true });
  }
}

function edit(title, submit, { value, game, warning = '' } = {}) {
  save = submit;
  $('dialog-title').textContent = title;
  $('warning').textContent = warning;
  $('error').textContent = '';
  $('field').hidden = $('name').disabled = !!warning;
  $('name').maxLength = game ? 200 : 100;
  $('name').value = value || '';
  $('flags').hidden = !game;
  $('wish').checked = !!game?.wishlist;
  $('order').checked = !!game?.preordered;
  $('save').textContent = warning ? 'Удалить' : 'Сохранить';
  $('save').className = warning ? 'danger' : 'primary';
  dialog.showModal();
  (warning ? $('cancel') : $('name')).focus();
}

function gameEditor(game = {}) {
  edit(
    game.id ? 'Изменить игру' : 'Добавить игру',
    (name) =>
      change(
        game.id ? `collection/${game.id}` : 'collection',
        game.id ? 'PUT' : 'POST',
        { title: name, wishlist: $('wish').checked, preordered: $('order').checked },
        game.id ? 'Изменения сохранены.' : 'Игра добавлена.',
      ),
    { value: game.title, game },
  );
}

function remove(path, title, warning) {
  edit(title, () => change(path, 'DELETE', undefined, 'Удалено.'), { warning });
}

function showPlaces() {
  const list = $('place-list');
  list.replaceChildren();
  for (const place of places) {
    const row = node('div', undefined, 'row');
    const path = `locations/${place.id}`;
    row.append(
      node('strong', place.name),
      node('span', `Коробок: ${place.copy_count}`),
      action(
        'Переименовать',
        () =>
          edit(
            'Переименовать место',
            (name) => change(path, 'PUT', { name }, 'Место переименовано.'),
            { value: place.name },
          ),
        `Переименовать: ${place.name}`,
      ),
      action(
        'Удалить',
        () =>
          remove(
            path,
            'Удалить место?',
            `«${place.name}». Все коробки останутся в коллекции без назначения.`,
          ),
        `Удалить место: ${place.name}`,
        'quiet',
      ),
    );
    list.append(row);
  }
}

function selection() {
  $('move').hidden = !chosen.size;
  $('selected').textContent = `Выбрано: ${chosen.size}`;
  if (!chosen.size) $('destination').value = '';
}

function card(game, visible, names) {
  const article = node('article');
  const path = `collection/${game.id}`;
  article.append(node('h2', game.title));
  const flags = [game.wishlist && 'Хочу купить', game.preordered && 'Предзаказ'].filter(Boolean);
  if (flags.length) article.append(node('p', flags.join(' · '), 'flags'));
  if (!game.copies.length) article.append(node('p', 'Нет коробок'));
  for (const [index, id] of game.copies.entries()) {
    if (!visible.has(id)) continue;
    const row = node('div', undefined, 'box');
    const label = node('label');
    const check = node('input');
    check.type = 'checkbox';
    check.checked = chosen.has(id);
    check.onchange = () => {
      if (check.checked) chosen.add(id);
      else chosen.delete(id);
      selection();
    };
    const number = `Коробка ${index + 1}`;
    const place = !boxes.has(id)
      ? 'Обновите данные'
      : boxes.get(id) === null
        ? 'Без места'
        : names.get(boxes.get(id)) || 'Обновите данные';
    check.setAttribute('aria-label', `${game.title}, ${number}, ${place}`);
    const description = node('span');
    description.append(node('small', number), node('strong', place));
    label.append(check, description);
    row.append(
      label,
      action(
        'Удалить',
        () =>
          remove(
            `${path}/copies/${id}`,
            'Удалить коробку?',
            `«${game.title}», ${number.toLowerCase()} (${place}). Запись об игре сохранится.`,
          ),
        `Удалить: ${game.title}, ${number}`,
        'quiet',
      ),
    );
    article.append(row);
  }
  const footer = node('footer');
  footer.append(
    action(
      'Добавить коробку',
      () => change(`${path}/copies`, 'POST', undefined, 'Коробка добавлена без места.'),
      `Добавить коробку: ${game.title}`,
    ),
    action('Изменить', () => gameEditor(game), `Изменить: ${game.title}`),
    action(
      'Удалить',
      () =>
        remove(
          path,
          'Удалить игру?',
          `«${game.title}». Вместе с игрой будут удалены все её коробки (${game.copies.length}).`,
        ),
      `Удалить игру: ${game.title}`,
      'quiet',
    ),
  );
  article.append(footer);
  return article;
}

function draw(keepVisible = false) {
  const previous = keepVisible ? new Set(chosen) : new Set();
  chosen.clear();
  const filter = $('filter').value;
  const query = $('search').value.trim().toLocaleLowerCase('ru');
  const names = new Map(places.map((p) => [p.id, p.name]));
  const grid = $('games');
  grid.replaceChildren();
  let count = 0;
  for (const game of games) {
    if (!game.title.toLocaleLowerCase('ru').includes(query)) continue;
    const visible = new Set(
      game.copies.filter((id) => !filter || (boxes.get(id) ?? 'none') === filter),
    );
    if (filter && !visible.size) continue;
    for (const id of visible) if (previous.has(id)) chosen.add(id);
    count += visible.size;
    grid.append(card(game, visible, names));
  }
  selection();
  $('summary').textContent = !games.length
    ? 'Добавьте первую игру. Коробки можно указать позже.'
    : !grid.childElementCount
      ? 'Совпадений нет. Измените поиск или место.'
      : `Игр: ${grid.childElementCount} · Коробок: ${count}${count ? '. Отметьте коробки для переноса.' : ''}`;
}

async function refresh(message = '') {
  $('retry').hidden = true;
  const [items, locations, copies] = await Promise.all([
    api('collection'),
    api('locations'),
    api('copies'),
  ]);
  games = items;
  places = locations;
  boxes = new Map(copies.map((c) => [c.id, c.location_id]));
  const filter = $('filter').value;
  for (const select of [$('filter'), $('destination')]) {
    select.replaceChildren(
      new Option(select === $('filter') ? 'Все места' : 'Куда переместить?', ''),
      new Option('Без места', 'none'),
    );
    for (const place of places) select.add(new Option(place.name, place.id));
  }
  if (filter === 'none' || places.some((p) => p.id === filter)) $('filter').value = filter;
  showPlaces();
  draw();
  $('guest').hidden = true;
  $('library').hidden = $('logout').hidden = false;
  $('status').textContent = message;
}

function change(path, method, body, message) {
  return run(async () => {
    await api(path, method, body);
    dialog.close();
    if (path === 'locations') $('create-place').reset();
    if (
      path === 'collection' ||
      path.endsWith('/copies') ||
      (method === 'PUT' && path.startsWith('collection/'))
    ) {
      $('search').value = '';
      $('filter').value = '';
    }
    await refresh(message);
  });
}

function login(invitation) {
  run(async () => {
    if (invitation !== undefined && !/^[\w-]{43}$/.test(invitation)) {
      $('status').textContent = 'Проверьте код приглашения: нужно 43 символа.';
      return;
    }
    const result = await api('auth/login', 'POST', { invitation });
    $('join').reset();
    location.assign(result.authorize_url);
  });
}

$('login').onclick = () => login();
$('join').onsubmit = (e) => {
  e.preventDefault();
  login(e.target.elements.invitation.value.trim());
};
$('logout').onclick = () =>
  run(async () => {
    await api('auth/logout', 'POST');
    signedOut('Вы вышли из коллекции.');
  });
$('retry').onclick = () => location.reload();
$('manage').onclick = () => {
  $('places').hidden = !$('places').hidden;
  $('manage').setAttribute('aria-expanded', String(!$('places').hidden));
};
$('create-place').onsubmit = (e) => {
  e.preventDefault();
  change('locations', 'POST', { name: e.target.elements.place.value.trim() }, 'Место добавлено.');
};
$('search').oninput = $('filter').onchange = () => draw(true);
$('new').onclick = () => gameEditor();
$('editor').onsubmit = (e) => {
  e.preventDefault();
  save($('name').value.trim());
};
$('cancel').onclick = () => dialog.close();
$('clear').onclick = () => draw();
$('move').onsubmit = (e) => {
  e.preventDefault();
  const dest = $('destination').value;
  change(
    'copies/location',
    'PUT',
    { copy_ids: [...chosen], location_id: dest === 'none' ? null : dest },
    'Места обновлены.',
  );
};
window.addEventListener('pageshow', (event) => {
  if (event.persisted) location.reload();
});
document.addEventListener('visibilitychange', () => {
  if (!document.hidden && !$('library').hidden && !busy) {
    run(async () => {
      const profile = await api('me');
      if (profile.id !== account) location.reload();
    });
  }
});
window.addEventListener('pagehide', () => signedOut(''));
let account;
const rejected = location.hash === '#login-failed';
if (rejected) history.replaceState(null, '', location.pathname);
run(async () => {
  try {
    account = (await api('me')).id;
  } catch (error) {
    if (error.status !== 401) throw error;
    return signedOut(
      rejected
        ? 'Вход отклонён. Проверьте аккаунт и срок приглашения или запросите новый код.'
        : '',
    );
  }
  await refresh();
});
