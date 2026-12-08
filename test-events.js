const assert = require('node:assert/strict');
const { chromium } = require('playwright');

(async () => {
    const key = process.env.DOOM_WS_KEY;
    if (!key || !key.trim()) throw new Error('Set DOOM_WS_KEY to the server key before running this test');
    const browser = await chromium.launch({ headless: true });
    try {
        const defaultPage = await browser.newPage();
        await defaultPage.goto('http://127.0.0.1:8000/');
        const defaultSubmission = defaultPage.waitForResponse(response =>
            new URL(response.url()).pathname === '/events'
        );
        await defaultPage.evaluate(() => window.dispatchEvent(new CustomEvent('doom-engine-started', {
            detail: { selection: 'freedoom1' }
        })));
        const defaultResponse = await defaultSubmission;
        assert.equal(defaultResponse.status(), 204);
        assert.equal(defaultResponse.request().postDataJSON().session_kind, 'interactive');
        await defaultPage.close();

        const page = await browser.newPage();
        const submitted = [];
        page.on('response', response => {
            if (new URL(response.url()).pathname === '/events') {
                assert.equal(response.status(), 204);
                submitted.push(response.request().postDataJSON());
            }
        });
        await page.goto('http://127.0.0.1:8000/?telemetry_test=1');
        await page.evaluate(key => new Promise((resolve, reject) => {
            window.testEvents = [];
            const socket = new WebSocket(`ws://${location.host}/ws/events`);
            socket.onopen = () => socket.send(JSON.stringify({ key }));
            socket.onerror = reject;
            socket.onclose = () => reject(new Error('WebSocket closed before authentication'));
            socket.onmessage = event => {
                const message = JSON.parse(event.data);
                if (message.type === 'authenticated') resolve();
                else window.testEvents.push(message);
            };
        }), key);
        await page.keyboard.press('ArrowUp');
        await page.click('#btn-start');
        await page.waitForFunction(() => window.__DOOM_RUNNING__ === true, null, { timeout: 35000 });
        await page.waitForFunction(() => document.querySelector('footer').textContent.includes('event collection: recording'));
        await page.keyboard.press('ArrowUp');
        await page.keyboard.press('KeyQ');
        await page.keyboard.press('Space');
        await page.click('#canvas');
        await page.waitForFunction(() => document.pointerLockElement === document.getElementById('canvas'));
        await page.mouse.down();
        await page.mouse.up();
        await page.waitForTimeout(500);

        assert.deepEqual(submitted.map(event => event.type), ['engine_started', 'key_down', 'key_down', 'mouse_down']);
        assert.deepEqual(submitted.slice(1, 3).map(event => event.detail.code), ['ArrowUp', 'Space']);
        assert.equal(submitted[3].detail.button, 0);
        const sessionId = submitted[0].session_id;
        await page.waitForFunction(
            id => window.testEvents.filter(event => event.session_id === id).length === 4,
            sessionId
        );
        const streamed = await page.evaluate(
            id => window.testEvents.filter(event => event.session_id === id),
            sessionId
        );
        assert.deepEqual(streamed.sort((a, b) => a.sequence - b.sequence),
            [...submitted].sort((a, b) => a.sequence - b.sequence));
        const history = await page.evaluate(async key => {
            const response = await fetch('/api/events', { headers: { Authorization: `Bearer ${key}` } });
            if (!response.ok) throw new Error(`History request failed: ${response.status}`);
            return (await response.json()).events;
        }, key);
        const lines = history.filter(event => event.session_id === sessionId)
            .sort((a, b) => a.sequence - b.sequence);
        assert.deepEqual(lines, submitted);
        console.log('Event test passed: engine start, keys and mouse persisted; pre-start and unrelated keys ignored.');
    } finally {
        await browser.close();
    }
})().catch(error => {
    console.error(error);
    process.exitCode = 1;
});
