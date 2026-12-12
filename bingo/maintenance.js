document.addEventListener('DOMContentLoaded', () => {
    const dialog = document.getElementById('maintenanceDialog');
    const kind = document.getElementById('maintenanceKind');
    const folder = document.getElementById('maintenanceFolder');
    const files = document.getElementById('maintenanceFiles');
    const trash = document.getElementById('maintenanceTrash');
    const error = document.getElementById('maintenanceError');
    const notice = document.getElementById('maintenanceNotice');
    const upload = document.getElementById('maintenanceFile');
    const replacement = document.getElementById('replacementFile');
    const preview = document.getElementById('maintenancePreview');
    const previewName = document.getElementById('maintenancePreviewName');
    const audio = document.getElementById('maintenanceAudio');
    const audioError = document.getElementById('maintenanceAudioError');
    const skipForward = document.getElementById('maintenanceSkipForward');
    let data = null;
    let replacing = null;
    let busy = false;
    let uploading = false;
    let previewRequest = 0;

    function stopPreview() {
        previewRequest++;
        audio.pause();
        audio.removeAttribute('src');
        audio.load();
        if (preview.open) preview.close();
        audioError.textContent = '';
        skipForward.disabled = true;
    }

    function playPreview(name) {
        const requestId = ++previewRequest;
        audio.pause();
        audioError.textContent = '';
        previewName.textContent = `Escuchando: ${name}`;
        if (!preview.open) preview.showModal();
        skipForward.disabled = true;
        audio.src = `/assets/songs/${encodeURIComponent(folder.value)}/${encodeURIComponent(name)}?v=${Date.now()}`;
        audio.play().catch(problem => {
            if (requestId !== previewRequest) return;
            console.error('No se pudo reproducir la canción:', problem);
            audioError.textContent = 'No se pudo reproducir la canción. Comprueba el archivo y vuelve a intentarlo.';
        });
    }

    async function api(options) {
        const response = await fetch('/api/bingo/maintenance', { cache: 'no-store', ...options });
        if (!response.headers.get('content-type')?.includes('application/json')) {
            throw new Error('El mantenimiento requiere el servidor Python y una sesión iniciada.');
        }
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || `Error HTTP ${response.status}`);
        return result;
    }

    function makeButton(text, handler) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'btn btn-outline';
        button.textContent = text;
        button.disabled = busy;
        button.addEventListener('click', handler);
        return button;
    }

    function row(label, buttons) {
        const item = document.createElement('div');
        item.className = 'maintenance-row';
        const name = document.createElement('span');
        name.textContent = label;
        item.append(name, ...buttons);
        return item;
    }

    function render() {
        files.replaceChildren();
        trash.replaceChildren();
        kind.disabled = busy;
        folder.disabled = busy;
        document.getElementById('createFolder').disabled = busy;
        document.getElementById('refreshMaintenance').disabled = busy;
        const selected = data?.folders.find(item => item.name === folder.value);
        document.getElementById('renameFolder').disabled = busy || !selected;
        document.getElementById('deleteFolder').disabled = busy || !selected;
        upload.disabled = busy || !selected;
        document.querySelector('#maintenanceUpload button').disabled = busy || !selected;
        if (!selected || !selected.files.length) files.textContent = 'No hay archivos compatibles en esta carpeta.';
        selected?.files.forEach(item => {
            const rename = makeButton('Renombrar', () => {
                const newName = prompt('Nuevo nombre del archivo (incluye la extensión):', item.name);
                if (newName && newName !== item.name) perform({ action: 'rename', name: item.name, newName });
            });
            const replace = makeButton('Sustituir', () => {
                replacing = { kind: kind.value, folder: folder.value, name: item.name };
                replacement.value = '';
                replacement.click();
            });
            const remove = makeButton('A papelera', () => {
                if (confirm(`¿Enviar "${item.name}" a la papelera?`)) perform({ action: 'delete', name: item.name });
            });
            const fileRow = row(`${item.name} (${(item.size / 1000000).toFixed(2)} MB)`, [rename, replace, remove]);
            if (kind.value === 'sponsors') {
                const image = document.createElement('img');
                image.className = 'maintenance-thumbnail';
                image.loading = 'lazy';
                image.alt = `Vista previa de ${item.name}`;
                image.src = `/assets/img/${encodeURIComponent(folder.value)}/${encodeURIComponent(item.name)}`;
                fileRow.prepend(image);
            } else {
                fileRow.append(makeButton('Escuchar', () => playPreview(item.name)));
            }
            files.append(fileRow);
        });
        if (!data?.trash.length) trash.textContent = 'La papelera está vacía.';
        data?.trash.forEach(item => {
            const restore = makeButton('Restaurar', () => {
                if (confirm(`¿Restaurar "${item.name || item.folder}" en su ubicación original?`)) {
                    perform({ action: 'restore', trashId: item.id });
                }
            });
            trash.append(row(`${item.folder}${item.name ? ' / ' + item.name : ' (carpeta)'}${item.action === 'replace' ? ' (versión sustituida)' : ''}`, [restore]));
        });
    }

    async function load(preserveError = false) {
        if (busy) return;
        busy = true;
        if (!preserveError) error.textContent = '';
        render();
        try {
            const selected = folder.value;
            const response = await fetch(`/api/bingo/maintenance?kind=${encodeURIComponent(kind.value)}`, { cache: 'no-store' });
            if (!response.headers.get('content-type')?.includes('application/json')) throw new Error('El mantenimiento requiere el servidor Python.');
            const result = await response.json();
            if (!response.ok) throw new Error(result.error || `Error HTTP ${response.status}`);
            data = result;
            folder.replaceChildren();
            data.folders.forEach(item => {
                const option = document.createElement('option');
                option.value = item.name;
                option.textContent = item.name;
                folder.append(option);
            });
            if (data.folders.some(item => item.name === selected)) folder.value = selected;
        } catch (problem) {
            data = null;
            error.textContent = `${error.textContent ? error.textContent + ' ' : ''}${problem.message}`;
            console.error('Error al cargar mantenimiento:', problem);
        } finally {
            busy = false;
            render();
        }
    }

    async function perform(values, file) {
        if (busy) return;
        stopPreview();
        busy = true;
        error.textContent = '';
        notice.textContent = 'Procesando...';
        render();
        try {
            const payload = { kind: kind.value, folder: folder.value, ...values };
            let options;
            if (file) {
                const body = new FormData();
                Object.entries(payload).forEach(([key, value]) => body.append(key, value));
                body.append('file', file);
                options = { method: 'POST', body };
            } else {
                options = { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) };
            }
            const result = await api(options);
            notice.textContent = result.message;
        } catch (problem) {
            console.error('Error en mantenimiento:', problem);
            error.textContent = problem.message;
            notice.textContent = '';
        } finally {
            busy = false;
            await load(true);
        }
    }

    async function uploadFiles(selectedFiles) {
        if (busy) return;
        if (selectedFiles.length > 90) {
            notice.textContent = '';
            error.textContent = 'Puedes subir un máximo de 90 archivos por vez.';
            return;
        }
        busy = true;
        uploading = true;
        error.textContent = '';
        notice.textContent = `Subiendo 0 de ${selectedFiles.length} archivos...`;
        render();
        const failures = [];
        let succeeded = 0;
        const destinationKind = kind.value;
        const destinationFolder = folder.value;
        try {
            for (const [index, file] of selectedFiles.entries()) {
                notice.textContent = `Subiendo ${index + 1} de ${selectedFiles.length}: ${file.name}`;
                const body = new FormData();
                body.append('kind', destinationKind);
                body.append('folder', destinationFolder);
                body.append('action', 'upload');
                body.append('name', file.name);
                body.append('file', file);
                try {
                    await api({ method: 'POST', body });
                    succeeded++;
                } catch (problem) {
                    console.error(`No se pudo subir ${file.name}:`, problem);
                    failures.push(`${file.name}: ${problem.message}`);
                }
            }
            notice.textContent = `Subida terminada: ${succeeded} de ${selectedFiles.length} archivos guardados. `
                + 'Recarga el bingo para aplicar los cambios.';
            if (failures.length) {
                const label = failures.length === 1 ? 'archivo' : 'archivos';
                error.textContent = `No se pudieron subir ${failures.length} ${label}:\n${failures.join('\n')}`;
            }
            upload.value = '';
        } finally {
            busy = false;
            uploading = false;
            await load(true);
        }
    }

    document.getElementById('maintenanceBtn').addEventListener('click', () => { dialog.showModal(); load(); });
    document.getElementById('closeMaintenance').addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', stopPreview);
    dialog.addEventListener('keydown', event => { if (event.key === 'Escape') { event.preventDefault(); dialog.close(); } });
    document.getElementById('closeMaintenancePreview').addEventListener('click', stopPreview);
    preview.addEventListener('close', () => { if (!preview.open) stopPreview(); });
    preview.addEventListener('keydown', event => {
        if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            stopPreview();
        }
    });
    audio.addEventListener('loadedmetadata', () => { skipForward.disabled = !Number.isFinite(audio.duration) || audio.duration <= 0; });
    audio.addEventListener('error', () => {
        if (!audio.getAttribute('src')) return;
        skipForward.disabled = true;
        audioError.textContent = 'No se pudo cargar la canción. Comprueba el archivo.';
    });
    skipForward.addEventListener('click', () => {
        if (Number.isFinite(audio.duration)) audio.currentTime = Math.min(audio.duration, audio.currentTime + 10);
    });
    document.getElementById('openCatalogEditor').addEventListener('click', () => {
        document.getElementById('createBingoBtn').click();
        document.getElementById('catalogEditor').open = true;
        document.getElementById('catalogEditor').scrollIntoView();
    });
    document.getElementById('refreshMaintenance').addEventListener('click', load);
    kind.addEventListener('change', () => { stopPreview(); notice.textContent = ''; load(); });
    folder.addEventListener('change', () => { stopPreview(); render(); });
    document.getElementById('createFolder').addEventListener('click', () => {
        const name = prompt('Nombre de la nueva carpeta:');
        if (name) perform({ action: 'folder-create', folder: name });
    });
    document.getElementById('renameFolder').addEventListener('click', () => {
        const newName = prompt('Nuevo nombre de la carpeta:', folder.value);
        if (newName && newName !== folder.value) perform({ action: 'folder-rename', newName });
    });
    document.getElementById('deleteFolder').addEventListener('click', () => {
        if (confirm(`¿Enviar la carpeta "${folder.value}" y todo su contenido a la papelera?`)) perform({ action: 'folder-delete' });
    });
    document.getElementById('maintenanceUpload').addEventListener('submit', event => {
        event.preventDefault();
        const selected = Array.from(upload.files);
        if (selected.length) uploadFiles(selected);
    });
    replacement.addEventListener('change', () => {
        if (replacement.files[0] && replacing && confirm(`¿Sustituir "${replacing.name}"? La versión actual irá a la papelera.`)) {
            perform({ action: 'replace', ...replacing }, replacement.files[0]);
        }
        replacing = null;
    });
    kind.addEventListener('change', () => {
        upload.accept = replacement.accept = kind.value === 'songs' ? '.mp3' : '.jpg,.jpeg,.png,.gif,.webp,.svg,.avif,.bmp';
    });
    upload.accept = replacement.accept = '.mp3';
    window.addEventListener('beforeunload', event => {
        if (uploading) {
            event.preventDefault();
            event.returnValue = '';
        }
    });
});
