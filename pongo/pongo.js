(() => {
    'use strict';

    const KEY = 'pongo_state_v1';
    const $ = (id) => document.getElementById(id);
    const el = Object.fromEntries([
        'error', 'setup', 'player-count', 'player-inputs', 'add-player', 'start',
        'game', 'game-title', 'game-description', 'reset', 'wheel', 'turn',
        'ready', 'spin', 'choices', 'progress', 'board', 'sound', 'sound-error',
        'result-dialog', 'result-player', 'result-action', 'result-gift', 'result-icon', 'result-continue'
    ].map((id) => [id, $(id)]));

    let state = { names: ['', ''], game: null };
    try {
        const saved = localStorage.getItem(KEY);
        if (saved) {
            const parsed = JSON.parse(saved);
            if (!Array.isArray(parsed.names) || parsed.names.length < 2 || parsed.names.length > 50 ||
                !parsed.names.every((name) => typeof name === 'string') ||
                !(parsed.game === null || (parsed.game && Array.isArray(parsed.game.players) &&
                    ['distribution', 'playing', 'finished'].includes(parsed.game.phase)))) {
                throw new Error('Datos guardados no válidos');
            }
            state = parsed;
        }
    } catch (error) {
        showError('No se pudieron leer los datos guardados. Comprueba el almacenamiento del navegador.');
        console.error(error);
    }

    function showError(message) {
        el.error.textContent = message;
        el.error.hidden = false;
    }

    function save() {
        try {
            localStorage.setItem(KEY, JSON.stringify(state));
            el.error.hidden = true;
        } catch (error) {
            showError('No se pueden guardar los cambios en este navegador. La partida podría perderse al recargar.');
            console.error(error);
        }
    }

    function randomItem(items) {
        return items[Math.floor(Math.random() * items.length)];
    }

    let audioContext;
    let soundEnabled = true;
    let revealing = false;
    let revealTimer;
    const activeSounds = new Set();

    function playSound(effect) {
        if (!soundEnabled) return;
        try {
            const AudioContext = window.AudioContext || window.webkitAudioContext;
            if (!AudioContext) throw new Error('Web Audio no está disponible');
            if (!audioContext) audioContext = new AudioContext();
            if (audioContext.state === 'suspended') {
                audioContext.resume().catch(soundFailure);
            }
            const notes = {
                spin: [[660, 0, .05], [590, .1, .05], [520, .22, .05], [450, .36, .05], [390, .53, .07], [740, .68, .14]],
                swap: [[440, 0, .12], [660, .12, .16]],
                open: [[523, 0, .13], [659, .13, .13], [784, .26, .24]],
                finish: [[523, 0, .13], [659, .13, .13], [784, .26, .13], [1047, .39, .35]]
            };
            const now = audioContext.currentTime;
            notes[effect].forEach(([frequency, offset, duration]) => {
                const oscillator = audioContext.createOscillator();
                const gain = audioContext.createGain();
                oscillator.type = effect === 'spin' ? 'triangle' : 'sine';
                oscillator.frequency.value = frequency;
                gain.gain.setValueAtTime(.0001, now + offset);
                gain.gain.exponentialRampToValueAtTime(.12, now + offset + .01);
                gain.gain.exponentialRampToValueAtTime(.0001, now + offset + duration);
                oscillator.connect(gain);
                gain.connect(audioContext.destination);
                activeSounds.add(oscillator);
                oscillator.onended = () => activeSounds.delete(oscillator);
                oscillator.start(now + offset);
                oscillator.stop(now + offset + duration);
            });
        } catch (error) {
            soundFailure(error);
        }
    }

    function soundFailure(error) {
        console.error('No se pudieron reproducir los efectos de sonido:', error);
        el['sound-error'].textContent = 'No se pudieron reproducir los efectos de sonido en este navegador.';
        el['sound-error'].hidden = false;
    }

    el.sound.addEventListener('click', () => {
        soundEnabled = !soundEnabled;
        el.sound.textContent = soundEnabled ? '🔊 Sonido' : '🔇 Sonido';
        el.sound.setAttribute('aria-pressed', String(soundEnabled));
        el.sound.setAttribute('aria-label', soundEnabled ? 'Silenciar efectos de sonido' : 'Activar efectos de sonido');
        if (!soundEnabled && audioContext) {
            activeSounds.forEach((oscillator) => oscillator.stop());
            activeSounds.clear();
            audioContext.suspend().catch(soundFailure);
        }
    });

    function renderSetup() {
        el['player-count'].value = state.names.length;
        el['player-inputs'].replaceChildren();
        state.names.forEach((name, index) => {
            const row = document.createElement('div');
            row.className = 'player-field';
            const label = document.createElement('label');
            label.textContent = `Jugador ${index + 1}`;
            const input = document.createElement('input');
            input.type = 'text';
            input.maxLength = 60;
            input.placeholder = 'Nombre';
            input.value = name;
            input.addEventListener('input', () => {
                state.names[index] = input.value;
                save();
            });
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'remove';
            remove.textContent = '×';
            remove.setAttribute('aria-label', `Quitar jugador ${index + 1}`);
            remove.disabled = state.names.length <= 2;
            remove.addEventListener('click', () => {
                state.names.splice(index, 1);
                save();
                renderSetup();
            });
            label.append(input);
            row.append(label, remove);
            el['player-inputs'].append(row);
        });
        el['add-player'].disabled = state.names.length >= 50;
    }

    function renderBoard() {
        const players = state.game.players;
        el.progress.textContent = `${players.filter((player) => player.opened).length} / ${players.length} abiertos`;
        el.board.replaceChildren();
        players.forEach((player) => {
            const card = document.createElement('div');
            card.className = `player-card${player.opened ? ' opened' : ''}`;
            const number = document.createElement('span');
            number.className = 'gift-number';
            number.textContent = player.gift;
            const info = document.createElement('div');
            info.className = 'player-info';
            const name = document.createElement('strong');
            name.textContent = player.name;
            const status = document.createElement('small');
            status.textContent = player.opened ? 'Regalo abierto' : player.swapped ? 'Ya ha intercambiado' : 'Pendiente de intercambiar';
            info.append(name, status);
            const badge = document.createElement('span');
            badge.className = 'badge';
            badge.textContent = player.opened ? '✓' : '🎁';
            card.append(number, info, badge);
            el.board.append(card);
        });
    }

    function canOpen(player, active) {
        if (!player.swapped) return false;
        const remaining = active.filter((other) => other !== player);
        return remaining.length !== 1 || remaining[0].swapped;
    }

    function showResult() {
        const game = state.game;
        const player = game.players[game.pending.player];
        const swap = game.pending.action === 'swap';
        el['result-player'].textContent = player.name;
        el['result-action'].textContent = swap ? '¡Intercambia tu regalo!' : '¡Abre tu regalo!';
        el['result-gift'].textContent = `Regalo número ${player.gift}`;
        el['result-icon'].textContent = swap ? '🔄' : '🎁';
        el['result-dialog'].showModal();
    }

    el['result-continue'].addEventListener('click', () => el['result-dialog'].close());
    el['result-dialog'].addEventListener('close', () => {
        revealing = false;
        if (state.game && state.game.pending) {
            renderGame();
            el.choices.querySelector('button').focus();
        }
    });

    function renderGame() {
        const game = state.game;
        document.body.classList.add('game-active');
        const active = game.players.filter((player) => !player.opened);
        el.setup.hidden = true;
        el.game.hidden = false;
        renderBoard();
        el.ready.hidden = game.phase !== 'distribution';
        el.spin.hidden = game.phase !== 'playing' || game.pending !== null;
        el.choices.hidden = true;
        el.choices.replaceChildren();
        el.turn.replaceChildren();

        if (game.phase === 'distribution') {
            el['game-title'].textContent = '¡Repartid los regalos!';
            el['game-description'].textContent = 'Entregad a cada persona el regalo con el número indicado en el tablero.';
            el.turn.textContent = 'Cuando todos tengan su regalo físico, ¡que empiece la fiesta!';
        } else if (game.phase === 'finished') {
            el['game-title'].textContent = '¡Todos los regalos tienen dueño!';
            el['game-description'].textContent = 'La partida ha terminado. ¿Quién se lleva el regalo más lamentable?';
            el.turn.textContent = '🎉 ¡Enhorabuena a todos!';
        } else if (revealing) {
            el.turn.textContent = '¡La ruleta está decidiendo!';
        } else {
            el['game-title'].textContent = '¡Que gire la ruleta!';
            el['game-description'].textContent = 'La ruleta elige al jugador y la acción. Cada persona debe intercambiar al menos una vez.';
            if (game.pending === null) {
                el.turn.textContent = '¿Quién será el siguiente?';
            } else {
                const player = game.players[game.pending.player];
                const title = document.createElement('strong');
                title.textContent = player.name;
                const message = document.createElement('p');
                if (game.pending.action === 'swap') {
                    message.textContent = `¡Intercambia tu regalo ${player.gift}! Elige a alguien con regalo cerrado y realizad el cambio físico.`;
                    el.choices.hidden = false;
                    active.filter((other) => other !== player).forEach((other) => {
                        const button = document.createElement('button');
                        button.type = 'button';
                        button.className = 'button secondary';
                        button.textContent = `${other.name} · regalo ${other.gift}`;
                        button.addEventListener('click', () => {
                            playSound('swap');
                            [player.gift, other.gift] = [other.gift, player.gift];
                            player.swapped = true;
                            other.swapped = true;
                            game.pending = null;
                            save();
                            renderGame();
                        });
                        el.choices.append(button);
                    });
                } else {
                    message.textContent = `¡Abre tu regalo ${player.gift}! Una vez abierto, es tuyo.`;
                    const button = document.createElement('button');
                    button.type = 'button';
                    button.className = 'button primary';
                    button.textContent = 'Ya he abierto mi regalo';
                    button.addEventListener('click', () => {
                        player.opened = true;
                        game.pending = null;
                        if (game.players.every((item) => item.opened)) game.phase = 'finished';
                        playSound(game.phase === 'finished' ? 'finish' : 'open');
                        save();
                        renderGame();
                    });
                    el.choices.hidden = false;
                    el.choices.append(button);
                }
                el.turn.append(title, message);
            }
        }
    }

    el['player-count'].addEventListener('change', () => {
        const count = Number(el['player-count'].value);
        if (!Number.isInteger(count) || count < 2 || count > 50) {
            showError('Introduce una cantidad de jugadores entre 2 y 50.');
            el['player-count'].value = state.names.length;
            return;
        }
        if (count < state.names.length && state.names.slice(count).some((name) => name.trim()) &&
            !confirm('Se quitarán los últimos jugadores de la lista. ¿Continuar?')) {
            el['player-count'].value = state.names.length;
            return;
        }
        while (state.names.length < count) state.names.push('');
        state.names.length = count;
        save();
        renderSetup();
    });

    el['add-player'].addEventListener('click', () => {
        if (state.names.length >= 50) return;
        state.names.push('');
        save();
        renderSetup();
        el['player-inputs'].lastElementChild.querySelector('input').focus();
    });

    el.start.addEventListener('click', () => {
        const names = state.names.map((name) => name.trim());
        if (names.some((name) => !name)) {
            showError('Escribe el nombre de todos los jugadores antes de empezar.');
            return;
        }
        if (new Set(names.map((name) => name.toLocaleLowerCase())).size !== names.length) {
            showError('Cada jugador debe tener un nombre distinto para poder identificarlo.');
            return;
        }
        const gifts = names.map((_, index) => index + 1);
        for (let i = gifts.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [gifts[i], gifts[j]] = [gifts[j], gifts[i]];
        }
        state.names = names;
        state.game = {
            phase: 'distribution',
            pending: null,
            players: names.map((name, index) => ({ name, gift: gifts[index], swapped: false, opened: false }))
        };
        save();
        renderGame();
    });

    el.ready.addEventListener('click', () => {
        state.game.phase = 'playing';
        save();
        renderGame();
    });

    el.spin.addEventListener('click', () => {
        playSound('spin');
        const game = state.game;
        const active = game.players.filter((player) => !player.opened);
        const player = randomItem(active);
        const actions = [];
        if (active.length > 1) actions.push('swap');
        if (canOpen(player, active)) actions.push('open');
        game.pending = { player: game.players.indexOf(player), action: randomItem(actions) };
        revealing = true;
        el.wheel.classList.remove('spinning');
        void el.wheel.offsetWidth;
        el.wheel.classList.add('spinning');
        save();
        renderGame();
        const delay = window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 800;
        revealTimer = setTimeout(() => {
            if (state.game === game && game.pending) showResult();
        }, delay);
    });

    el.reset.addEventListener('click', () => {
        if (state.game.phase !== 'finished' && !confirm('¿Abandonar la partida actual y volver a configurar los jugadores?')) return;
        clearTimeout(revealTimer);
        revealing = false;
        state.game = null;
        save();
        document.body.classList.remove('game-active');
        el.game.hidden = true;
        el.setup.hidden = false;
        renderSetup();
    });

    if (state.game) {
        revealing = !!state.game.pending;
        renderGame();
        if (revealing) showResult();
    } else renderSetup();
})();
