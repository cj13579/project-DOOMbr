const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

(async () => {
    const browser = await chromium.launch({ headless: true });
    try {
        const page = await browser.newPage();
        const received = [];
        const errors = [];
        page.on('pageerror', error => errors.push(error.message));
        page.on('response', response => {
            if (new URL(response.url()).pathname === '/events') {
                assert.equal(response.status(), 204);
                received.push(response.request().postDataJSON());
            }
        });
        if (process.env.DOOM_TEST_BUILD === '1') {
            const built = path.join(__dirname, '..', 'doom-wasm-source', 'src');
            await page.route('**/engine/chocolate-doom.js', route =>
                route.fulfill({ path: path.join(built, 'websockets-doom.js'), contentType: 'application/javascript' }));
            await page.route('**/engine/chocolate-doom.wasm', route =>
                route.fulfill({ path: path.join(built, 'websockets-doom.wasm'), contentType: 'application/wasm' }));
        }
        if (process.env.DOOM_TEST_FIXTURE === '1' || process.env.DOOM_TEST_EXIT === '1' ||
            process.env.DOOM_TEST_DEATH === '1') {
            const wad = fs.readFileSync(path.join(__dirname, 'docs', 'wads', 'freedoom1.wad'));
            const directory = wad.readUInt32LE(8);
            const things = wad.readUInt32LE(directory + 16);
            const entities = process.env.DOOM_TEST_FIXTURE !== '1' ? [] : [
                [-416, 256, 0, 2014, 7],
                [-320, 256, 180, 3004, 7],
                [-320, 304, 180, 3004, 7],
                [-320, 208, 180, 3004, 7]
            ];
            entities.forEach((entity, index) => entity.forEach((value, field) =>
                wad.writeInt16LE(value, things + index * 10 + field * 2)));
            if (process.env.DOOM_TEST_EXIT === '1' || process.env.DOOM_TEST_DEATH === '1') {
                const sectorsEntry = directory + 8 * 16;
                const sectors = wad.readUInt32LE(sectorsEntry);
                const length = wad.readUInt32LE(sectorsEntry + 4);
                for (let offset = 0; offset < length; offset += 26)
                    wad.writeUInt16LE(process.env.DOOM_TEST_EXIT === '1' ? 11 : 5, sectors + offset + 22);
            }
            await page.route('**/wads/freedoom1.wad', route =>
                route.fulfill({ body: wad, contentType: 'application/octet-stream' }));
        }
        await page.goto('http://127.0.0.1:8000/?telemetry_test=1');
        await page.click('#btn-start');
        await page.waitForFunction(() => window.__DOOM_RUNNING__ === true, null, { timeout: 35000 });
        await page.waitForTimeout(10000);
        assert(!received.some(event => event.type === 'level_started'), 'attract-mode demo must not generate gameplay events');

        for (let i = 0; i < 4; i++) {
            await page.keyboard.press('Enter');
            await page.waitForTimeout(400);
        }
        await page.waitForFunction(() => document.querySelector('footer').textContent.includes('event collection: recording'));
        const deadline = Date.now() + 15000;
        while (!received.some(event => event.type === 'level_started') && Date.now() < deadline) {
            await page.waitForTimeout(200);
        }
        const started = received.find(event => event.type === 'level_started');
        assert(started, 'starting a game should emit a level_started event');
        assert.equal(started.detail.episode, 1);
        assert.equal(started.detail.map, 1);
        assert(started.detail.health > 0);

        await page.keyboard.down('KeyW');
        await page.keyboard.down('Space');
        await page.waitForTimeout(12000);
        await page.keyboard.up('KeyW');
        await page.keyboard.up('Space');
        await page.waitForTimeout(1000);
        if (process.env.DOOM_DEBUG_SCREENSHOT)
            await page.screenshot({ path: process.env.DOOM_DEBUG_SCREENSHOT });

        const sessionId = started.session_id;
        const history = await page.evaluate(async () => (await (await fetch('/api/events')).json()).events);
        const persisted = history.filter(event => event.session_id === sessionId);
        assert(persisted.some(event => event.type === 'level_started'));
        assert(persisted.every(event => event.session_kind === 'automated_test'));
        assert.deepEqual(errors, []);
        console.log('Gameplay event types:', [...new Set(persisted.map(event => event.type))].join(', '));
        if (process.env.DOOM_TEST_FIXTURE === '1') {
            const pickup = persisted.find(event => event.type === 'pickup');
            const damage = persisted.find(event => event.type === 'player_damaged');
            const kill = persisted.find(event => event.type === 'monster_killed');
            assert(pickup, 'fixture pickup must be recorded');
            assert.equal(pickup.detail.health, 101);
            assert(damage && damage.detail.damage > 0 && damage.detail.health >= 0, 'fixture damage must be recorded');
            assert(kill && typeof kill.detail.credited_to_player === 'boolean', 'fixture monster death must be recorded');
        }
        if (process.env.DOOM_TEST_EXIT === '1')
            assert(persisted.some(event => event.type === 'level_completed'), 'fixture level exit must be recorded');
        if (process.env.DOOM_TEST_DEATH === '1') {
            assert(persisted.some(event => event.type === 'player_died'), 'fixture player death must be recorded');
            assert(persisted.some(event => event.type === 'player_damaged' && event.detail.health === 0));
        }
        console.log('Gameplay test passed: real level start persisted, attract demo excluded.');
    } finally {
        await browser.close();
    }
})().catch(error => {
    console.error(error);
    process.exitCode = 1;
});
