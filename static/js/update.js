// Offers a new version of the app to the admin.

const UPDATE_CHECK_MS = 6 * 3600 * 1000;
let updateInfo = null;
let updateLater = false;

async function loadUpdate(check = false) {
  if (currentUser?.roleName !== 'admin') return;
  updateInfo = await apiFetch(`${API_URL}/update${check ? '/check' : ''}`, { method: check ? 'POST' : 'GET' }).then(r => r.json());
  renderUpdate();
}

function renderUpdate() {
  const { version, latest, available, error } = updateInfo;
  document.getElementById('updateBanner').style.display = available && !updateLater ? '' : 'none';
  document.getElementById('updateBannerText').textContent = `New version ${latest} is ready`;
  document.getElementById('updateCard').style.display = '';
  document.getElementById('updateStatus').textContent =
    `This is version ${version}. ` + (error || (available ? `Version ${latest} is ready.` : 'It is the newest.'));
  document.getElementById('updateOpen').style.display = available ? '' : 'none';
}

function startUpdateChecks() {
  const check = () => loadUpdate().catch(() => { /* asked again later */ });
  check();
  setInterval(check, UPDATE_CHECK_MS);
}

function checkForUpdate() {
  return saveOnce(async () => {
    showMessage('Checking...');
    await loadUpdate(true);
    if (updateInfo.available) showUpdateModal();
    else showMessage(updateInfo.error || '✓ This is the newest version');
  });
}

function hideUpdateBanner() {
  updateLater = true;
  renderUpdate();
}

function showUpdateModal() {
  document.getElementById('updateTitle').textContent = `Version ${updateInfo.latest}`;
  document.getElementById('updateNotes').textContent = updateInfo.notes || '';
  document.getElementById('updateProgress').style.display = 'none';
  document.getElementById('updateButton').style.display = updateInfo.canInstall ? '' : 'none';
  document.getElementById('updateHint').textContent = updateInfo.canInstall
    ? 'The app closes for about a minute. Finish the bill you are making first. A copy of your data is saved before the update.'
    : 'This copy runs without the installer. Get the new version from the release page.';
  const page = document.getElementById('updatePage');
  page.style.display = updateInfo.canInstall ? 'none' : '';
  page.href = /^https:\/\//.test(updateInfo.page || '') ? updateInfo.page : '#';
  openModal('updateModal');
}

function showUpdateProgress(text, percent) {
  document.getElementById('updateProgress').style.display = '';
  document.getElementById('updateProgressText').textContent = text;
  document.getElementById('updateBar').style.width = `${percent}%`;
}

function installUpdate() {
  return saveOnce(async () => {
    const target = updateInfo.latest;
    await postJson('/update/install', {});
    document.getElementById('updateButton').style.display = 'none';
    showUpdateProgress('Downloading...', 0);
    followUpdate(target);
  });
}

// The app goes away while it is updated, so failed requests are expected here
async function followUpdate(target) {
  const giveUp = Date.now() + 15 * 60 * 1000;
  while (Date.now() < giveUp) {
    await new Promise(done => setTimeout(done, 1000));
    try {
      const { version } = await fetch(`${API_URL}/health`).then(r => r.json());
      if (version === target) {
        window.location.reload();
        return;
      }
      const state = await fetch(`${API_URL}/update`).then(r => r.json());
      if (state.phase === 'idle') {
        updateInfo = state;
        showUpdateModal();
        showError(state.error || 'The update did not finish. Try again.');
        return;
      }
      showUpdateProgress(state.phase === 'installing' ? 'Installing...' : `Downloading ${state.percent}%`, state.percent);
    } catch (error) {
      showUpdateProgress('Installing... The app opens again by itself.', 100);
    }
  }
  showUpdateProgress('This is taking long. Open the app again from its icon on the desktop.', 100);
}
