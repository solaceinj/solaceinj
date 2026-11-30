#!/usr/bin/env node
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

const project = path.resolve(__dirname, '..');
const args = process.argv.slice(2);
const filter = args.find(arg => arg.startsWith('--match='))?.slice(8) || '';
const screenshots = args.find(arg => arg.startsWith('--screenshots='))?.slice(14) || '';
const assets = {
  ok: true,
  runtime: fs.readFileSync(path.join(project, 'lua-vm/luau-web.js'), 'utf8'),
  worker: fs.readFileSync(path.join(project, 'lua-vm/worker.js'), 'utf8'),
  bootstrap: fs.readFileSync(path.join(project, 'lua-vm/bootstrap.luau'), 'utf8'),
};

function findPlaywright() {
  const candidates = [process.env.PLAYWRIGHT_MODULE, 'playwright', 'playwright-core'];
  const nodeModules = path.resolve(path.dirname(process.execPath), '../lib/node_modules');
  for (const root of [nodeModules, '/usr/local/lib/node_modules', '/usr/lib/node_modules']) {
    candidates.push(path.join(root, 'playwright'), path.join(root, 'playwright-core'));
  }
  for (const name of candidates.filter(Boolean)) {
    try { return require(name); } catch (error) {
      if (error.code !== 'MODULE_NOT_FOUND') throw error;
    }
  }
  throw new Error('Playwright not found. Run npm ci.');
}

function findFirefox(firefox) {
  if (process.env.FIREFOX_EXECUTABLE) return process.env.FIREFOX_EXECUTABLE;
  if (fs.existsSync(firefox.executablePath())) return firefox.executablePath();
  const cache = process.env.PLAYWRIGHT_BROWSERS_PATH || path.join(os.homedir(), '.cache/ms-playwright');
  if (fs.existsSync(cache)) {
    for (const entry of fs.readdirSync(cache).filter(name => /^firefox-\d+$/.test(name)).sort().reverse()) {
      const executable = path.join(cache, entry, 'firefox/firefox');
      if (fs.existsSync(executable)) return executable;
    }
  }
  throw new Error('No existing Firefox binary found; set FIREFOX_EXECUTABLE.');
}

async function prepare(page) {
  await page.exposeFunction('packagedLuaAssets', async () => assets);
  await page.goto(pathToFileURL(path.join(project, 'ui.html')).href);
  await page.waitForFunction(() => app.ready);
  await page.evaluate(async () => {
    clearTimeout(pollTimer);
    if (app.polling) await app.polling;
    clearTimeout(pollTimer);
    clearTimeout(startupTimer);
    stopExternalView();
    app.settings.snow = false;
    window.snowfall.setEnabled(false);
    const initialState = window.pywebview.api.get_state();
    const settings = { ...app.settings, external_enabled: true };
    const external = { enabled: true, running: true, supported: true, acknowledged: true };
    const calls = { runtime: 0, rpc: [], files: [], views: [], preferences: [] };
    const rows = [{ id: 'browser-flag', name: 'DFIntBrowser', prefix: 'DFInt', suffix: 'Browser', type: 'int', value: '10', enabled: true }];
    const presets = [false, true].map(builtin => ({ id: builtin ? 'browser-builtin' : 'browser-saved', name: builtin ? 'Browser built-in' : 'Browser saved', builtin,
      flags: { DFIntBrowser: '10' }, controls: { DFIntBrowser: { type: 'integer', label: 'Browser value' } }, rows }));
    const snapshot = { state: 'waiting', message: 'Waiting for Roblox', players: [], selected: 0,
      explorer: {}, writes: false };
    const api = {
      ...window.pywebview.api,
      get_state: async () => ({ ...initialState, rows, settings: { ...settings }, external: { ...external } }),
      get_presets: async () => ({ ok: true, items: presets, revision: initialState.preset_revision, catalog_revision: initialState.catalog_revision }),
      get_global_settings: async () => ({ ok: true, exists: true, path: 'browser-settings.xml', owners: ['UserGameSettings'], types: ['int'],
        items: [{ owner: 'UserGameSettings', name: 'QualityLevel', type: 'int', value: '10' }], error: '' }),
      get_lua_runtime: async () => { calls.runtime++; return window.packagedLuaAssets(); },
      lua_external_call: async call => {
        calls.rpc.push(call);
        if (call.op === 'root') return { ok: true, value: { kind: 'instance', ref: 1, name: 'Game', class: 'DataModel' } };
        if (call.op === 'get' && call.key === 'Name') return { ok: true, value: 'Fixture Game' };
        return { ok: true, value: null };
      },
      load_lua_script: async () => {
        calls.files.push({ action: 'open' });
        return { ok: true, source: 'print("opened")', name: 'opened.luau' };
      },
      save_lua_script: async (source, name) => {
        calls.files.push({ action: 'save', source, name });
        return { ok: true, name: 'saved.luau' };
      },
      get_external_view: async (revision, active) => {
        calls.views.push({ revision, active });
        return { ok: true, revision: 'browser-fixture', data: { snapshot } };
      },
      save_preferences: async (...values) => {
        calls.preferences.push(values);
        if (values.length !== 13) throw new Error('Removed preferences must not be sent to the bridge');
        const [rpc, motion, snow, theme, tray, startup, LockF, auto_update, external_enabled, stream_proof, , custom_color, menu_opacity] = values;
        Object.assign(settings, { rpc, motion, snow, theme, tray, startup, LockF, auto_update, external_enabled, stream_proof, custom_color, menu_opacity });
        external.enabled = external.running = settings.external_enabled;
        return { ok: true, preferences: { ...settings } };
      },
    };
    window.pywebview = { api };
    window.uiTest = { calls, settings, external, snapshot, rows, presets };
    app.rows = rows;
    app.settings = { ...settings };
    app.external = { ...external };
    Object.assign(externalModel, { tab: 'visuals', loaded: true, snapshot, schema: [
      { tab: 'visuals', title: 'Visuals', controls: [] },
    ] });
    switchPage('lua');
  });
}

async function writeSource(page, source) {
  await page.evaluate(source => {
    const editor = document.getElementById('lua-source');
    editor.value = source;
    editor.dispatchEvent(new Event('input', { bubbles: true }));
  }, source);
}

async function click(page, selector) {
  await page.evaluate(selector => {
    const button = document.querySelector(selector);
    if (!button) throw new Error('Missing DOM button: ' + selector);
    button.click();
  }, selector);
}

async function terminal(page) {
  await page.waitForFunction(() => !luaModel.busy && !['queued', 'running'].includes(luaModel.current.state), null, { timeout: 16000 });
}

async function state(page) {
  return page.evaluate(() => ({
    state: luaModel.current.state, error: luaModel.error, currentError: luaModel.current.error || '',
    output: luaModel.current.output, source: luaModel.source, name: luaModel.name, busy: luaModel.busy,
    worker: !!luaModel.worker, workerUrl: luaModel.workerUrl, timer: luaModel.timer,
    requests: luaModel.requests.size,
    status: document.getElementById('lua-status')?.textContent,
    visibleSource: document.getElementById('lua-source')?.value,
    visibleName: document.getElementById('lua-name')?.textContent,
    executeDisabled: document.querySelector('[data-lua-action="execute"]')?.disabled,
    stopDisabled: document.querySelector('[data-lua-action="stop"]')?.disabled,
    calls: uiTest.calls,
    external: app.external,
  }));
}

function cleaned(result) {
  assert.equal(result.worker, false, JSON.stringify(result));
  assert.equal(result.workerUrl, '', JSON.stringify(result));
  assert.equal(result.timer, null, JSON.stringify(result));
  assert.equal(result.requests, 0, JSON.stringify(result));
}

const tests = [];
const test = (name, body) => tests.push({ name, body });

