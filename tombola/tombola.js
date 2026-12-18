(() => {
    'use strict';

    const $ = (id) => document.getElementById(id);
    const TAU = Math.PI * 2;
    const STORAGE_KEY = 'tombola_state_v1';
    const DEFAULT_MUSIC_VOLUME = 40;
    const MIN_TOTAL = 5;
    const MAX_TOTAL = 200;
    const DEFAULT_TOTAL = 50;
    const MAX_VISIBLE_BALLS = 42;
    const IDLE_OMEGA = 0.7;
    const SPIN_OMEGA = 12;
    const MYSTERY_COLOR = '#d4a017';
    const COLORS = ['#ff3b3b', '#ffb703', '#2ecc71', '#1e90ff', '#9b59b6', '#ff5fa8', '#00b8c2', '#ff7f11'];

    const els = {
        board: $('board'),
        boardWrap: $('board-wrap'),
        btnDraw: $('btn-draw'),
        btnUndo: $('btn-undo'),
        btnSound: $('btn-sound'),
        btnConfig: $('btn-config'),
        btnFullscreen: $('btn-fullscreen'),
        count: $('count'),
        total: $('total'),
        history: $('history'),
        reveal: $('reveal'),
        revealText: $('reveal-text'),
        bigBall: $('big-ball'),
        bigNum: $('big-num'),
        confetti: $('confetti'),
        toast: $('toast'),
        modal: $('config-modal'),
        cfgTotal: $('cfg-total'),
        cfgApply: $('cfg-apply'),
        cfgCancel: $('cfg-cancel'),
        garland: $('garland'),
        signBulbs: $('sign-bulbs'),
        canvas: $('drum'),
        music: $('bg-music'),
        musicVolume: $('music-volume'),
        btnMusic: $('btn-music'),
        btnMusicPlay: $('btn-music-play'),
        musicSeek: $('music-seek'),
        musicTime: $('music-time'),
        fairPhrase: $('fair-phrase'),
        sign: document.querySelector('.sign'),
    };

    // ---------- Utilidades ----------
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    const lerp = (a, b, t) => a + (b - a) * t;
    const easeIn = (t) => t * t;
    const clampTotal = (v) => Math.max(MIN_TOTAL, Math.min(MAX_TOTAL, Math.round(Number(v)) || DEFAULT_TOTAL));
    const ballColor = (n) => COLORS[(n - 1) % COLORS.length];

    // Entero aleatorio uniforme en [0, max) usando el generador criptográfico.
    function randomInt(max) {
        const buf = new Uint32Array(1);
        const limit = Math.floor(0x100000000 / max) * max;
        let x;
        do {
            crypto.getRandomValues(buf);
            x = buf[0];
        } while (x >= limit);
        return x % max;
    }

    function shuffle(arr) {
        for (let i = arr.length - 1; i > 0; i--) {
            const j = randomInt(i + 1);
            [arr[i], arr[j]] = [arr[j], arr[i]];
        }
        return arr;
    }

    function shade(hex, amt) {
        const v = parseInt(hex.slice(1), 16);
        const f = (c) => Math.max(0, Math.min(255, Math.round(c + c * amt)));
        const r = f(v >> 16), g = f((v >> 8) & 255), b = f(v & 255);
        return `rgb(${r},${g},${b})`;
    }

    // ---------- Estado ----------
    function loadState() {
        let musicVolume = DEFAULT_MUSIC_VOLUME;
        try {
            const s = JSON.parse(localStorage.getItem(STORAGE_KEY));
            if (s && Number.isFinite(s.musicVolume)) musicVolume = Math.max(0, Math.min(100, s.musicVolume));
            if (s && Number.isInteger(s.total) && Array.isArray(s.drawn)) {
                const total = clampTotal(s.total);
                const drawn = s.drawn.filter((n, i, a) => Number.isInteger(n) && n >= 1 && n <= total && a.indexOf(n) === i);
                return { total, drawn, muted: !!s.muted, musicVolume };
            }
        } catch (e) { /* estado corrupto: se empieza de cero */ }
        return { total: DEFAULT_TOTAL, drawn: [], muted: false, musicVolume };
    }

    let state = loadState();
    let busy = false;

    function saveState() {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    }

    function remainingNumbers() {
        const drawn = new Set(state.drawn);
        const out = [];
        for (let i = 1; i <= state.total; i++) if (!drawn.has(i)) out.push(i);
        return out;
    }

    // ---------- Sonido (sintetizado con Web Audio) ----------
    const Sound = {
        ctx: null,
        noiseBuf: null,
        master: null,
        lastClack: 0,

        init() {
            if (!this.ctx) {
                const AC = window.AudioContext || window.webkitAudioContext;
                if (!AC) return;
                this.ctx = new AC();
                const len = this.ctx.sampleRate;
                this.noiseBuf = this.ctx.createBuffer(1, len, this.ctx.sampleRate);
                const data = this.noiseBuf.getChannelData(0);
                for (let i = 0; i < len; i++) data[i] = Math.random() * 2 - 1;
                this.master = this.ctx.createGain();
                this.master.gain.value = 0.8;
                this.master.connect(this.ctx.destination);
            }
            if (this.ctx.state === 'suspended') this.ctx.resume();
        },

        ok() { return !!this.ctx && !state.muted; },

        noise(t, dur, vol, { type = 'bandpass', freq = 1200, q = 1 } = {}) {
            const c = this.ctx;
            const src = c.createBufferSource();
            src.buffer = this.noiseBuf;
            const filter = c.createBiquadFilter();
            filter.type = type;
            filter.frequency.value = freq;
            filter.Q.value = q;
            const g = c.createGain();
            g.gain.setValueAtTime(vol, t);
            g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
            src.connect(filter).connect(g).connect(this.master);
            src.start(t, Math.random() * 0.5);
            src.stop(t + dur + 0.05);
        },

        tone(freq, t, dur, vol, type = 'triangle') {
            const c = this.ctx;
            const osc = c.createOscillator();
            osc.type = type;
            osc.frequency.value = freq;
            const g = c.createGain();
            g.gain.setValueAtTime(0.0001, t);
            g.gain.linearRampToValueAtTime(vol, t + 0.01);
            g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
            osc.connect(g).connect(this.master);
            osc.start(t);
            osc.stop(t + dur + 0.05);
        },

        tick() {
            if (!this.ok()) return;
            this.tone(1700, this.ctx.currentTime, 0.04, 0.05, 'square');
        },

        clack(strength = 1) {
            if (!this.ok()) return;
            const t = this.ctx.currentTime;
            if (t - this.lastClack < 0.035) return;
            this.lastClack = t;
            this.noise(t, 0.05, 0.12 * strength, { freq: 2500 + Math.random() * 1800, q: 5 });
        },

        plop() {
            if (!this.ok()) return;
            const t = this.ctx.currentTime;
            this.tone(260, t, 0.15, 0.25, 'sine');
            this.noise(t, 0.08, 0.2, { freq: 900, q: 2 });
        },

        // Redoble de tambor en crescendo; devuelve la función para pararlo.
        startRoll() {
            if (!this.ctx) return () => {};
            const start = this.ctx.currentTime;
            const id = setInterval(() => {
                if (state.muted) return;
                const t = this.ctx.currentTime;
                const vol = Math.min(0.5, 0.06 + (t - start) * 0.06);
                this.noise(t, 0.06, vol, { freq: 1800, q: 0.8 });
                if (Math.random() < 0.5) this.noise(t + 0.02, 0.07, vol * 0.7, { type: 'lowpass', freq: 260, q: 1 });
            }, 42);
            return () => clearInterval(id);
        },

        crash() {
            if (!this.ok()) return;
            const t = this.ctx.currentTime;
            this.noise(t, 1.8, 0.45, { type: 'highpass', freq: 5000, q: 0.5 });
            this.noise(t, 0.35, 0.6, { type: 'lowpass', freq: 160, q: 1 });
        },

        fanfare() {
            if (!this.ok()) return;
            const t = this.ctx.currentTime + 0.05;
            [523.25, 659.25, 783.99].forEach((f, i) => {
                this.tone(f, t + i * 0.11, 0.35, 0.14, 'square');
                this.tone(f / 2, t + i * 0.11, 0.35, 0.1, 'triangle');
            });
            this.tone(1046.5, t + 0.33, 1.1, 0.16, 'square');
            this.tone(1318.5, t + 0.33, 1.1, 0.1, 'triangle');
            this.tone(523.25, t + 0.33, 1.1, 0.12, 'triangle');
        },

        ding() {
            if (!this.ok()) return;
            const t = this.ctx.currentTime;
            this.tone(1568, t, 0.6, 0.15, 'sine');
            this.tone(2093, t + 0.08, 0.8, 0.1, 'sine');
        },
    };

    const FAIR_PHRASES = [
        '¡Siempre toca, siempre toca! ¡Si no es un pito, es una pelota!',
        '¡Y el perrito piloto, que se lo lleva el más guapo de la feria!',
        '¡Ojo, que la muñeca chochona está más solicitada que el churrero a las seis de la mañana!',
        '¡Más vale bola en mano que ciento volando!',
        '¡Venga, señora, que su marido no se entera de que ha jugado!',
        '¡Aquí toca más que a la abuela en Navidad!',
        '¡El que no juega, que no llore luego en la caseta!',
        '¡Atención, que gira el bombo! ¡Agárrense los boletos, que vienen curvas!',
        '¡Tómbola, tómbola, que hoy toca hasta al que se despista!',
        '¡Que te toca el perrito piloto, y si no, el pito de regalo!',
        '¡Más nervios que un flan en la noria!',
        '¡La muñeca chochona baila sola esperando a su dueño!',
        '¡Esto va más rápido que los coches de choque!',
        '¡Y si no toca, no pasa nada, que hay churros con chocolate!',
        '¡Pasen y vean, que aquí no se llevan ni las moscas!',
        '¡Bola va, bola viene, la suerte para quien la tiene!',
        '¡Más suerte que el que encontró el euro en la tómbola!',
        '¡Echa la bola, Manolo, que la gente se impacienta!',
        '¡Que viene, que viene, más tensa que el último boleto de la Lotería de Navidad!',
        '¡Aquí regalamos ilusiones, que el perrito piloto está de oferta!',
        '¡Atención, que esto se pone más emocionante que la final de la Copa del Rey!',
        '¡Uy, uy, uy, que esta tiene pinta de premio gordo!',
        '¡La suerte está echada, la panera preparada y la familia revolucionada!',
        '¡Que me la quitan, que me la quitan, que esta panera está exquisita!',
        '¡La suerte gira, la panera espera y aquí se está poniendo la cosa muy seria!',
        '¡Que ruede la bolita y que Dios reparta el embutido!',
        '¡La bolita, la bolita, que a unos les da alegría y a otros se la quita!',
        '¡Atención, atención! ¡Que viene otra bolita cargadita de emoción!',
        '¡Remuevo, remuevo y al que no le toque, que se compre un huevo!',
        '¡Venga, señora, venga, caballero, que aquí se gana sin gastar dinero!',
        '¡Al rico salchichón, que levante la mano quien tenga un buen cartón!',
        '¡Que viene, que va, que la suerte no sabemos dónde caerá!',
        '¡Venga, venga, cartoncito, que te falta un numerito!',
        '¡Una bolita por aquí, otra bolita por allá, y alguno sin marcar na de na!',
        '¡Suerte, salero y alegría, que no se regala una panera todos los días!',
        '¡Que salga la bolita premiada, que tengo a la familia desesperada!',
        '¡Hoy no tenemos muñeca Chochona, pero tenemos una panera que impresiona!',
        '¡Atención, señoras y señores! ¡La muñeca Chochona no ha venido porque está de vacaciones!',
        '¡Aquí no hay enchufe, ni primo, ni hermano, que la suerte la tengo yo en la mano!',
        '¡La última moda, la última novedad, una panera gratis por Navidad!',
        '¡Venga, señores, menos lamentos, que la panera está llena de alimentos!',
        '¡Al rico chorizo, al rico turrón, que nadie me pierda de vista el cartón!',
        '¡Al rico premio, al rico regalo, que aquí hasta el más tacaño sale ganando!'

    ];
    let lastPhrase = -1;

    function showFairPhrase() {
        let i = randomInt(FAIR_PHRASES.length);
        if (i === lastPhrase) i = (i + 1) % FAIR_PHRASES.length;
        lastPhrase = i;
        const el = els.fairPhrase;
        el.textContent = FAIR_PHRASES[i];
        el.classList.remove('flash');
        void el.offsetWidth;
        el.classList.add('flash');
        els.sign.classList.add('show-phrase');
    }

    function hideFairPhrase() {
        els.sign.classList.remove('show-phrase');
    }

    // ---------- Música de fondo ----------
    const Music = {
        duck: 1,
        duckTarget: 1,
        lastVolume: DEFAULT_MUSIC_VOLUME,
        started: false,
        userPaused: false,
        seeking: false,

        apply() {
            const v = (state.musicVolume / 100) * this.duck;
            els.music.volume = Math.max(0, Math.min(1, v * v));
            els.musicVolume.value = state.musicVolume;
            const row = els.btnMusic.parentElement;
            row.classList.toggle('muted', state.musicVolume === 0);
            row.classList.toggle('playing', !els.music.paused && state.musicVolume > 0);
            els.btnMusicPlay.textContent = els.music.paused ? '▶️' : '⏸️';
        },

        fmt(s) {
            if (!Number.isFinite(s) || s < 0) s = 0;
            const m = Math.floor(s / 60);
            return `${m}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
        },

        updateTimeline() {
            const dur = els.music.duration;
            const known = Number.isFinite(dur) && dur > 0;
            els.musicSeek.max = known ? dur : 0;
            els.musicSeek.disabled = !known;
            if (!this.seeking) els.musicSeek.value = els.music.currentTime;
            const shown = this.seeking ? Number(els.musicSeek.value) : els.music.currentTime;
            els.musicTime.textContent = `${this.fmt(shown)} / ${this.fmt(known ? dur : 0)}`;
        },

        seek(t) {
            const dur = els.music.duration;
            if (!Number.isFinite(dur)) return;
            els.music.currentTime = Math.max(0, Math.min(dur, t));
            this.updateTimeline();
        },

        togglePlay() {
            if (els.music.paused) {
                this.userPaused = false;
                els.music.play().catch(() => {});
            } else {
                this.userPaused = true;
                els.music.pause();
            }
        },

        // Los navegadores bloquean el autoplay con sonido hasta la primera interacción.
        start() {
            this.apply();
            const p = els.music.play();
            if (p && p.catch) {
                p.then(() => { this.started = true; this.apply(); }).catch(() => {
                    const resume = (e) => {
                        ['pointerdown', 'keydown', 'touchstart'].forEach((ev) => document.removeEventListener(ev, resume, true));
                        // Si el primer clic es en play/pausa, ese botón decide qué hacer.
                        if (this.userPaused || (e && e.target === els.btnMusicPlay)) return;
                        els.music.play().then(() => { this.started = true; this.apply(); }).catch(() => {});
                    };
                    ['pointerdown', 'keydown', 'touchstart'].forEach((ev) => document.addEventListener(ev, resume, true));
                });
            }
        },

        setVolume(v) {
            state.musicVolume = Math.max(0, Math.min(100, Math.round(v)));
            if (state.musicVolume > 0) this.lastVolume = state.musicVolume;
            saveState();
            if (state.musicVolume > 0 && els.music.paused && !this.userPaused) els.music.play().catch(() => {});
            this.apply();
        },

        toggle() {
            this.setVolume(state.musicVolume > 0 ? 0 : (this.lastVolume || DEFAULT_MUSIC_VOLUME));
        },

        // Baja la música durante el giro y la revelación para que se oiga la tensión.
        setDuck(target) {
            this.duckTarget = target;
            clearInterval(this.fadeTimer);
            this.fadeTimer = setInterval(() => {
                this.duck += (this.duckTarget - this.duck) * 0.15;
                if (Math.abs(this.duckTarget - this.duck) < 0.01) {
                    this.duck = this.duckTarget;
                    clearInterval(this.fadeTimer);
                }
                this.apply();
            }, 40);
        },
    };

    // ---------- Decoración: guirnalda y bombillas del letrero ----------
    function buildGarland() {
        const w = window.innerWidth;
        const spacing = 38;
        const seg = 8;
        const sag = 16;
        const count = Math.ceil(w / spacing) + 1;
        const colors = ['#ff3b3b', '#ffd23f', '#2ecc71', '#1e90ff', '#ff5fa8'];
        const yAt = (i) => 6 + Math.sin(Math.PI * (i % seg) / seg) * sag;

        let d = `M0 ${yAt(0) - 6}`;
        for (let i = 0; i < count; i += seg) {
            const x0 = i * spacing;
            const x1 = (i + seg) * spacing;
            d += ` Q${(x0 + x1) / 2} ${sag * 2 + 4} ${x1} 0`;
        }
        let html = `<svg preserveAspectRatio="none"><path d="${d}" stroke="#222" stroke-width="2" fill="none"/></svg>`;
        for (let i = 0; i < count; i++) {
            html += `<span class="bulb" style="left:${i * spacing}px;top:${yAt(i)}px;--b:${colors[i % colors.length]}"></span>`;
        }
        els.garland.innerHTML = html;
    }

    function buildSignBulbs() {
        const pts = [];
        const across = 14;
        const down = 3;
        for (let i = 0; i <= across; i++) {
            pts.push([i / across * 100, 0], [i / across * 100, 100]);
        }
        for (let j = 1; j < down + 1; j++) {
            pts.push([0, j / (down + 1) * 100], [100, j / (down + 1) * 100]);
        }
        els.signBulbs.innerHTML = pts.map(([x, y]) => `<i style="left:${x}%;top:${y}%"></i>`).join('');
    }

    // ---------- Casillero ----------
    const cellOf = (n) => els.board.querySelector(`.cell[data-n="${n}"]`);

    function buildBoard() {
        const drawn = new Set(state.drawn);
        const frag = document.createDocumentFragment();
        for (let n = 1; n <= state.total; n++) {
            const c = document.createElement('div');
            c.className = 'cell' + (drawn.has(n) ? ' marked' : '');
            c.dataset.n = n;
            c.style.setProperty('--c', ballColor(n));
            c.style.setProperty('--tilt', `${((n * 37) % 5 - 2) * 0.7}deg`);
            c.innerHTML = `<span class="num">${n}</span>`;
            frag.appendChild(c);
        }
        els.board.innerHTML = '';
        els.board.appendChild(frag);
        layoutBoard();
    }

    // Elige el número de columnas que maximiza el tamaño de casilla en el hueco disponible.
    function layoutBoard() {
        const W = els.boardWrap.clientWidth;
        const H = els.boardWrap.clientHeight;
        if (!W || !H) return;
        const N = state.total;
        const gapRatio = 0.12;
        let best = { size: 0, cols: 1 };
        for (let cols = 1; cols <= N; cols++) {
            const rows = Math.ceil(N / cols);
            const s = Math.min(W / (cols + (cols - 1) * gapRatio), H / (rows + (rows - 1) * gapRatio));
            if (s > best.size) best = { size: s, cols };
        }
        const size = Math.floor(Math.min(best.size, 130));
        const gap = Math.max(2, Math.floor(size * gapRatio));
        els.board.style.gridTemplateColumns = `repeat(${best.cols}, ${size}px)`;
        els.board.style.gap = `${gap}px`;
        els.board.style.setProperty('--cell', `${size}px`);
    }

    function renderHistory() {
        const last = state.drawn.slice(-12).reverse();
        els.history.innerHTML = last.length
            ? last.map((n, i) => `<div class="mini-ball${i === 0 ? ' latest' : ''}" style="--c:${ballColor(n)}"><span>${n}</span></div>`).join('')
            : '<span class="history-empty">Aún no ha salido ninguna bola… ¡pasen y vean!</span>';
    }

    function updateUI() {
        const left = state.total - state.drawn.length;
        els.count.textContent = state.drawn.length;
        els.total.textContent = state.total;
        els.btnDraw.disabled = busy || left === 0;
        els.btnUndo.disabled = busy || state.drawn.length === 0;
        els.btnConfig.disabled = busy;
        if (!busy) els.btnDraw.textContent = left ? '🎰 ¡TIRAR!' : '🏁 ¡COMPLETA!';
        els.btnSound.textContent = state.muted ? '🔇' : '🔊';
        renderHistory();
    }

    // Ilumina casillas al azar mientras gira el bombo, cada vez más despacio.
    function startScan(numbers, slowDownMs) {
        const cells = numbers.map(cellOf).filter(Boolean);
        let current = null;
        let timer = null;
        let stopped = false;
        const t0 = performance.now();
        const step = () => {
            if (stopped) return;
            if (current) current.classList.remove('scan');
            current = cells[randomInt(cells.length)];
            current.classList.add('scan');
            Sound.tick();
            const p = Math.min(1, (performance.now() - t0) / slowDownMs);
            timer = setTimeout(step, 55 + p * p * 320);
        };
        if (cells.length) step();
        return () => {
            stopped = true;
            clearTimeout(timer);
            if (current) current.classList.remove('scan');
        };
    }

    // ---------- Bombo (canvas con físicas) ----------
    const CW = 520;
    const CH = 640;
    const D = { cx: 260, cy: 250, R: 180, br: 15 };
    const EXIT = {
        x0: D.cx, y0: D.cy + D.R - D.br - 8,
        x1: D.cx, y1: D.cy + D.R + 36,
        x2: D.cx + 202, y2: D.cy + D.R + 124,
    };
    const ctx = els.canvas.getContext('2d');
    const drum = { angle: 0, omega: IDLE_OMEGA, target: IDLE_OMEGA, balls: [], exiting: null };

    function resizeCanvas() {
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        els.canvas.width = CW * dpr;
        els.canvas.height = CH * dpr;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function newBall(n) {
        const a = Math.random() * TAU;
        const r = Math.random() * (D.R - D.br * 3);
        return {
            n,
            x: D.cx + Math.cos(a) * r,
            y: D.cy + Math.sin(a) * r * 0.5 + D.R * 0.3,
            vx: (Math.random() - 0.5) * 200,
            vy: 0,
            rot: Math.random() * TAU,
        };
    }

    function syncDrumBalls() {
        const rem = remainingNumbers();
        const remSet = new Set(rem);
        drum.balls = drum.balls.filter((b) => remSet.has(b.n));
        const have = new Set(drum.balls.map((b) => b.n));
        const missing = shuffle(rem.filter((n) => !have.has(n)));
        const target = Math.min(MAX_VISIBLE_BALLS, rem.length);
        while (drum.balls.length < target && missing.length) drum.balls.push(newBall(missing.pop()));
        if (drum.balls.length > target) drum.balls.length = target;
    }

    // Se retira una bola al azar (no la ganadora) para no delatar el número; syncDrumBalls corrige después.
    function takeBallFromDrum() {
        if (!drum.balls.length) return;
        drum.balls.splice(randomInt(drum.balls.length), 1);
    }

    function physics(dt) {
        const { cx, cy, R, br } = D;
        const balls = drum.balls;
        // El arrastre de la pared se limita para que las bolas no queden pegadas al aro por centrifugación.
        const wallV = Math.min(drum.omega, 2.6) * R;
        const lim = R - br - 7;
        const chaos = drum.omega > 4;

        for (const b of balls) {
            b.vy += 1400 * dt;
            if (chaos) {
                b.vx += (Math.random() - 0.5) * 90;
                b.vy += (Math.random() - 0.5) * 90;
                // Chorro de aire en la parte baja del bombo: hace que las bolas salten y se mezclen.
                if (b.y > cy + R * 0.25 && Math.random() < 0.06) {
                    b.vy -= 700 + Math.random() * 900;
                    b.vx += (Math.random() - 0.5) * 900;
                }
            }
            const sp = Math.hypot(b.vx, b.vy);
            if (sp > 2200) { b.vx *= 2200 / sp; b.vy *= 2200 / sp; }
            b.x += b.vx * dt;
            b.y += b.vy * dt;
            b.rot += (b.vx * dt) / br;
        }

        const min = br * 2;
        for (let i = 0; i < balls.length; i++) {
            const a = balls[i];
            for (let j = i + 1; j < balls.length; j++) {
                const b = balls[j];
                const dx = b.x - a.x;
                const dy = b.y - a.y;
                const d2 = dx * dx + dy * dy;
                if (d2 >= min * min || d2 === 0) continue;
                const d = Math.sqrt(d2);
                const nx = dx / d, ny = dy / d;
                const push = (min - d) / 2;
                a.x -= nx * push; a.y -= ny * push;
                b.x += nx * push; b.y += ny * push;
                const rv = (b.vx - a.vx) * nx + (b.vy - a.vy) * ny;
                if (rv < 0) {
                    const imp = -(1.6 * rv) / 2;
                    a.vx -= imp * nx; a.vy -= imp * ny;
                    b.vx += imp * nx; b.vy += imp * ny;
                    if (rv < -500) Sound.clack(Math.min(1, -rv / 1500) * 0.6);
                }
            }
        }

        for (const b of balls) {
            const dx = b.x - cx;
            const dy = b.y - cy;
            const d = Math.hypot(dx, dy);
            if (d <= lim) continue;
            const nx = dx / d, ny = dy / d;
            b.x = cx + nx * lim;
            b.y = cy + ny * lim;
            const vn = b.vx * nx + b.vy * ny;
            if (vn > 0) {
                b.vx -= 1.55 * vn * nx;
                b.vy -= 1.55 * vn * ny;
                if (vn > 300) Sound.clack(Math.min(1, vn / 1200));
            }
            // La pared del bombo arrastra las bolas en el sentido de giro.
            const tx = -ny, ty = nx;
            const vt = b.vx * tx + b.vy * ty;
            const dv = (wallV - vt) * 0.12;
            b.vx += dv * tx;
            b.vy += dv * ty;
        }
    }

    // n === null dibuja la bola "misteriosa" (dorada y con ?) para no revelar el número antes de tiempo.
    function drawBall(x, y, r, n, rot) {
        const c = n === null ? MYSTERY_COLOR : ballColor(n);
        const g = ctx.createRadialGradient(x - r * 0.35, y - r * 0.4, r * 0.1, x, y, r);
        g.addColorStop(0, '#fff');
        g.addColorStop(0.28, c);
        g.addColorStop(1, shade(c, -0.55));
        ctx.beginPath();
        ctx.arc(x, y, r, 0, TAU);
        ctx.fillStyle = g;
        ctx.fill();

        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(rot);
        ctx.beginPath();
        ctx.arc(0, 0, r * 0.56, 0, TAU);
        ctx.fillStyle = '#fff';
        ctx.fill();
        ctx.fillStyle = '#222';
        ctx.font = `${r * (n > 99 ? 0.48 : 0.64)}px "Lilita One", "Trebuchet MS", sans-serif`;
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(n === null ? '?' : n, 0, r * 0.05);
        ctx.restore();
    }

    function drawMesh(angle, color, width) {
        const { cx, cy, R } = D;
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(angle);
        ctx.strokeStyle = color;
        ctx.lineWidth = width;
        ctx.beginPath();
        for (let i = 0; i < 12; i++) {
            const a = (i / 12) * TAU;
            ctx.moveTo(Math.cos(a) * 24, Math.sin(a) * 24);
            ctx.lineTo(Math.cos(a) * R, Math.sin(a) * R);
        }
        ctx.stroke();
        for (const k of [0.38, 0.7]) {
            ctx.beginPath();
            ctx.arc(0, 0, R * k, 0, TAU);
            ctx.stroke();
        }
        ctx.restore();
    }

    function drawStand() {
        const { cx, cy } = D;
        const floorY = CH - 34;

        ctx.lineCap = 'round';
        for (const side of [-1, 1]) {
            ctx.strokeStyle = '#5a0a10';
            ctx.lineWidth = 22;
            ctx.beginPath();
            ctx.moveTo(cx, cy);
            ctx.lineTo(cx + side * 172, floorY);
            ctx.stroke();
            ctx.strokeStyle = '#c1121f';
            ctx.lineWidth = 14;
            ctx.stroke();
        }
        ctx.strokeStyle = '#c9a227';
        ctx.lineWidth = 8;
        ctx.beginPath();
        ctx.moveTo(cx - 120, floorY - 90);
        ctx.lineTo(cx + 120, floorY - 90);
        ctx.stroke();

        // Peana con rayas de feria
        const bx = cx - 225, bw = 450, by = floorY - 6, bh = 36;
        ctx.save();
        ctx.beginPath();
        ctx.roundRect(bx, by, bw, bh, 10);
        ctx.clip();
        for (let x = bx - bh; x < bx + bw; x += 28) {
            ctx.fillStyle = ((x - bx) / 28) % 2 === 0 ? '#e0182d' : '#fff3dc';
            ctx.beginPath();
            ctx.moveTo(x, by + bh);
            ctx.lineTo(x + 14, by);
            ctx.lineTo(x + 28, by);
            ctx.lineTo(x + 14, by + bh);
            ctx.fill();
        }
        ctx.restore();
        ctx.strokeStyle = '#ffd23f';
        ctx.lineWidth = 4;
        ctx.beginPath();
        ctx.roundRect(bx, by, bw, bh, 10);
        ctx.stroke();

        // Placa
        ctx.fillStyle = '#3a1205';
        ctx.strokeStyle = '#ffd23f';
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.roundRect(cx - 120, by + 5, 240, 26, 8);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = '#ffd23f';
        ctx.font = '17px "Bungee", "Lilita One", sans-serif';
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText('BOMBO DE LA SUERTE', cx, by + 19);
    }

    function drawChute() {
        const { br } = D;
        const { x0, x1, y1, x2, y2 } = EXIT;
        const tubeTop = D.cy + D.R - 14;

        // Tubo de salida de cristal
        ctx.fillStyle = 'rgba(255,255,255,0.14)';
        ctx.fillRect(x0 - br - 4, tubeTop, (br + 4) * 2, y1 - tubeTop);
        ctx.strokeStyle = '#ffd23f';
        ctx.lineWidth = 4;
        ctx.beginPath();
        ctx.moveTo(x0 - br - 4, tubeTop); ctx.lineTo(x0 - br - 4, y1 + br);
        ctx.moveTo(x0 + br + 4, tubeTop); ctx.lineTo(x0 + br + 4, y1 - br + 6);
        ctx.stroke();

        // Rampa
        const dx = x2 - x1, dy = y2 - y1;
        const len = Math.hypot(dx, dy);
        const nx = -dy / len, ny = dx / len;
        const off = br + 4;
        ctx.strokeStyle = '#c9a227';
        ctx.lineWidth = 7;
        ctx.beginPath();
        ctx.moveTo(x1 - br - 4, y1 + off);
        ctx.lineTo(x2 + nx * off, y2 + ny * off);
        ctx.stroke();
        ctx.strokeStyle = 'rgba(255,210,63,0.45)';
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.moveTo(x1 + br + 4, y1 - off + 10);
        ctx.lineTo(x2 - nx * off, y2 - ny * off);
        ctx.stroke();
    }

    function drawTray() {
        const { x2, y2 } = EXIT;
        const r = D.br + 9;
        ctx.beginPath();
        ctx.arc(x2, y2 + 2, r, 0.1, Math.PI - 0.1);
        ctx.fillStyle = '#c1121f';
        ctx.fill();
        ctx.lineWidth = 5;
        ctx.strokeStyle = '#ffd23f';
        ctx.stroke();
    }

    function drawScene(now) {
        const { cx, cy, R } = D;
        ctx.clearRect(0, 0, CW, CH);
        const spinning = drum.omega > 2;

        const glow = ctx.createRadialGradient(cx, cy, R * 0.5, cx, cy, R * 1.4);
        glow.addColorStop(0, spinning ? 'rgba(255,210,63,0.4)' : 'rgba(255,210,63,0.18)');
        glow.addColorStop(1, 'rgba(255,210,63,0)');
        ctx.fillStyle = glow;
        ctx.fillRect(0, 0, CW, CH);

        drawStand();

        ctx.beginPath();
        ctx.arc(cx, cy, R, 0, TAU);
        const back = ctx.createRadialGradient(cx - R * 0.3, cy - R * 0.4, R * 0.1, cx, cy, R);
        back.addColorStop(0, 'rgba(255,255,255,0.2)');
        back.addColorStop(1, 'rgba(40,10,60,0.6)');
        ctx.fillStyle = back;
        ctx.fill();

        // Malla trasera girando al revés: da sensación de jaula con volumen.
        drawMesh(-drum.angle * 0.8, 'rgba(201,162,39,0.28)', 1.5);

        for (const b of drum.balls) drawBall(b.x, b.y, D.br, b.n, b.rot);

        drawMesh(drum.angle, 'rgba(255,220,110,0.85)', 2.4);

        // Aro exterior
        const rim = ctx.createLinearGradient(cx - R, cy - R, cx + R, cy + R);
        rim.addColorStop(0, '#fff1a8');
        rim.addColorStop(0.5, '#d4a017');
        rim.addColorStop(1, '#8a5a00');
        ctx.strokeStyle = rim;
        ctx.lineWidth = 14;
        ctx.beginPath();
        ctx.arc(cx, cy, R, 0, TAU);
        ctx.stroke();

        // Bombillas del aro
        const bulbs = 20;
        const phase = Math.floor(now / (spinning ? 70 : 280));
        for (let i = 0; i < bulbs; i++) {
            const a = drum.angle + (i / bulbs) * TAU;
            const x = cx + Math.cos(a) * R;
            const y = cy + Math.sin(a) * R;
            const on = (i + phase) % 2 === 0;
            const col = i % 2 ? '#ff4d4d' : '#fff2a8';
            ctx.beginPath();
            ctx.arc(x, y, 5.5, 0, TAU);
            ctx.fillStyle = on ? col : 'rgba(80,40,20,0.9)';
            ctx.shadowColor = col;
            ctx.shadowBlur = on ? 16 : 0;
            ctx.fill();
        }
        ctx.shadowBlur = 0;

        // Eje y manivela
        const hub = ctx.createRadialGradient(cx - 6, cy - 6, 2, cx, cy, 24);
        hub.addColorStop(0, '#fff6c2');
        hub.addColorStop(1, '#a36a00');
        ctx.fillStyle = hub;
        ctx.beginPath();
        ctx.arc(cx, cy, 22, 0, TAU);
        ctx.fill();
        const kx = cx + Math.cos(drum.angle) * 74;
        const ky = cy + Math.sin(drum.angle) * 74;
        ctx.strokeStyle = '#7a4a00';
        ctx.lineWidth = 11;
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.lineTo(kx, ky);
        ctx.stroke();
        ctx.fillStyle = '#e0182d';
        ctx.strokeStyle = '#ffd23f';
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.arc(kx, ky, 12, 0, TAU);
        ctx.fill();
        ctx.stroke();

        drawChute();
        const e = drum.exiting;
        if (e) drawBall(e.x, e.y, D.br, null, e.rot);
        drawTray();
    }

    function animateExit(n) {
        return new Promise((resolve) => {
            drum.exiting = { n, t0: performance.now(), dur: 1500, x: EXIT.x0, y: EXIT.y0, rot: 0, resolve, plop1: false, done: false };
        });
    }

    function updateExit(now) {
        const e = drum.exiting;
        if (!e || e.done) return;
        const t = Math.min(1, (now - e.t0) / e.dur);
        if (t < 0.22) {
            e.y = lerp(EXIT.y0, EXIT.y1, easeIn(t / 0.22));
        } else if (t < 0.85) {
            if (!e.plop1) { e.plop1 = true; Sound.plop(); }
            const k = easeIn((t - 0.22) / 0.63);
            e.x = lerp(EXIT.x1, EXIT.x2, k);
            e.y = lerp(EXIT.y1, EXIT.y2, k);
            e.rot = (k * Math.hypot(EXIT.x2 - EXIT.x1, EXIT.y2 - EXIT.y1)) / D.br;
        } else {
            const k = (t - 0.85) / 0.15;
            e.x = EXIT.x2;
            e.y = EXIT.y2 - Math.abs(Math.sin(k * Math.PI * 2)) * 14 * (1 - k);
        }
        if (t >= 1) {
            e.done = true;
            Sound.plop();
            e.resolve();
        }
    }

    let lastFrame = performance.now();
    function frame(now) {
        const dt = Math.min(0.033, (now - lastFrame) / 1000);
        lastFrame = now;
        const rate = drum.target > drum.omega ? 1.1 : 1.6;
        drum.omega += (drum.target - drum.omega) * Math.min(1, dt * rate);
        drum.angle += drum.omega * dt;
        const steps = 3;
        for (let i = 0; i < steps; i++) physics(dt / steps);
        updateExit(now);
        drawScene(now);
        requestAnimationFrame(frame);
    }

    // Posición en pantalla de la bandeja de salida (canvas con object-fit: contain).
    function trayScreenPoint() {
        const rect = els.canvas.getBoundingClientRect();
        const scale = Math.min(rect.width / CW, rect.height / CH);
        const ox = rect.left + (rect.width - CW * scale) / 2;
        const oy = rect.top + (rect.height - CH * scale) / 2;
        return { x: ox + EXIT.x2 * scale, y: oy + EXIT.y2 * scale, r: D.br * scale };
    }

    // ---------- Efectos ----------
    function confettiBurst() {
        const colors = [...COLORS, '#ffffff', '#ffd23f'];
        const big = Math.max(window.innerWidth, window.innerHeight);
        for (let i = 0; i < 140; i++) {
            const p = document.createElement('i');
            p.style.background = colors[i % colors.length];
            els.confetti.appendChild(p);
            const a = Math.random() * TAU;
            const dist = 150 + Math.random() * big * 0.6;
            const x = Math.cos(a) * dist;
            const y = Math.sin(a) * dist + 250;
            const anim = p.animate([
                { transform: 'translate(-50%,-50%) rotate(0deg) scale(1)', opacity: 1 },
                { transform: `translate(${x}px,${y}px) rotate(${Math.random() * 1440}deg) scale(.5)`, opacity: 0 },
            ], { duration: 1600 + Math.random() * 1400, easing: 'cubic-bezier(.1,.7,.3,1)' });
            anim.onfinish = () => p.remove();
        }
    }

    function cheerMascots() {
        document.querySelectorAll('.mascot').forEach((m) => {
            m.classList.remove('cheer');
            void m.offsetWidth;
            m.classList.add('cheer');
            setTimeout(() => m.classList.remove('cheer'), 1900);
        });
    }

    let toastTimer = null;
    function toast(msg) {
        els.toast.textContent = msg;
        els.toast.classList.add('show');
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => els.toast.classList.remove('show'), 3200);
    }

    // ---------- Secuencia de tirada ----------
    async function revealBall(n, stopTension) {
        const bb = els.bigBall;
        bb.getAnimations().forEach((a) => a.cancel());
        bb.style.setProperty('--c', MYSTERY_COLOR);
        bb.classList.remove('popped', 'suspense');
        els.bigNum.textContent = '?';
        els.reveal.classList.remove('popped');
        els.revealText.textContent = '¡Y el número es…!';

        const from = trayScreenPoint();
        drum.exiting = null;
        bb.classList.add('visible');
        els.reveal.classList.add('show');

        const size = bb.offsetWidth;
        const cx = window.innerWidth / 2;
        const cy = window.innerHeight / 2;
        bb.style.left = `${cx - size / 2}px`;
        bb.style.top = `${cy - size / 2}px`;

        await bb.animate([
            { transform: `translate(${from.x - cx}px, ${from.y - cy}px) scale(${(from.r * 2) / size})` },
            { transform: 'translate(0, 0) scale(1.08)', offset: 0.8 },
            { transform: 'translate(0, 0) scale(1)' },
        ], { duration: 850, easing: 'cubic-bezier(.2,.8,.3,1)', fill: 'forwards' }).finished;

        bb.classList.add('suspense');
        await wait(1600);

        stopTension();
        hideFairPhrase();
        bb.classList.remove('suspense');
        els.bigNum.textContent = n;
        bb.style.setProperty('--c', ballColor(n));
        bb.classList.add('popped');
        els.reveal.classList.add('popped');
        els.revealText.textContent = `¡EL ${n}!`;
        Sound.crash();
        Sound.fanfare();
        confettiBurst();
        cheerMascots();

        await wait(2400);

        const cell = cellOf(n);
        const r = cell.getBoundingClientRect();
        els.reveal.classList.remove('show');
        await bb.animate([
            { transform: 'translate(0, 0) scale(1)' },
            { transform: `translate(${r.left + r.width / 2 - cx}px, ${r.top + r.height / 2 - cy}px) scale(${(r.width * 0.9) / size}) rotate(360deg)` },
        ], { duration: 800, easing: 'cubic-bezier(.55,0,.7,.2)', fill: 'forwards' }).finished;

        bb.classList.remove('visible', 'popped');
        bb.getAnimations().forEach((a) => a.cancel());
    }

    async function drawNumber() {
        if (busy) return;
        const rem = remainingNumbers();
        if (!rem.length) {
            toast('🏁 ¡Ya han salido todas las bolas!');
            return;
        }
        busy = true;
        updateUI();
        Sound.init();
        showFairPhrase();

        const n = rem[randomInt(rem.length)];
        const spinMs = 3600 + randomInt(1800);

        document.body.classList.add('spinning');
        Music.setDuck(0.3);
        els.btnDraw.textContent = '🌀 GIRANDO…';
        drum.target = SPIN_OMEGA;
        const stopRoll = Sound.startRoll();
        const stopScan = startScan(rem, spinMs);

        try {
            await wait(spinMs);
            drum.target = IDLE_OMEGA;
            els.btnDraw.textContent = '🥁 FRENANDO…';
            await wait(1000);
            document.body.classList.remove('spinning');

            els.btnDraw.textContent = '🎱 ¡SALE BOLA!';
            takeBallFromDrum();
            await animateExit(n);

            await revealBall(n, () => { stopRoll(); stopScan(); });

            state.drawn.push(n);
            saveState();
            const cell = cellOf(n);
            cell.classList.add('marked', 'just-marked');
            setTimeout(() => cell.classList.remove('just-marked'), 1200);
            Sound.ding();
            syncDrumBalls();
        } finally {
            hideFairPhrase();
            Music.setDuck(1);
            stopRoll();
            stopScan();
            document.body.classList.remove('spinning');
            drum.target = IDLE_OMEGA;
            busy = false;
            updateUI();
        }

        if (!remainingNumbers().length) {
            setTimeout(() => {
                toast('🏁 ¡Tómbola completa! Han salido todas las bolas');
                Sound.fanfare();
                confettiBurst();
            }, 900);
        }
    }

    function undoLast() {
        if (busy || !state.drawn.length) return;
        const n = state.drawn[state.drawn.length - 1];
        if (!confirm(`¿Devolver la bola ${n} al bombo?`)) return;
        state.drawn.pop();
        saveState();
        const cell = cellOf(n);
        if (cell) cell.classList.remove('marked');
        syncDrumBalls();
        updateUI();
        toast(`La bola ${n} vuelve al bombo`);
    }

    // ---------- Configuración ----------
    function openConfig() {
        if (busy) return;
        els.cfgTotal.value = state.total;
        els.modal.classList.add('open');
        els.cfgTotal.focus();
        els.cfgTotal.select();
    }

    function closeConfig() {
        els.modal.classList.remove('open');
    }

    function applyConfig() {
        const total = clampTotal(els.cfgTotal.value);
        if (state.drawn.length && !confirm('Se empezará una tómbola nueva y se borrarán las bolas que ya han salido. ¿Continuar?')) return;
        state.total = total;
        state.drawn = [];
        saveState();
        drum.balls = [];
        buildBoard();
        syncDrumBalls();
        updateUI();
        closeConfig();
        toast(`🎪 Nueva tómbola con ${total} números`);
    }

    // ---------- Eventos ----------
    els.btnDraw.addEventListener('click', drawNumber);
    els.btnUndo.addEventListener('click', undoLast);
    els.btnConfig.addEventListener('click', openConfig);
    els.cfgCancel.addEventListener('click', closeConfig);
    els.cfgApply.addEventListener('click', applyConfig);
    els.modal.addEventListener('click', (e) => { if (e.target === els.modal) closeConfig(); });
    document.querySelectorAll('.quick-picks button').forEach((b) => {
        b.addEventListener('click', () => { els.cfgTotal.value = b.dataset.total; });
    });
    els.cfgTotal.addEventListener('keydown', (e) => { if (e.key === 'Enter') applyConfig(); });

    els.btnSound.addEventListener('click', () => {
        state.muted = !state.muted;
        saveState();
        Sound.init();
        updateUI();
    });

    els.btnFullscreen.addEventListener('click', () => {
        if (document.fullscreenElement) document.exitFullscreen();
        else document.documentElement.requestFullscreen?.();
    });

    els.musicVolume.addEventListener('input', () => Music.setVolume(Number(els.musicVolume.value)));
    els.musicVolume.addEventListener('keydown', (e) => e.stopPropagation());
    els.btnMusic.addEventListener('click', (e) => { e.preventDefault(); Music.toggle(); });
    els.music.addEventListener('play', () => Music.apply());
    els.music.addEventListener('pause', () => Music.apply());
    ['loadedmetadata', 'durationchange', 'timeupdate', 'seeked'].forEach((ev) => els.music.addEventListener(ev, () => Music.updateTimeline()));
    els.btnMusicPlay.addEventListener('click', () => Music.togglePlay());
    els.musicSeek.addEventListener('input', () => { Music.seeking = true; Music.updateTimeline(); });
    els.musicSeek.addEventListener('change', () => { Music.seeking = false; Music.seek(Number(els.musicSeek.value)); });
    // Flechas sobre la línea de tiempo: saltos de 5 s sin disparar la tirada.
    els.musicSeek.addEventListener('keydown', (e) => {
        e.stopPropagation();
        if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
            e.preventDefault();
            Music.seek(els.music.currentTime + (e.key === 'ArrowRight' ? 5 : -5));
        }
    });

    document.addEventListener('keydown', (e) => {
        if (els.modal.classList.contains('open')) {
            if (e.key === 'Escape') closeConfig();
            return;
        }
        if (e.code === 'Space' || e.key === 'Enter') {
            e.preventDefault();
            drawNumber();
        }
    });

    let resizeTimer = null;
    window.addEventListener('resize', () => {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(() => { buildGarland(); resizeCanvas(); }, 150);
    });
    new ResizeObserver(layoutBoard).observe(els.boardWrap);

    // ---------- Inicio ----------
    buildGarland();
    buildSignBulbs();
    resizeCanvas();
    buildBoard();
    syncDrumBalls();
    updateUI();
    Music.start();
    requestAnimationFrame(frame);
    if (document.fonts) document.fonts.ready.then(layoutBoard);
})();
