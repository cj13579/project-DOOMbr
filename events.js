(() => {
    'use strict';

    const params = new URLSearchParams(location.search);
    const isTestSession = params.get('telemetry_test') === '1';

    const sessionId = crypto.randomUUID();
    const sessionKind = isTestSession ? 'automated_test' : 'interactive';
    const keys = new Set([
        'KeyW', 'KeyA', 'KeyS', 'KeyD',
        'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight',
        'ControlLeft', 'ControlRight', 'ShiftLeft', 'ShiftRight',
        'AltLeft', 'AltRight', 'Space', 'Comma', 'Period',
        'Digit1', 'Digit2', 'Digit3', 'Digit4', 'Digit5', 'Digit6', 'Digit7',
        'Tab', 'Escape', 'Enter'
    ]);
    let sequence = 0;
    let failed = false;
    const status = document.createElement('p');
    status.textContent = 'Local event collection: waiting for game';
    document.querySelector('footer').appendChild(status);

    function record(type, detail) {
        const event = {
            session_id: sessionId,
            session_kind: sessionKind,
            sequence: ++sequence,
            timestamp: new Date().toISOString(),
            type,
            detail
        };
        fetch('./events', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(event),
            keepalive: true
        }).then(response => {
            if (!response.ok) throw new Error(`collector returned ${response.status}`);
            if (!failed) status.textContent = 'Local event collection: recording';
        }).catch(error => {
            failed = true;
            status.textContent = 'Local event collection failed; check browser console';
            console.error('[Event collector]', error);
        });
    }

    window.addEventListener('doom-engine-started', event => {
        record('engine_started', { selection: event.detail.selection });
    });

    window.addEventListener('doom-gameplay', event => {
        const { kind, episode, map, level_tic, value1, value2, value3 } = event.detail;
        const location = { episode, map, level_tic };
        switch (kind) {
            case 1:
                record('pickup', { ...location, sprite_id: value1, health: value2, armor: value3 });
                break;
            case 2:
                record('monster_killed', {
                    ...location, monster_type_id: value1, credited_to_player: Boolean(value2), kill_count: value3
                });
                break;
            case 3:
                record('player_died', location);
                break;
            case 4:
                record('player_damaged', { ...location, damage: value1, health: value2, armor: value3 });
                break;
            case 5:
                record('level_started', { ...location, skill_id: value1, health: value2 });
                break;
            case 6:
                record('level_completed', { ...location, kills: value1, items: value2, secrets: value3 });
                break;
            default:
                console.error('[Event collector] Unknown gameplay event:', kind);
        }
    });

    window.addEventListener('keydown', event => {
        if (!window.__DOOM_RUNNING__ || event.repeat || !keys.has(event.code)) return;
        // The upstream touch controls dispatch the same synthetic key to both targets.
        if (!event.isTrusted && event.target !== window) return;
        record('key_down', { code: event.code });
    });

    document.getElementById('canvas').addEventListener('mousedown', event => {
        if (window.__DOOM_RUNNING__ && document.pointerLockElement === event.currentTarget) {
            record('mouse_down', { button: event.button });
        }
    });
})();