test('plain HTML exposes every External control and keeps browser switches editable', async page => {
  const network = [];
  page.on('request', request => {
    if (/^https?:/.test(request.url())) network.push(request.url());
  });
  await page.reload();
  await page.waitForFunction(() => app.ready);
  assert.equal(await page.evaluate(() => window.__solaceBrowserMode), true);
  assert.equal(await page.evaluate(() => app.page), 'external');
  assert.equal(await page.locator('.navbtn[aria-current="page"]').getAttribute('data-page'), 'external');
  await page.click('.navbtn[data-page="external"]');
  await page.waitForFunction(() => app.external.enabled && externalModel.loaded);
  assert.equal(await page.locator('.external-tabs [data-external-tab]').count(), 5);
  assert.equal(await page.locator('#external-idle').count(), 0);
  assert.equal(await page.evaluate(() => app.modal), null);
  const panels = [
    ['visuals', null], ['combat', 'aim'], ['combat', 'trigger'], ['world', null],
  ];
  for (const [tab, pane] of panels) {
    await page.click(`[data-external-tab="${tab}"]`);
    if (pane) await page.click(`[data-external-pane="${pane}"]`);
    const fields = await page.evaluate(() => externalModel.schema
      .filter(group => group.tab === externalModel.tab && (!group.pane || group.pane === externalModel.pane))
      .flatMap(group => group.controls).map(control => ({ field: control.field, kind: control.kind })));
    assert(fields.length > 0);
    for (const { field, kind } of fields) {
      const control = page.locator(kind === 'key' ? `[data-external-key="${field}"]` : `[data-external-field="${field}"]`).first();
      assert.equal(await control.count(), 1, field);
      assert.equal(await control.isEnabled(), true, field);
      if (kind !== 'bool') continue;
      const before = await control.getAttribute('aria-checked');
      await control.click();
      assert.equal(await control.getAttribute('aria-checked'), String(before !== 'true'), field);
      await page.evaluate(() => flushExternalSettings());
      await page.evaluate(() => updateExternalControls());
      assert.equal(await control.getAttribute('aria-checked'), String(before !== 'true'), field);
      await control.click();
      await page.evaluate(() => flushExternalSettings());
      assert.equal(await control.getAttribute('aria-checked'), before, field);
    }
  }
  await page.click('[data-external-tab="combat"]');
  await page.click('[data-external-pane="aim"]');
  await page.selectOption('#external-aim-mode', 'camera');
  await page.fill('input[type="number"][data-external-field="aim.fov"]', '240');
  await page.locator('[data-external-key="aim.key"]').click();
  await page.keyboard.press('F6');
  await page.evaluate(() => flushExternalSettings());
  await page.evaluate(async () => {
    const result = await api('get_external_view', '', true);
    Object.assign(externalModel, result.data);
    renderExternalBody();
  });
  assert.equal(await page.locator('#external-aim-mode').inputValue(), 'camera');
  assert.equal(await page.locator('#external-aim-fov').inputValue(), '240');
  assert.equal(await page.locator('[data-external-key="aim.key"]').textContent(), 'F6');
  for (const [tab, selector] of [['players', '#external-players'], ['explorer', '#external-properties']]) {
    await page.click(`[data-external-tab="${tab}"]`);
    assert.equal(await page.locator(selector).isVisible(), true);
  }
  assert.equal(await page.locator('[data-action="external-disable"]').count(), 0);
  await page.evaluate(() => savePreferences({ external_enabled: false }));
  await page.waitForFunction(() => !app.external.enabled);
  await page.click('.navbtn[data-page="external"]');
  await page.waitForFunction(() => app.external.enabled && !!document.querySelector('.external-tabs'));
  await page.click('.navbtn[data-page="settings"]');
  const preferences = await page.locator('[data-preference]').evaluateAll(elements => elements.map(element => element.dataset.preference));
  assert(preferences.includes('stream_proof'));
  for (const key of preferences) {
    const control = page.locator(`[data-preference="${key}"]`);
    const before = await control.getAttribute('aria-checked');
    await control.click();
    await page.evaluate(() => preferenceQueue);
    assert.equal(await control.getAttribute('aria-checked'), String(before !== 'true'), key);
    await control.click();
    await page.evaluate(() => preferenceQueue);
    assert.equal(await control.getAttribute('aria-checked'), before, key);
  }
  for (const name of ['external', 'flags', 'browse', 'lua', 'presets', 'scc', 'community', 'global-settings', 'logs', 'settings']) {
    await page.click(`.navbtn[data-page="${name}"]`);
    assert.equal(await page.evaluate(() => app.page), name);
    assert.equal(await page.locator('#content').getByText(/available on Windows|Open Solace to use this feature/i).count(), 0);
  }
  assert.deepEqual(network, []);
});

test('External keeps compact theme-aware tabs and independent scrolling columns on mobile', async page => {
  await page.setViewportSize({ width: 395, height: 539 });
  const originalTheme = await page.evaluate(() => Object.fromEntries(
    ['--bg', '--panel', '--raised', '--accent'].map(name => [name,
      getComputedStyle(document.body).getPropertyValue(name).trim()])));
  await page.evaluate(() => {
    externalModel.schema = ['Aim', 'Visuals'].map((title, column) => {
      const controls = column === 0 ? [
        { field: 'aim.enabled', label: 'Enabled', kind: 'bool' },
        { field: 'aim.key', label: 'Activation', kind: 'key' },
        { field: 'aim.part', label: 'Hit Part', kind: 'choice', choices: [
          { label: 'Head', value: 'Head' },
          { label: 'Body', value: 'Body' },
        ] },
        { field: 'aim.fov', label: 'Distance', kind: 'number', minimum: 1, maximum: 200, step: 1 },
      ] : [];
      controls.push(...Array.from({ length: column === 0 ? 16 : 20 }, (_, index) => ({
        field: `ui${column}.option${index}`,
        label: `Option ${index + 1}`,
        kind: 'bool',
      })));
      return { tab: 'visuals', title, controls };
    });
    externalModel.tab = 'visuals';
    switchPage('external');
  });
  const result = await page.evaluate(() => {
    const tabs = document.querySelector('.external-tabs');
    const controls = document.getElementById('external-body');
    const grid = controls.querySelector('.external-controls');
    const columns = [...controls.querySelectorAll('.external-column')];
    const content = document.getElementById('content');
    return {
      tabLabels: [...tabs.querySelectorAll('[role="tab"]')].map(tab => tab.textContent.trim()),
      tabOverflow: tabs.scrollWidth > tabs.clientWidth,
      theme: Object.fromEntries(['--bg', '--panel', '--raised', '--accent'].map(name => [name,
        getComputedStyle(document.body).getPropertyValue(name).trim()])),
      rows: columns.map(column => ({
        name: column.getAttribute('aria-label'),
        focusable: column.tabIndex === 0,
        overflows: column.scrollHeight > column.clientHeight,
        dimensions: [column.scrollHeight, column.clientHeight, column.getBoundingClientRect().height],
        controls: column.querySelectorAll('[data-external-field]').length,
        heading: column.querySelector('.external-card h2')?.textContent.trim(),
      })),
      externalSize: [controls.scrollHeight, controls.clientHeight, controls.getBoundingClientRect().height],
      contentSize: [content.scrollWidth, content.clientWidth, content.scrollHeight, content.clientHeight],
      bodyOverflow: controls.scrollHeight > controls.clientHeight,
      pageOverflow: content.scrollWidth > content.clientWidth,
      layout: {
        body: [controls.clientHeight, getComputedStyle(controls).display, getComputedStyle(controls).flex],
        grid: [grid.clientHeight, getComputedStyle(grid).display],
      },
    };
  });
  assert.deepEqual(result.tabLabels, ['Visuals', 'Combat', 'World', 'Players', 'Explorer']);
  assert.equal(result.tabOverflow, true, JSON.stringify(result));
  assert.deepEqual(result.theme, originalTheme);
  assert.deepEqual(result.rows.map(column => column.heading), ['Aim', 'Visuals']);
  assert.ok(result.rows.every(column => column.focusable && column.overflows && column.controls === 20
    && column.dimensions[1] > 0 && column.dimensions[2] > 0), JSON.stringify(result));
  assert.equal(result.layout.body[1], 'flex');
  assert.equal(result.layout.grid[0], result.externalSize[1]);
  assert.equal(result.bodyOverflow, false);
  assert.equal(result.pageOverflow, false);
  await page.evaluate(() => {
    const tabs = document.querySelector('.external-tabs');
    tabs.scrollLeft = tabs.scrollWidth;
  });
  const scroll = await page.locator('.external-tabs').evaluate(element => ({
    left: element.scrollLeft,
    max: element.scrollWidth - element.clientWidth,
  }));
  assert.equal(scroll.left, scroll.max, JSON.stringify(scroll));
  assert.ok(scroll.max > 0, JSON.stringify(scroll));
  await page.locator('.external-tabs').evaluate(element => { element.scrollLeft = 0; });
  await page.waitForTimeout(200);
});

