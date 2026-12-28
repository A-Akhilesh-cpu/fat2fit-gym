(() => {
  const banner = document.getElementById('attendance-live-alert');
  if (!banner) return;
  let pending = false;
  async function refresh() {
    if (pending) return;
    pending = true;
    try {
      const response = await fetch('/attendance/alerts/', {cache:'no-store', headers:{Accept:'application/json'}});
      if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
        banner.hidden = false;
        banner.querySelector('[data-alert-summary]').textContent = 'Live alert check unavailable. Refresh or sign in again to check attendance alerts.';
        banner.querySelector('[data-alert-list]').replaceChildren();
        return;
      }
      const data = await response.json();
      banner.hidden = data.count === 0;
      banner.querySelector('[data-alert-summary]').textContent = `${data.count} alert${data.count === 1 ? '' : 's'} awaiting owner review.`;
      const list = banner.querySelector('[data-alert-list]');
      list.replaceChildren(...data.alerts.map(item => {
        const li = document.createElement('li');
        li.textContent = item.text;
        return li;
      }));
    } catch (_) {
      banner.hidden = false;
      banner.querySelector('[data-alert-summary]').textContent = 'Live alert check unavailable. Check the app connection and open Attendance.';
      banner.querySelector('[data-alert-list]').replaceChildren();
    } finally { pending = false; }
  }
  refresh();
  setInterval(refresh, 15000);
  window.addEventListener('focus', refresh);
})();
