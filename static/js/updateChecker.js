// ============================================
// UPDATE CHECKER
// Polls /api/update — the backend refreshes from the subscribed GitHub
// release channel on its own interval — and shows a one-time toast with a
// Download action when a newer desktop release exists.
// ============================================
import { showToast } from './ui.js?v=20260916largetoolscroll1';

const FIRST_CHECK_MS = 20 * 1000;
const POLL_MS = 30 * 60 * 1000;

let _notifiedVersion = null;

async function checkForUpdate() {
  try {
    const res = await fetch('/api/update', { credentials: 'same-origin' });
    if (!res.ok) return;
    const data = await res.json();
    if (!data || !data.update_available || !data.latest_version) return;
    if (_notifiedVersion === data.latest_version) return;
    _notifiedVersion = data.latest_version;
    const url = data.release_url || data.download_url || null;
    showToast(`Update v${data.latest_version} available`, {
      duration: 30000,
      action: url ? 'Download' : null,
      onAction: url ? () => window.open(url, '_blank', 'noopener') : null,
    });
  } catch {
    // Informational only — a failed probe must never disturb the UI.
  }
}

setTimeout(() => {
  checkForUpdate();
  setInterval(checkForUpdate, POLL_MS);
}, FIRST_CHECK_MS);