test('FFlags browse shows offsets and source defaults with bounded searchable rows', async page => {
  await page.evaluate(() => {
    const entries = Array.from({ length: 1000 }, (_, index) => ({
      name: `Example${index}`, full_name: `DFIntExample${index}`, clean: `Example${index}`,
      type: 'int', value: String(index), rva: `0x${(4096 + index * 4).toString(16)}`,
      default_value: index === 0 ? null : index === 1 ? 'false' : index === 2 ? '0' : index === 3 ? '' : String(index),
    }));
    entries[4].default_value = '<img src=x onerror="window.catalogInjected=true">';
    uiTest.calls.catalog = [];
    window.pywebview.api.get_catalog = async (query = '', page = 0, limit = 60, force = false) => {
      uiTest.calls.catalog.push({ query, page, force });
      const matched = entries.filter(entry => entry.full_name.includes(query));
      return { ok: true, items: matched.slice(page * limit, (page + 1) * limit),
        count: entries.length, total: matched.length, page, more: (page + 1) * limit < matched.length,
        revision: app.catalogRevision };
    };
    Object.assign(app.catalog, { loaded: false, loading: false, error: '', items: [], query: '' });
    switchPage('flags');
    uiTest.flagsHadCatalog = !!document.getElementById('catalog-rows');
    document.querySelector('[data-page="browse"]').click();
  });
  await page.waitForFunction(() => app.catalog.loaded && !app.catalog.loading);
  let result = await page.evaluate(() => ({
    page: app.page, flagsHadCatalog: uiTest.flagsHadCatalog,
    headers: [...document.querySelectorAll('.catalog-table th')].map(node => node.textContent),
    values: [...document.querySelectorAll('.catalog-value')].slice(0, 5).map(node => node.textContent),
    offset: document.querySelector('.catalog-offset')?.textContent,
    injected: !!window.catalogInjected || !!document.querySelector('#catalog-rows img'),
    rendered: document.querySelectorAll('.catalog-row').length,
    heights: [...document.querySelectorAll('.catalog-row')].map(node => node.getBoundingClientRect().height),
  }));
  assert.equal(result.page, 'browse');
  assert.equal(result.flagsHadCatalog, false);
  assert.deepEqual(result.headers, ['Add', 'FFlag', 'Offset', 'Default value']);
  assert.deepEqual(result.values, ['***', 'false', '0', '', '<img src=x onerror="window.catalogInjected=true">']);
  assert.equal(result.offset, '0x1000');
  assert.equal(result.injected, false);
  assert.ok(result.rendered > 5 && result.rendered < 45);
  assert.ok(result.heights.every(height => Math.abs(height - 48) < 1));
  await page.evaluate(async () => {
    document.getElementById('catalog-scroll').scrollTop = 1800;
    await fetchCatalog(false, true);
    renderCatalog();
  });
  assert.ok(await page.evaluate(() => app.catalog.page === 1 && app.catalog.items.length === 120));
  await page.fill('#catalog-search', 'Example999');
  await page.waitForFunction(() => !app.catalog.loading && app.catalog.items.length === 1 && app.catalog.items[0].name === 'Example999');
  result = await page.evaluate(() => ({
    scroll: document.getElementById('catalog-scroll').scrollTop,
    name: document.querySelector('.catalog-name strong')?.textContent,
    calls: uiTest.calls.catalog,
  }));
  assert.equal(result.scroll, 0);
  assert.equal(result.name, 'DFIntExample999');
  assert.equal(result.calls.at(-1).query, 'Example999');
  await page.click('[data-action="catalog-refresh"]');
  await page.waitForFunction(() => !app.catalog.loading && uiTest.calls.catalog.at(-1).force);
  await page.setViewportSize({ width: 600, height: 780 });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.fill('#catalog-search', '');
  await page.waitForFunction(() => !app.catalog.loading && app.catalog.items.length === 60);
  await page.setViewportSize({ width: 1240, height: 800 });
});

test('FFlags Un-Inject restores through the bridge and exposes retry states', async page => {
  await page.evaluate(() => {
    uiTest.flagStatus = { state: 'active', flags: {}, revision: 20 };
    const getState = window.pywebview.api.get_state;
    window.pywebview.api.get_state = async (...args) => ({ ...await getState(...args), status: { ...uiTest.flagStatus } });
    window.pywebview.api.uninject_flags = async () => {
      uiTest.calls.uninject = (uiTest.calls.uninject || 0) + 1;
      uiTest.flagStatus = { state: 'restoring', flags: {}, revision: 21 };
      return { ok: true, queued: true };
    };
    switchPage('flags');
  });
  assert.equal(await page.evaluate(() => document.querySelector('[data-action="apply"]').previousElementSibling.dataset.action), 'uninject');
  await page.click('[data-action="uninject"]');
  await page.waitForFunction(() => app.status.state === 'restoring');
  assert.equal(await page.isDisabled('[data-action="apply"]'), true, 'Apply disabled during restore');
  assert.equal(await page.isDisabled('[data-action="uninject"]'), true, 'Un-Inject disabled during restore');
  await page.evaluate(async () => {
    uiTest.flagStatus = { state: 'restore_failed', flags: { DFIntBrowser: 'restore_failed' }, revision: 22 };
    await poll(true);
  });
  assert.equal(await page.isDisabled('[data-action="uninject"]'), false, 'Un-Inject retries failed restores');
  assert.equal(await page.isDisabled('[data-action="apply"]'), true, 'Apply waits for failed restores');
  await page.click('[data-action="uninject"]');
  await page.waitForFunction(() => uiTest.calls.uninject === 2);
  await page.evaluate(async () => {
    uiTest.flagStatus = { state: 'uninjected', flags: {}, revision: 23 };
    await poll(true);
  });
  assert.equal(await page.isDisabled('[data-action="apply"]'), false);
  assert.equal(await page.locator('#flag-rows tr').count(), 1);
  assert.equal(await page.locator('#side-status').textContent(), 'FFlags removed from memory');
});

test('Solace branding, standalone Lua VM placement and shared main navigation', async page => {
  const result = await page.evaluate(() => {
    const nav = [...document.querySelectorAll('.navbtn[data-page]')].map(node => node.dataset.page);
    const luaHeading = content.querySelector('h1')?.textContent.trim();
    const luaEditor = !!document.getElementById('lua-source');
    switchPage('external');
    const tabs = [...document.querySelectorAll('[data-external-tab]')].map(node => node.textContent.trim());
    const canvas = !!document.querySelector('#external-body canvas, #external-body img');
    switchPage('settings');
    return { title: document.title, tabs, nav, canvas, luaHeading, luaEditor,
      removedControl: !!document.querySelector('[data-preference="in_game_ui"]'),
      removedDefault: Object.hasOwn(browserDefaults, 'in_game_ui'),
      unlockDefault: Object.hasOwn(browserDefaults, 'synenter'),
      unlockApi: typeof browserApi().unlock_external,
      discordAction: !!document.querySelector('.window-actions [data-action="discord"]'),
    };
  });
  assert.equal(result.title, 'Solace v1.0');
  assert.deepEqual(result.tabs, ['Visuals', 'Combat', 'World', 'Players', 'Explorer']);
  assert.deepEqual(result.nav, ['external', 'flags', 'browse', 'lua', 'presets', 'scc', 'community', 'global-settings', 'logs', 'settings']);
  assert.equal(result.luaHeading, 'Lua VM');
  assert.equal(result.luaEditor, true);
  assert.equal(result.canvas, false);
  assert.equal(result.removedControl, false);
  assert.equal(result.removedDefault, false);
  assert.equal(result.unlockDefault, false);
  assert.equal(result.unlockApi, 'undefined');
  assert.equal(result.discordAction, true);
});

