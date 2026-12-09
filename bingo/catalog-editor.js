document.addEventListener('DOMContentLoaded', () => {
    const section = document.getElementById('catalogEditor');
    const source = document.getElementById('catalogSource');
    const load = document.getElementById('loadCatalog');
    const save = document.getElementById('saveCatalog');
    const notice = document.getElementById('catalogNotice');
    const errorNotice = document.getElementById('catalogError');
    let version = null;
    let original = '';
    let busy = false;

    function isDirty() {
        return version !== null && source.value !== original;
    }

    function updateControls() {
        load.disabled = busy;
        source.disabled = busy || version === null;
        save.disabled = busy || !isDirty();
    }

    async function catalogRequest(options) {
        const response = await fetch('/api/bingo/catalog', { cache: 'no-store', ...options });
        if (!response.headers.get('content-type')?.includes('application/json')) {
            throw new Error('El editor necesita el servidor Python (python app.py).');
        }
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || `Error HTTP ${response.status}`);
        return result;
    }

    async function loadSource() {
        if (busy) return;
        if (isDirty() && !confirm('Tienes cambios sin guardar. ¿Descartarlos y cargar la versión del servidor?')) return;
        busy = true;
        errorNotice.textContent = '';
        notice.textContent = 'Cargando songs.js...';
        updateControls();
        try {
            const result = await catalogRequest();
            source.value = result.content;
            original = source.value;
            version = result.version;
            notice.textContent = 'Archivo cargado. Puedes editarlo y guardar los cambios.';
        } catch (error) {
            console.error('No se pudo cargar el catalogo:', error);
            errorNotice.textContent = error.message;
            notice.textContent = '';
        } finally {
            busy = false;
            updateControls();
        }
    }

    source.addEventListener('input', () => {
        notice.textContent = isDirty() ? 'Hay cambios sin guardar.' : 'Sin cambios pendientes.';
        updateControls();
    });
    section.addEventListener('toggle', () => {
        if (section.open && version === null) loadSource();
    });
    load.addEventListener('click', loadSource);
    save.addEventListener('click', async () => {
        if (busy || !isDirty()) return;
        errorNotice.textContent = '';
        try {
            if (!source.value.trim()) throw new Error('El contenido de songs.js no puede estar vacío.');
            if (new TextEncoder().encode(source.value).length > 2000000) throw new Error('songs.js no puede superar 2 MB.');
            // Compile without executing the edited catalog.
            new Function(source.value);
        } catch (error) {
            errorNotice.textContent = `No se ha guardado: ${error.message}`;
            return;
        }
        busy = true;
        notice.textContent = 'Guardando songs.js y su copia de seguridad...';
        updateControls();
        try {
            const result = await catalogRequest({
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ content: source.value, version }),
            });
            version = result.version;
            original = source.value;
            notice.textContent = `songs.js guardado. Copia anterior: ${result.backup}. Recarga el bingo cuando quieras aplicar los cambios.`;
        } catch (error) {
            console.error('No se pudo guardar el catalogo:', error);
            errorNotice.textContent = error.message;
            notice.textContent = 'El texto del editor se conserva para que puedas copiarlo o reintentar.';
        } finally {
            busy = false;
            updateControls();
        }
    });
    window.addEventListener('beforeunload', event => {
        if (isDirty()) {
            event.preventDefault();
            event.returnValue = '';
        }
    });
});
