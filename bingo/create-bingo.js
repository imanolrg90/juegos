document.addEventListener('DOMContentLoaded', () => {
    const dialog = document.getElementById('createBingoDialog');
    const form = document.getElementById('createBingoForm');
    const nameInput = document.getElementById('bingoListName');
    const songsInput = document.getElementById('bingoSongInput');
    const submit = document.getElementById('startCreateBingo');
    const errorNotice = document.getElementById('creationError');
    const progressSection = document.getElementById('creationProgress');
    const summary = document.getElementById('creationSummary');
    const current = document.getElementById('creationCurrent');
    const totalProgress = document.getElementById('creationTotalProgress');
    const songProgress = document.getElementById('creationSongProgress');
    const log = document.getElementById('creationLog');
    let timer;
    let fetching = false;
    let starting = false;
    let job = null;
    let submitError = '';

    function updateControls() {
        const busy = starting || job?.status === 'running';
        submit.disabled = busy || fetching;
        [nameInput, songsInput].forEach(element => { element.disabled = busy; });
    }

    async function request(options) {
        const response = await fetch('/api/bingo/creation', { cache: 'no-store', ...options });
        if (!response.headers.get('content-type')?.includes('application/json')) {
            throw new Error('Esta utilidad necesita el servidor Python (python app.py); no funciona abriendo el HTML directamente ni con Node.');
        }
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || `Error HTTP ${response.status}`);
        return data.job;
    }

    function render() {
        updateControls();
        progressSection.hidden = !job;
        if (!job) return;
        const labels = {
            running: 'Descargando', done: 'Completado',
            partial: 'Terminado con errores', error: 'Proceso interrumpido por un error',
        };
        summary.textContent = `${job.name}: ${labels[job.status]}. ${job.completed}/${job.total} procesadas; `
            + `${job.downloaded} descargadas, ${job.skipped} existentes, ${job.failed.length} fallidas.`;
        totalProgress.max = job.total;
        totalProgress.value = job.completed;
        current.textContent = job.current || (job.status === 'running' ? 'Preparando descarga...' : 'Consulta los detalles en el registro.');
        if (job.songPercent === null) songProgress.removeAttribute('value');
        else songProgress.value = job.songPercent;
        songProgress.hidden = job.status !== 'running';
        document.querySelector('label[for="creationSongProgress"]').hidden = songProgress.hidden;
        const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
        log.value = job.log.join('\n');
        if (atBottom) log.scrollTop = log.scrollHeight;
        document.dispatchEvent(new CustomEvent('bingo-library-updated', { detail: job.songs }));
    }

    async function refresh() {
        if (fetching || starting) return;
        clearTimeout(timer);
        fetching = true;
        updateControls();
        try {
            job = await request();
            errorNotice.textContent = submitError;
            render();
        } catch (error) {
            console.error('No se pudo consultar la descarga:', error);
            errorNotice.textContent = `${error.message} Pulsa Actualizar estado para reintentar.`;
        } finally {
            fetching = false;
            updateControls();
            if (job?.status === 'running') timer = setTimeout(refresh, 1500);
        }
    }

    document.getElementById('createBingoBtn').addEventListener('click', () => {
        document.getElementById('maintenanceDialog').close();
        dialog.showModal();
        refresh();
    });
    document.getElementById('closeCreateBingo').addEventListener('click', () => dialog.close());
    dialog.addEventListener('keydown', event => {
        if (event.key === 'Escape') {
            event.preventDefault();
            dialog.close();
        }
    });
    document.getElementById('refreshCreation').addEventListener('click', refresh);
    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (starting || fetching || job?.status === 'running') return;
        starting = true;
        clearTimeout(timer);
        updateControls();
        submitError = '';
        errorNotice.textContent = '';
        try {
            job = await request({
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ name: nameInput.value, songs: songsInput.value }),
            });
            render();
        } catch (error) {
            console.error('No se pudo crear el bingo:', error);
            submitError = error.message;
            errorNotice.textContent = submitError;
        } finally {
            starting = false;
            updateControls();
            // Recover the server's job even if the POST response was lost.
            timer = setTimeout(refresh, 1500);
        }
    });
});