test('compact navigation centers labels, keeps the brand left and scrolls below the title actions', async page => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const alignment = await page.evaluate(() => {
    const nav = document.querySelector('.nav').getBoundingClientRect();
    const actions = document.querySelector('.window-actions').getBoundingClientRect();
    const brand = document.querySelector('.titlebrand').getBoundingClientRect();
    const buttons = [...document.querySelectorAll('.navbtn')].map(button => button.getBoundingClientRect());
    return { navCenter: (nav.left + nav.right) / 2, buttonsCenter: (buttons[0].left + buttons.at(-1).right) / 2,
      navLeft: nav.left, brandLeft: brand.left, navTop: nav.top, actionsBottom: actions.bottom,
      titleHeight: document.querySelector('.titlebar').getBoundingClientRect().height };
  });
  assert(Math.abs(alignment.navCenter - alignment.buttonsCenter) <= 1, JSON.stringify(alignment));
  assert(Math.abs(alignment.navLeft - alignment.brandLeft) <= 1, JSON.stringify(alignment));
  assert(alignment.navTop >= alignment.actionsBottom, JSON.stringify(alignment));
  assert(alignment.titleHeight <= 64, JSON.stringify(alignment));
  const navigation = await page.evaluate(() => [...document.querySelectorAll('.navbtn')].map(button => {
    const rect = button.getBoundingClientRect();
    const label = button.querySelector('.nav-label');
    return { page: button.dataset.page || button.dataset.action, name: button.getAttribute('aria-label'),
      label: label?.textContent.trim(), labels: button.querySelectorAll('.nav-label').length,
      icon: !!button.querySelector('svg'), left: rect.left, top: rect.top, width: rect.width, height: rect.height };
  }));
  assert.equal(navigation.length, 10, JSON.stringify(navigation));
  for (const [index, button] of navigation.entries()) {
    assert(button.name && button.label && button.name === button.label, JSON.stringify(button));
    assert.equal(button.labels, 1, button.page);
    assert.equal(button.icon, true, button.page);
    assert(button.width > 0 && button.height > 0, button.page);
    assert(Math.abs(button.top - navigation[0].top) < 1, JSON.stringify(navigation));
    if (index) assert(button.left > navigation[index - 1].left, JSON.stringify(navigation));
  }
  const labelState = () => page.evaluate(() => {
    const button = document.querySelector('.navbtn[data-page="flags"]');
    const label = button.querySelector('.nav-label');
    const rect = label.getBoundingClientRect();
    const text = document.createRange();
    text.selectNodeContents(label);
    const styles = [getComputedStyle(button), getComputedStyle(label)];
    const next = button.nextElementSibling.getBoundingClientRect();
    const seconds = value => value.split(',').map(item => parseFloat(item) * (item.trim().endsWith('ms') ? .001 : 1));
    return { width: rect.width, textLeft: text.getBoundingClientRect().left, right: rect.right,
      buttonRight: button.getBoundingClientRect().right, nextLeft: next.left,
      iconRight: button.querySelector('svg').getBoundingClientRect().right,
      opacity: Number(getComputedStyle(label).opacity),
      duration: Math.max(...styles.flatMap(style => [...seconds(style.transitionDuration), ...seconds(style.animationDuration)])) };
  });
  const resting = await labelState();
  assert(resting.width > 4 && resting.opacity === 1, JSON.stringify(resting));
  await page.locator('.navbtn[data-page="flags"]').hover();
  await page.waitForFunction(() => {
    const label = document.querySelector('.navbtn[data-page="flags"] .nav-label');
    return label.getBoundingClientRect().width > 4 && Number(getComputedStyle(label).opacity) === 1;
  }, null, { timeout: 3000 });
  const hovered = await labelState();
  assert(hovered.width > 4 && hovered.opacity === 1, JSON.stringify(hovered));
  assert(Math.abs(hovered.nextLeft - resting.nextLeft) < 1, JSON.stringify({ resting, hovered }));
  assert(hovered.nextLeft >= hovered.buttonRight, JSON.stringify(hovered));
  assert(hovered.textLeft >= hovered.iconRight - 1 && hovered.right > hovered.iconRight, JSON.stringify(hovered));
  assert(hovered.duration <= .01, JSON.stringify(hovered));
  await page.mouse.move(0, 0);
  await page.keyboard.press('Tab');
  await page.locator('.navbtn[data-page="flags"]').focus();
  await page.waitForFunction(() => {
    const label = document.querySelector('.navbtn[data-page="flags"] .nav-label');
    return label.getBoundingClientRect().width > 4 && Number(getComputedStyle(label).opacity) === 1;
  }, null, { timeout: 3000 });
  const focused = await labelState();
  assert(focused.width > 4 && focused.opacity === 1, JSON.stringify(focused));
  assert(focused.textLeft >= focused.iconRight - 1, JSON.stringify(focused));
  assert.equal(await page.evaluate(() => app.page), 'lua', 'focusing a navigation icon must not activate its page');
  await page.setViewportSize({ width: 395, height: 539 });
  assert(await page.evaluate(() => {
    const nav = document.querySelector('.nav');
    const first = nav.firstElementChild.getBoundingClientRect();
    return nav.scrollWidth > nav.clientWidth && document.documentElement.scrollWidth <= innerWidth
      && Math.abs(first.left - nav.getBoundingClientRect().left) <= 1;
  }));
  await page.locator('.navbtn[data-page="settings"]').focus();
  assert(await page.evaluate(() => {
    const nav = document.querySelector('.nav').getBoundingClientRect();
    const button = document.activeElement.getBoundingClientRect();
    return button.left >= nav.left - 1 && button.right <= nav.right + 1;
  }));
});

test('compact External panels retain working sliders, switches, bindings and keyboard tabs', async page => {
  await page.evaluate(() => {
    externalModel.settings = { aim: { enabled: false, key: 2, mode: 'mouse', fov: 90 }, checks: { team: true }, prediction: { enabled: false, lead: 0.12 } };
    externalModel.schema = [
      { tab: 'visuals', title: 'Visuals', controls: [] },
      { tab: 'combat', pane: 'aim', title: 'Aim', controls: [
        { field: 'aim.enabled', label: 'Enabled', kind: 'bool' },
        { field: 'aim.key', label: 'Key', kind: 'key' },
        { field: 'aim.mode', label: 'Method', kind: 'choice', choices: [{ value: 'mouse', label: 'Mouse' }, { value: 'camera', label: 'Camera' }] },
        { field: 'aim.fov', label: 'FOV radius', kind: 'number', minimum: 0, maximum: 360, step: 1 },
      ] },
      { tab: 'combat', pane: 'aim', title: 'Target checks', controls: [{ field: 'checks.team', label: 'Skip teammates', kind: 'bool' }] },
      { tab: 'combat', pane: 'aim', title: 'Prediction', controls: [
        { field: 'prediction.enabled', label: 'Velocity prediction', kind: 'bool' },
        { field: 'prediction.lead', label: 'Horizontal lead', kind: 'number', minimum: 0, maximum: 2, step: 0.01 },
      ] },
      { tab: 'combat', pane: 'trigger', title: 'Trigger', controls: [] },
    ];
    uiTest.calls.externalSettings = [];
    window.pywebview.api.set_external_setting = async (field, value) => {
      uiTest.calls.externalSettings.push({ field, value });
      return { ok: true, settings: structuredClone(externalModel.settings) };
    };
    switchPage('external');
  });
  await page.setViewportSize({ width: 395, height: 420 });
  await page.locator('#external-tab-visuals').focus();
  await page.keyboard.press('ArrowRight');
  assert.equal(await page.locator('#external-tab-combat').getAttribute('aria-selected'), 'true');
  assert.equal(await page.locator('#external-tab-combat').getAttribute('tabindex'), '0');
  assert.equal(await page.locator('#external-tab-visuals').getAttribute('tabindex'), '-1');
  await page.keyboard.press('End');
  assert.equal(await page.evaluate(() => document.activeElement.id), 'external-tab-explorer');
  await page.keyboard.press('Home');
  await page.keyboard.press('ArrowLeft');
  assert.equal(await page.evaluate(() => document.activeElement.id), 'external-tab-explorer');
  await page.keyboard.press('Home');
  await page.keyboard.press('ArrowRight');
  await page.locator('#external-pane-aim').focus();
  await page.keyboard.press('ArrowRight');
  assert.equal(await page.evaluate(() => document.activeElement.id), 'external-pane-trigger');
  assert.equal(await page.locator('#external-controls').getAttribute('aria-labelledby'), 'external-pane-trigger');
  await page.keyboard.press('Home');
  assert.equal(await page.evaluate(() => document.activeElement.id), 'external-pane-aim');
  assert(await page.evaluate(() => {
    const columns = [...document.querySelectorAll('.external-column')].map(node => node.getBoundingClientRect());
    const enabled = document.querySelector('[data-external-field="aim.enabled"]');
    const key = document.querySelector('[data-external-key="aim.key"]');
    const dot = getComputedStyle(enabled.querySelector('.check-dot'));
    return columns.length === 2 && columns[1].left > columns[0].right && Math.abs(columns[0].top - columns[1].top) < 1
      && enabled.parentElement === key.closest('.external-activation') && dot.borderRadius === '50%'
      && document.documentElement.scrollWidth <= innerWidth;
  }));
  await page.click('[data-external-field="aim.enabled"]');
  assert.equal(await page.locator('[data-external-field="aim.enabled"]').getAttribute('aria-checked'), 'true');
  await page.click('[data-external-key="aim.key"]');
  await page.keyboard.press('F6');
  assert.equal(await page.locator('[data-external-key="aim.key"]').textContent(), 'F6');
  await page.selectOption('#external-aim-mode', 'camera');
  const slider = page.locator('#external-aim-fov');
  await slider.focus();
  await page.keyboard.press('ArrowRight');
  assert.equal(await slider.inputValue(), '91');
  assert.equal(await page.locator('input[type="number"][data-external-field="aim.fov"]').inputValue(), '91');
  assert(Math.abs(parseFloat(await slider.evaluate(node => node.style.getPropertyValue('--range-fill'))) - 91 / 360 * 100) < 0.01);
  await page.fill('input[type="number"][data-external-field="aim.fov"]', '180');
  assert.equal(await slider.inputValue(), '180');
  assert.equal(await slider.evaluate(node => node.style.getPropertyValue('--range-fill')), '50%');
  await slider.scrollIntoViewIfNeeded();
  const rect = await slider.boundingBox();
  await page.mouse.move(rect.x + 7, rect.y + rect.height / 2);
  await page.mouse.down();
  await page.mouse.move(rect.x + rect.width - 8, rect.y + rect.height / 2, { steps: 8 });
  await page.mouse.up();
  assert(Number(await slider.inputValue()) > 330);
  await page.waitForFunction(() => uiTest.calls.externalSettings.some(call => call.field === 'aim.fov' && call.value > 330));
  await page.setViewportSize({ width: 395, height: 300 });
  await page.locator('.external-column').evaluateAll(columns => {
    columns.forEach(column => { column.scrollTop = 0; });
  });
  const before = await page.locator('.page-external > .external-tabs').boundingBox();
  await page.locator('.external-column').first().focus();
  await page.keyboard.press('End');
  await page.waitForFunction(() => document.querySelector('.external-column').scrollTop > 0);
  const after = await page.locator('.page-external > .external-tabs').boundingBox();
  assert.equal(before.y, after.y);
  const scroll = await page.evaluate(() => ({
    columns: [...document.querySelectorAll('.external-column')].map(column => column.scrollTop),
    body: document.getElementById('external-body').scrollTop,
  }));
  assert(scroll.columns[0] > 0, JSON.stringify(scroll));
  assert.equal(scroll.columns[1], 0, JSON.stringify(scroll));
  assert.equal(scroll.body, 0, JSON.stringify(scroll));
});

