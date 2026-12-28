(() => {
  const banner = document.getElementById('feedback-live-alert');
  if (!banner) return;
  let pending = false, lastCheck = -Infinity;
  async function refresh() {
    if (pending || document.hidden || performance.now() - lastCheck < 5000) return;
    lastCheck = performance.now();
    pending = true;
    try {
      const response = await fetch('/feedback/alerts/', {cache:'no-store', headers:{Accept:'application/json'}});
      if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) throw new Error('Unavailable');
      const data = await response.json();
      banner.hidden = data.count === 0;
      banner.querySelector('span').textContent = `${data.count} unresolved complaint(s) need attention.`;
    } catch (_) {
      banner.hidden = false;
      banner.querySelector('span').textContent = 'Complaint alert check unavailable. Open Feedback or sign in again.';
    } finally {pending = false;}
  }
  refresh(); setInterval(refresh,60000); document.addEventListener('visibilitychange', refresh); window.addEventListener('focus',refresh);
})();