test('Solace appearance defaults, title actions and theme logos follow the selected palette', async page => {
  const result = await page.evaluate(async () => {
    switchPage('settings');
    const defaults = { ...browserDefaults };
    const actions = [...document.querySelectorAll('.window-actions button')]
      .filter(button => button.id !== 'update-chip')
      .map(button => button.dataset.page || button.dataset.action);
    const sections = [...document.querySelectorAll('.settingsgrid > section, .settingsgrid > details')]
      .map(node => node.querySelector('h2')?.textContent);
    const expanded = document.querySelector('.customize-card').open;
    const themes = [...document.querySelectorAll('#theme-select option')].map(option => option.value);
    const colors = BUILTIN_WALLPAPERS.flatMap(item => item.svg.match(/#[a-f0-9]{6}/gi) || []);
    const monochrome = colors.every(color => color.slice(1, 3) === color.slice(3, 5) && color.slice(3, 5) === color.slice(5, 7));
    app.settings.theme = 'solace';
    updateEffects();
    const blue = getComputedStyle(document.body).getPropertyValue('--accent').trim();
    const firstLogo = document.querySelector('.titlelogo').src;
    app.settings.theme = 'forest';
    updateEffects();
    const forest = getComputedStyle(document.body).getPropertyValue('--accent').trim();
    const secondLogo = document.querySelector('.titlelogo').src;
    switchPage('credits');
    const credits = [...document.querySelectorAll('.credit')].map(node => node.textContent.trim());
    return { defaults, actions, sections, expanded, themes, monochrome, blue, forest, changedLogo: firstLogo !== secondLogo, credits };
  });
  assert.equal(result.defaults.theme, 'dark');
  assert.equal(result.defaults.snow, true);
  assert.equal(result.defaults.wallpaper, 'builtin-grid');
  assert.equal(result.defaults.wallpaper_name, 'Light Grid');
  assert.deepEqual(result.actions, ['credits', 'discord', 'minimize', 'close']);
  assert.equal(result.expanded, true);
  assert.deepEqual(result.sections, ['Appearance', 'Updates', 'Offsets', 'Windows', 'Customize']);
  assert(result.themes.includes('solace'));
  assert.equal(result.themes.includes('pur' + 'ple'), false);
  assert.equal(result.monochrome, true);
  assert.equal(result.blue, '#99c1f1');
  assert.equal(result.forest, '#a0bea6');
  assert.equal(result.changedLogo, true);
  assert.deepEqual(result.credits, ['offp001Main App']);
});

test('legacy shortcut sequences never call an unlock API or change External availability', async page => {
  const result = await page.evaluate(async () => {
    app.external.enabled = app.external.running = uiTest.external.enabled = uiTest.external.running = false;
    app.settings.external_enabled = uiTest.settings.external_enabled = false;
    switchPage('settings');
    const attempts = [];
    window.pywebview.api.unlock_external = async sequence => {
      attempts.push(sequence);
      return { ok: false, error: 'Unlock API has been removed' };
    };
    const sequences = [
      { keys: ['Control', '1', '2', '3', '4', '5', '6', '7', '8', '9', 'Enter'],
        codes: ['ControlLeft', 'Digit1', 'Digit2', 'Digit3', 'Digit4', 'Digit5', 'Digit6', 'Digit7', 'Digit8', 'Digit9', 'Enter'] },
      { keys: ['Control', 's', 'y', 'n', 't', 'a', 'x', 'h', 'a', 'x', 'Enter'],
        codes: ['ControlLeft', 'KeyS', 'KeyY', 'KeyN', 'KeyT', 'KeyA', 'KeyX', 'KeyH', 'KeyA', 'KeyX', 'Enter'] },
      { keys: ['Control', 'ы', 'н', 'т', 'е', 'ф', 'ч', 'р', 'ф', 'ч', 'Enter'],
        codes: ['ControlRight', 'KeyS', 'KeyY', 'KeyN', 'KeyT', 'KeyA', 'KeyX', 'KeyH', 'KeyA', 'KeyX', 'Enter'] },
    ];
    for (const { keys, codes } of sequences) {
      for (let index = 0; index < keys.length; index++) {
        const event = { key: keys[index], code: codes[index], bubbles: true, cancelable: true };
        document.body.dispatchEvent(new KeyboardEvent('keydown', event));
        document.body.dispatchEvent(new KeyboardEvent('keyup', event));
      }
    }
    await preferenceQueue;
    return { attempts, page: app.page, enabled: app.external.enabled, modal: !!app.modal,
      writes: uiTest.calls.preferences.length, unlockPreference: Object.hasOwn(app.settings, 'synenter'),
      notification: typeof window.solaceExternalUnlocked };
  });
  assert.deepEqual(result, { attempts: [], page: 'settings', enabled: false, modal: false, writes: 0,
    unlockPreference: false, notification: 'undefined' });
  assert.equal(await page.locator('[data-page="external"]').isVisible(), true);
});

test('fresh launch and restart expose External and standalone Lua without unlock preferences', async page => {
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await page.waitForFunction(() => app.ready);
  assert.equal(await page.locator('[data-page="external"]').isVisible(), true);
  assert.equal(await page.locator('[data-page="lua"]').isVisible(), true);
  assert.equal(await page.evaluate(() => Object.hasOwn(browserPrefs(), 'synenter') || Object.hasOwn(app.settings, 'synenter')), false);
  const result = await page.evaluate(async () => {
    await savePreferences({ motion: false, external_enabled: false });
    switchPage('external');
    if (app.page !== 'external') throw new Error('Fresh External navigation was blocked');
    render();
    const idle = document.getElementById('external-idle')?.textContent;
    switchPage('lua');
    return { page: app.page, idle, editor: !!document.getElementById('lua-source'), enabled: app.external.enabled, supported: app.external.supported,
      saved: JSON.parse(localStorage.getItem(BROWSER_PREFS_KEY) || '{}') };
  });
  assert.equal(result.idle, result.supported === false ? 'External is available on Windows' : 'External is off');
  assert.equal(result.page, 'lua');
  assert.equal(result.editor, true);
  assert.equal(result.enabled, false);
  assert.equal(result.saved.motion, false);
  assert.equal(result.saved.external_enabled, false);
  assert.equal(Object.hasOwn(result.saved, 'synenter'), false);
  assert.equal(Object.hasOwn(result.saved, 'in_game_ui'), false);
  await page.addInitScript(() => Object.defineProperty(window, 'solaceInitialPage', { configurable: true, get: () => 'external', set: () => {} }));
  await page.reload();
  await page.waitForFunction(() => app.ready);
  assert.equal(await page.evaluate(() => app.page), 'external');
  assert.equal(await page.evaluate(() => app.settings.motion), false);
  assert.equal(await page.evaluate(() => app.external.enabled), false);
  assert.equal(await page.locator('[data-page="external"]').isVisible(), true);
  assert.equal(await page.locator('[data-action="external-toggle"],[data-action="external-enable"]').count(), 0);
  await click(page, '[data-page="lua"]');
  assert.equal(await page.locator('#lua-source').isVisible(), true);
});

test('preference synchronization preserves the active FFlags editor across stale polls and saves', async page => {
  await page.evaluate(() => {
    app.external.enabled = app.external.running = uiTest.external.enabled = uiTest.external.running = false;
    app.settings.external_enabled = uiTest.settings.external_enabled = false;
    switchPage('flags');
    uiTest.editor = document.querySelector('input[data-value]');
    uiTest.editor.focus();
    uiTest.editor.value = 'unfinished preference edit';
    uiTest.editor.dispatchEvent(new Event('input', { bubbles: true }));
    const original = window.pywebview.api.get_state;
    window.pywebview.api.get_state = async (...args) => {
      const stale = await original(...args);
      return new Promise(resolve => { uiTest.releaseState = () => resolve(stale); });
    };
    uiTest.stalePoll = poll(true);
  });
  await page.waitForFunction(() => !!uiTest.releaseState);
  const result = await page.evaluate(async () => {
    syncPreferences();
    syncPreferences();
    uiTest.releaseState();
    await uiTest.stalePoll;
    window.pywebview.api.get_state = async () => ({ ok: false });
    await savePreferences({ motion: false });
    return { page: app.page, enabled: app.external.enabled, modal: !!app.modal,
      sameEditor: document.querySelector('input[data-value]') === uiTest.editor, focused: document.activeElement === uiTest.editor,
      value: uiTest.editor.value, writes: uiTest.calls.preferences.map(values => values[8]) };
  });
  assert.deepEqual(result, { page: 'flags', enabled: false, modal: false, sameEditor: true, focused: true, value: 'unfinished preference edit', writes: [false] });
  assert.equal(await page.locator('[data-page="external"]').isVisible(), true);
});

test('polling and preference synchronization preserve preset and Settings drafts in both windows', async page => {
  const second = await page.context().newPage();
  const errors = [];
  second.on('pageerror', error => errors.push(String(error)));
  try {
    await prepare(second);
    for (const [view, target] of [[page, 'presets'], [second, 'settings']]) {
      await view.bringToFront();
      await view.evaluate(async target => {
        app.external.enabled = app.external.running = uiTest.external.enabled = uiTest.external.running = false;
        app.settings.external_enabled = uiTest.settings.external_enabled = false;
        switchPage(target);
        if (target === 'presets') {
          await refreshPresets();
          newPresetModal();
          document.getElementById('preset-name').value = 'Unfinished preset';
          app.draft.mode = 'json';
          app.draft.json = '{"DFIntBrowser":"42"}';
          renderDraftEditor();
          uiTest.editor = document.getElementById('preset-json');
        } else {
          uiTest.editor = document.getElementById('custom-color-hex');
          uiTest.editor.closest('details').open = true;
          uiTest.editor.value = '#12ab3';
        }
      }, target);
      if (target === 'presets') await view.waitForFunction(() => document.activeElement?.id === 'preset-name');
      await view.evaluate(async () => {
        uiTest.editor.focus();
        await poll(true);
        syncPreferences();
        syncPreferences();
      });
      assert.equal(await view.locator('[data-page="external"]').isVisible(), true);
      const result = await view.evaluate(() => ({ page: app.page, focused: document.activeElement === uiTest.editor,
        connected: uiTest.editor.isConnected, value: uiTest.editor.value, enabled: app.external.enabled, writes: uiTest.calls.preferences.length }));
      assert.deepEqual(result, { page: target, focused: true, connected: true, value: target === 'presets' ? '{"DFIntBrowser":"42"}' : '#12ab3', enabled: false, writes: 0 });
    }
    assert.deepEqual(errors, []);
  } finally { await second.close(); }
});

test('all shared navigation tabs preserve FFlag, preset, GlobalSettings and Lua drafts', async page => {
  await writeSource(page, 'print("navigation draft")');
  await click(page, '[data-page="flags"]');
  await page.locator('input[data-value]').fill('unfinished flag draft');
  await click(page, '[data-page="presets"]');
  await page.waitForSelector('[data-preset="browser-saved"] input[data-control]');
  await page.locator('[data-preset="browser-saved"] input[data-control]').fill('42');
  for (const target of ['scc', 'community', 'global-settings', 'logs', 'settings', 'credits', 'external', 'lua', 'flags', 'presets']) {
    await click(page, `[data-page="${target}"]`);
    await page.waitForFunction(target => app.page === target, target);
      assert.equal(await page.locator(`[data-page="${target}"]`).getAttribute('aria-current'), 'page');
    if (target === 'flags') assert.equal(await page.locator('input[data-value]').inputValue(), 'unfinished flag draft');
    if (target === 'lua') assert.equal((await state(page)).visibleSource, 'print("navigation draft")');
    if (target === 'external') assert.equal(await page.locator('#lua-source').count(), 0);
    if (target === 'global-settings') {
      await page.waitForSelector('[data-global-value]');
      await page.locator('[data-global-value]').fill('unfinished global draft');
    }
  }
  await page.waitForSelector('[data-preset="browser-saved"] input[data-control]');
  await page.evaluate(() => refreshPresets());
  assert.equal(await page.locator('[data-preset="browser-saved"] input[data-control]').inputValue(), '42');
  await click(page, '[data-page="global-settings"]');
  await page.evaluate(() => refreshGlobalSettings());
  assert.equal(await page.locator('[data-global-value]').inputValue(), 'unfinished global draft');
});

test('always-visible External enables only on explicit navigation and blocks duplicate in-flight enables', async page => {
  await page.evaluate(() => {
    app.settings.external_enabled = uiTest.settings.external_enabled = false;
    app.external.enabled = app.external.running = uiTest.external.enabled = uiTest.external.running = false;
    switchPage('flags');
    syncPreferences();
  });
  await page.evaluate(() => poll(true));
  assert.equal(await page.evaluate(() => uiTest.calls.preferences.length), 0);
  await page.evaluate(() => {
    const original = window.pywebview.api.save_preferences;
    window.pywebview.api.save_preferences = (...args) => {
      uiTest.calls.enableRequests = (uiTest.calls.enableRequests || 0) + 1;
      return new Promise(resolve => { uiTest.releaseEnable = async () => resolve(await original(...args)); });
    };
    switchPage('external');
  });
  assert.equal(await page.locator('#external-idle').textContent(), 'External is off');
  assert.equal(await page.evaluate(() => uiTest.calls.enableRequests || 0), 0);
  await click(page, '[data-page="external"]');
  await page.waitForFunction(() => !!uiTest.releaseEnable);
  assert.equal(await page.locator('#external-idle').textContent(), 'Opening External…');
  assert.equal(await page.locator('#external-idle').getAttribute('aria-busy'), 'true');
  await click(page, '[data-page="external"]');
  await page.evaluate(() => poll(true));
  assert.equal(await page.evaluate(() => uiTest.calls.enableRequests), 1);
  await page.evaluate(async () => { await uiTest.releaseEnable(); await preferenceQueue; });
  assert.equal(await page.locator('[data-action="external-disable"]').count(), 0);
  assert.equal(await page.locator('[data-external-command="refresh"]').count(), 1);
  assert.equal(await page.locator('[data-action="external-toggle"],[data-action="external-enable"]').count(), 0);
});

test('real packaged Worker executes through DOM controls and escapes output', async page => {
  await writeSource(page, 'print("<img src=x onerror=alert(1)>", 6 * 7)\nwarn("browser warning")');
  await click(page, '[data-lua-action="execute"]');
  await terminal(page);
  const result = await state(page);
  assert.equal(result.state, 'completed', JSON.stringify(result));
  assert.equal(result.status, 'Completed');
  assert.equal(result.executeDisabled, false);
  assert.equal(result.stopDisabled, true);
  assert.deepEqual(result.output, [
    { kind: 'print', text: '<img src=x onerror=alert(1)>\t42' },
    { kind: 'warn', text: 'browser warning' },
  ]);
  assert.equal(await page.evaluate(() => document.querySelectorAll('#lua-output img').length), 0);
  assert.equal(result.calls.runtime, 1);
  cleaned(result);
});

test('real Worker performs an asynchronous external RPC through page bridge', async page => {
  await writeSource(page, 'print(game.Name)');
  await click(page, '[data-lua-action="execute"]');
  await terminal(page);
  const result = await state(page);
  assert.equal(result.state, 'completed', JSON.stringify(result));
  assert(result.calls.rpc.some(call => call.op === 'root' && call.key === 'game'));
  assert(result.output.some(line => /Game/.test(line.text)), JSON.stringify(result));
  assert(result.calls.rpc.some(call => call.op === 'release'));
  cleaned(result);
});

test('Lua editor input, indentation, Ctrl+Enter, clear and rerender preserve source', async page => {
  await writeSource(page, 'print(21 * 2)');
  await page.evaluate(() => {
    const editor = document.getElementById('lua-source');
    editor.setSelectionRange(0, 0);
    editor.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
    document.querySelector('[data-page="external"]').click();
    document.querySelector('[data-external-tab="explorer"]').click();
    document.querySelector('[data-page="lua"]').click();
  });
  assert.equal((await state(page)).visibleSource, '    print(21 * 2)');
  await page.evaluate(() => document.getElementById('lua-source').dispatchEvent(
    new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true, cancelable: true })));
  await terminal(page);
  assert.equal((await state(page)).output[0]?.text, '42');
  await click(page, '[data-lua-action="clear-output"]');
  assert.equal(await page.evaluate(() => document.getElementById('lua-output').textContent), 'No output');
  await click(page, '[data-lua-action="clear"]');
  assert.equal((await state(page)).visibleSource, '');
});

test('execution errors render in DOM and next execution recovers', async page => {
  await writeSource(page, 'error("DOM failure sentinel")');
  await click(page, '[data-lua-action="execute"]');
  await terminal(page);
  const failed = await state(page);
  assert.equal(failed.state, 'error', JSON.stringify(failed));
  assert.match(failed.status, /DOM failure sentinel/);
  assert.equal(failed.executeDisabled, false);
  assert.equal(failed.stopDisabled, true);
  assert.match(await page.evaluate(() => document.getElementById('lua-output').textContent), /DOM failure sentinel/);
  cleaned(failed);
  await writeSource(page, 'print("recovered")');
  await click(page, '[data-lua-action="execute"]');
  await terminal(page);
  assert.equal((await state(page)).state, 'completed');
});

test('Stop terminates a real CPU loop, rejects stale messages and permits restart', async page => {
  await writeSource(page, 'print("started")\nwhile true do end');
  await click(page, '[data-lua-action="execute"]');
  await page.waitForFunction(() => luaModel.current.output.length === 1);
  await page.evaluate(() => {
    uiTest.oldWorkerHandler = luaModel.worker.onmessage;
    uiTest.oldJob = luaModel.current.id;
  });
  await click(page, '[data-lua-action="stop"]');
  const stopped = await state(page);
  assert.equal(stopped.state, 'cancelled', JSON.stringify(stopped));
  assert.equal(stopped.status, 'Stopped');
  assert.equal(stopped.executeDisabled, false);
  assert.equal(stopped.stopDisabled, true);
  cleaned(stopped);
  await writeSource(page, 'print("next job")');
  await click(page, '[data-lua-action="execute"]');
  await terminal(page);
  await page.evaluate(() => uiTest.oldWorkerHandler({ data: {
    type: 'error', job: uiTest.oldJob, error: 'stale old job',
  } }));
  const next = await state(page);
  assert.equal(next.state, 'completed', JSON.stringify(next));
  assert.deepEqual(next.output, [{ kind: 'print', text: 'next job' }]);
  assert.equal(next.calls.runtime, 1, 'runtime should be cached across execution');
});

test('ten-second UI timeout terminates a real Worker and allows retry', async page => {
  await writeSource(page, 'print("started")\nwhile true do end');
  const started = Date.now();
  await click(page, '[data-lua-action="execute"]');
  await page.waitForFunction(() => luaModel.current.output.length === 1);
  await terminal(page);
  const elapsed = Date.now() - started;
  const result = await state(page);
  assert.equal(result.state, 'error', JSON.stringify(result));
  assert.equal(result.status, 'Lua execution timed out');
  assert(elapsed >= 9500 && elapsed < 15000, `timeout elapsed ${elapsed}ms`);
  assert.equal(result.executeDisabled, false);
  assert.equal(result.stopDisabled, true);
  cleaned(result);
  await writeSource(page, 'print("after timeout")');
  await click(page, '[data-lua-action="execute"]');
  await terminal(page);
  assert.equal((await state(page)).state, 'completed');
});

test('Stop while runtime is queued ignores its later successful response', async page => {
  await page.evaluate(() => {
    window.pywebview.api.get_lua_runtime = () => new Promise(resolve => {
      uiTest.releaseRuntime = async () => resolve(await window.packagedLuaAssets());
    });
    uiTest.pendingRun = runLuaAction('execute');
  });
  assert.equal((await state(page)).state, 'queued');
  assert.equal((await state(page)).executeDisabled, true);
  const queuedJob = await page.evaluate(() => luaModel.current.id);
  await page.evaluate(() => document.getElementById('lua-source').dispatchEvent(
    new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true, cancelable: true })));
  assert.equal(await page.evaluate(() => luaModel.current.id), queuedJob, 'Ctrl+Enter must not replace a queued job');
  await click(page, '[data-lua-action="stop"]');
  await page.evaluate(async () => { await uiTest.releaseRuntime(); await uiTest.pendingRun; });
  const result = await state(page);
  assert.equal(result.state, 'cancelled', JSON.stringify(result));
  assert.equal(result.status, 'Stopped');
  cleaned(result);
});

test('Stop while runtime is queued ignores its later failed response', async page => {
  await page.evaluate(() => {
    window.pywebview.api.get_lua_runtime = () => new Promise(resolve => {
      uiTest.releaseRuntime = () => resolve({ ok: false, error: 'late runtime failure' });
    });
    uiTest.pendingRun = runLuaAction('execute');
  });
  await click(page, '[data-lua-action="stop"]');
  await page.evaluate(async () => { uiTest.releaseRuntime(); await uiTest.pendingRun; });
  const result = await state(page);
  assert.equal(result.status, 'Stopped', JSON.stringify(result));
  assert.equal(result.error, '');
  cleaned(result);
});

test('delayed RPC result after Stop cannot resurrect its terminated Worker', async page => {
  await page.evaluate(() => {
    const original = window.pywebview.api.lua_external_call;
    window.pywebview.api.lua_external_call = call => {
      if (call.op !== 'root') return original(call);
      uiTest.calls.rpc.push(call);
      return new Promise(resolve => { uiTest.releaseRpc = () => resolve({
        ok: true, value: { kind: 'instance', ref: 1, name: 'Late Game', class: 'DataModel' },
      }); });
    };
  });
  await writeSource(page, 'print(game.Name)');
  await click(page, '[data-lua-action="execute"]');
  await page.waitForFunction(() => !!uiTest.releaseRpc);
  await click(page, '[data-lua-action="stop"]');
  await page.evaluate(async () => { uiTest.releaseRpc(); await Promise.resolve(); await Promise.resolve(); });
  const result = await state(page);
  assert.equal(result.state, 'cancelled', JSON.stringify(result));
  assert.deepEqual(result.output, []);
  cleaned(result);
});

test('Open and Save use bridge payload and cancelled dialogs preserve the editor', async page => {
  await click(page, '[data-lua-action="open"]');
  await page.waitForFunction(() => !luaModel.busy);
  let result = await state(page);
  assert.equal(result.visibleSource, 'print("opened")');
  assert.equal(result.visibleName, 'opened.luau');
  await writeSource(page, 'print("save me")');
  await click(page, '[data-lua-action="save"]');
  await page.waitForFunction(() => !luaModel.busy);
  result = await state(page);
  assert.deepEqual(result.calls.files[1], { action: 'save', source: 'print("save me")', name: 'opened.luau' });
  assert.equal(result.visibleName, 'saved.luau');
  await page.evaluate(() => {
    window.pywebview.api.load_lua_script = async () => ({ ok: false, cancelled: true });
    window.pywebview.api.save_lua_script = async () => ({ ok: false, cancelled: true });
  });
  for (const action of ['open', 'save']) {
    await click(page, `[data-lua-action="${action}"]`);
    await page.waitForFunction(() => !luaModel.busy);
    result = await state(page);
    assert.equal(result.visibleSource, 'print("save me")');
    assert.equal(result.visibleName, 'saved.luau');
    assert.equal(result.error, '');
  }
});

test('file failures display error, restore controls and allow subsequent Open', async page => {
  await page.evaluate(() => {
    uiTest.originalOpen = window.pywebview.api.load_lua_script;
    window.pywebview.api.load_lua_script = async () => ({ ok: false, error: 'File fixture denied' });
  });
  await click(page, '[data-lua-action="open"]');
  await page.waitForFunction(() => !luaModel.busy);
  assert.equal((await state(page)).status, 'File fixture denied');
  assert.equal(await page.evaluate(() => document.querySelector('[data-lua-action="open"]').disabled), false);
  await page.evaluate(() => { window.pywebview.api.load_lua_script = uiTest.originalOpen; });
  await click(page, '[data-lua-action="open"]');
  await page.waitForFunction(() => !luaModel.busy);
  assert.equal((await state(page)).visibleName, 'opened.luau');
});

test('delayed Open updates the current editor after leaving and returning to Lua', async page => {
  await writeSource(page, 'print("old editor")');
  await page.evaluate(() => {
    window.pywebview.api.load_lua_script = () => new Promise(resolve => {
      uiTest.releaseOpen = () => resolve({ ok: true, source: 'print("loaded file")', name: 'loaded.luau' });
    });
    uiTest.pendingOpen = runLuaAction('open');
    document.querySelector('[data-page="external"]').click();
    document.querySelector('[data-external-tab="explorer"]').click();
    document.querySelector('[data-page="lua"]').click();
  });
  await page.evaluate(async () => { uiTest.releaseOpen(); await uiTest.pendingOpen; });
  const result = await state(page);
  await click(page, '[data-lua-action="save"]');
  await page.waitForFunction(() => !luaModel.busy);
  result.savedFile = (await state(page)).calls.files.at(-1);
  assert.equal(result.visibleName, 'loaded.luau');
  assert.equal(result.visibleSource, result.source, JSON.stringify(result));
  assert.equal(result.visibleSource, 'print("loaded file")');
  assert.deepEqual(result.savedFile, { action: 'save', source: 'print("loaded file")', name: 'loaded.luau' });
});

test('running result survives ordinary tab/page navigation without replacing other DOM', async page => {
  await writeSource(page, 'task.wait(0.3)\nprint("after navigation")');
  await click(page, '[data-lua-action="execute"]');
  await click(page, '[data-page="settings"]');
  await page.evaluate(() => {
    uiTest.editor = document.getElementById('custom-color-hex');
    uiTest.editor.closest('details').open = true;
    uiTest.editor.focus();
    uiTest.editor.value = '#12ab3';
  });
  await terminal(page);
  assert.equal(await page.evaluate(() => app.page), 'settings');
  assert.equal(await page.evaluate(() => document.querySelectorAll('#lua-source,#lua-output').length), 0);
  assert.equal(await page.evaluate(() => document.activeElement === uiTest.editor && uiTest.editor.isConnected && uiTest.editor.value === '#12ab3'), true);
  await click(page, '[data-page="lua"]');
  const result = await state(page);
  assert.equal(result.state, 'completed', JSON.stringify(result));
  assert.equal(result.output[0]?.text, 'after navigation');
  assert.equal(result.visibleSource, 'task.wait(0.3)\nprint("after navigation")');
});

test('External preference changes preserve a running local Lua Worker and its draft', async page => {
  await writeSource(page, 'print("started")\nwhile true do task.wait(0.1) end');
  await click(page, '[data-lua-action="execute"]');
  await page.waitForFunction(() => luaModel.current.output.length === 1);
  const workerUrl = (await state(page)).workerUrl;
  await click(page, '[data-page="external"]');
  await page.evaluate(() => savePreferences({ external_enabled: false }));
  await page.evaluate(() => preferenceQueue);
  await page.waitForFunction(() => app.page === 'flags');
  await click(page, '[data-page="lua"]');
  let result = await state(page);
  assert.equal(result.external.enabled, false);
  assert.equal(result.external.running, false);
  assert.equal(result.state, 'running', JSON.stringify(result));
  assert.equal(result.workerUrl, workerUrl);
  assert.equal(result.stopDisabled, false);
  assert.equal(result.visibleSource, 'print("started")\nwhile true do task.wait(0.1) end');
  assert.equal(await page.locator('[data-page="external"]').isVisible(), true);
  assert.deepEqual(result.calls.preferences.map(values => values[8]), [false]);
  await click(page, '[data-lua-action="stop"]');
  result = await state(page);
  assert.equal(result.state, 'cancelled', JSON.stringify(result));
  cleaned(result);
});

test('External disabled by a fresh state poll preserves running local Lua until explicit Stop', async page => {
  await writeSource(page, 'print("started")\nwhile true do task.wait(0.1) end');
  await click(page, '[data-lua-action="execute"]');
  await page.waitForFunction(() => luaModel.current.output.length === 1);
  await page.evaluate(async () => {
    uiTest.settings.external_enabled = false;
    uiTest.external.enabled = uiTest.external.running = false;
    await poll(true);
  });
  let result = await state(page);
  assert.equal(result.state, 'running', JSON.stringify(result));
  assert.equal(result.worker, true);
  assert.equal(result.external.enabled, false);
  assert.equal(result.calls.preferences.length, 0);
  assert.equal(await page.evaluate(() => app.page), 'lua');
  assert.equal(await page.locator('#lua-source').isVisible(), true);
  await click(page, '[data-lua-action="stop"]');
  result = await state(page);
  assert.equal(result.state, 'cancelled', JSON.stringify(result));
  cleaned(result);
});

test('standalone Lua executes print and Vector arithmetic with External disabled and no auto-enable', async page => {
  await page.evaluate(() => {
    app.settings.external_enabled = uiTest.settings.external_enabled = false;
    app.external.enabled = app.external.running = uiTest.external.enabled = uiTest.external.running = false;
    switchPage('settings');
  });
  await click(page, '[data-page="lua"]');
  await writeSource(page, 'local v = Vector3.new(1, 2, 3) + Vector3.new(4, 5, 6)\nprint(6 * 7, v.X, v.Y, v.Z)');
  assert.equal((await state(page)).executeDisabled, false);
  await click(page, '[data-lua-action="execute"]');
  await terminal(page);
  let result = await state(page);
  assert.equal(result.state, 'completed', JSON.stringify(result));
  assert.deepEqual(result.output, [{ kind: 'print', text: '42\t5\t7\t9' }]);
  cleaned(result);
  await click(page, '[data-page="flags"]');
  await click(page, '[data-page="lua"]');
  assert.equal((await state(page)).visibleSource, result.source);
  await writeSource(page, 'print("Ctrl+Enter without External")');
  await page.evaluate(() => document.getElementById('lua-source').dispatchEvent(
    new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true, cancelable: true })));
  await terminal(page);
  result = await state(page);
  assert.equal(result.state, 'completed', JSON.stringify(result));
  assert.deepEqual(result.output, [{ kind: 'print', text: 'Ctrl+Enter without External' }]);
  assert.equal(result.calls.runtime, 1, 'the standalone page must keep the bundled runtime cache');
  assert.equal(result.calls.preferences.length, 0);
  assert.deepEqual(result.calls.rpc.filter(call => call.op !== 'release'), [], 'local arithmetic must not use External RPC');
  assert.equal(result.calls.views.filter(call => call.active).length, 0);
  assert.equal(result.external.enabled, false);
  assert.equal(result.external.running, false);
  assert.equal(await page.evaluate(() => !!app.modal), false);
  cleaned(result);
});

test('late External view response after navigation does not change the current model', async page => {
  await page.evaluate(() => {
    stopExternalView();
    window.pywebview.api.get_external_view = (revision, active) => active ? new Promise(resolve => {
      uiTest.releaseView = () => resolve({ ok: true, revision: 'late', data: {
        snapshot: { ...uiTest.snapshot, message: 'stale view result' },
      } });
    }) : Promise.resolve({ ok: true });
    switchPage('external');
    startExternalView();
  });
  await page.waitForFunction(() => !!uiTest.releaseView);
  await click(page, '[data-page="settings"]');
  await page.evaluate(async () => { uiTest.releaseView(); await Promise.resolve(); await Promise.resolve(); });
  const result = await page.evaluate(() => ({ page: app.page, message: externalModel.snapshot.message, view: externalView }));
  assert.equal(result.page, 'settings');
  assert.equal(result.message, 'Waiting for Roblox');
  assert.equal(result.view, null);
});

async function main() {
  const { firefox } = findPlaywright();
  const executablePath = findFirefox(firefox);
  const browser = await firefox.launch({ headless: true, executablePath });
  const results = [];
  console.log('Headless Firefox: ' + executablePath);
  try {
    if (args.includes('--smoke')) {
      const page = await browser.newPage({ viewport: { width: 1240, height: 800 } });
      try {
        const errors = [];
        page.on('pageerror', error => errors.push(String(error)));
        await page.goto(pathToFileURL(path.join(project, 'ui.html')).href);
        await page.waitForFunction(() => app.ready);
        const smoke = await page.evaluate(fs.readFileSync(path.join(__dirname, 'ui-smoke.js'), 'utf8'));
        assert.deepEqual(errors, []);
        console.log(`PASS existing ui-smoke.js (${smoke.passed} assertions)`);
      } finally { await page.close(); }
    }
    for (const { name, body } of tests.filter(test => test.name.toLowerCase().includes(filter.toLowerCase()))) {
      const context = await browser.newContext({ viewport: { width: 1240, height: 800 } });
      const page = await context.newPage();
      const errors = [];
      const started = Date.now();
      page.on('pageerror', error => errors.push(String(error)));
      try {
        await prepare(page);
        await body(page);
        assert.deepEqual(errors, [], 'Unexpected browser page errors');
        if (screenshots) {
          fs.mkdirSync(screenshots, { recursive: true });
          await page.screenshot({ path: path.join(screenshots, name.replace(/[^a-z0-9]+/gi, '-').slice(0, 100) + '.png'), fullPage: true, animations: 'disabled' });
        }
        results.push({ name, passed: true, milliseconds: Date.now() - started });
        console.log(`PASS ${name} (${Date.now() - started}ms)`);
      } catch (error) {
        results.push({ name, passed: false, milliseconds: Date.now() - started, error: error.message, pageErrors: errors });
        console.log(`FAIL ${name}\n${error.message}`);
      } finally { await context.close(); }
    }
  } finally { await browser.close(); }
  const passed = results.filter(result => result.passed).length;
  const failed = results.length - passed;
  console.log(JSON.stringify({ passed, failed, results }, null, 2));
  if (failed) process.exitCode = 1;
}

main().catch(error => { console.error(error); process.exitCode = 1; });
