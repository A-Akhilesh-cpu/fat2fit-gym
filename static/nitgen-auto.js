(() => {
  const config = document.currentScript.dataset;
  const shortcut = document.querySelector('.workspace-tools a[href$="#nitgen"]');
  const toggle = document.querySelector('[data-auto-toggle]');
  const caption = document.querySelector('[data-auto-caption]');
  const manual = document.querySelector('[data-manual-scan]');
  const csrf = document.querySelector('.workspace-tools input[name=csrfmiddlewaretoken]');
  if (!shortcut || !csrf) return;

  const notice = document.createElement('div');
  notice.id = 'nitgen-notice';
  notice.setAttribute('role', 'status');
  notice.hidden = true;
  const title = document.createElement('strong');
  const detail = document.createElement('div');
  notice.append(title, detail);
  document.body.append(notice);
  let on = config.on === '1', timer, dismiss, version = 0, busy = false;
  const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('fat2fit-local-usb') : null;

  function notify(text, info, warning = false) {
    title.textContent = text;
    detail.textContent = info;
    notice.classList.toggle('warn', warning);
    notice.hidden = false;
    clearTimeout(dismiss);
    dismiss = setTimeout(() => notice.hidden = true, warning ? 9500 : 5500);
  }

  function show(enabled, pending) {
    on = enabled;
    shortcut.classList.toggle('usb-enabled', on);
    shortcut.classList.toggle('usb-pending', on && pending);
    shortcut.title = on ? (pending ? 'Auto attendance paused for enrollment' : 'Auto attendance on') : 'Fingerprint attendance';
    shortcut.setAttribute('aria-label', shortcut.title);
    if (toggle) {
      toggle.textContent = on ? 'Pause auto attendance' : 'Start auto attendance';
      toggle.setAttribute('aria-pressed', String(on));
      manual.hidden = on;
      caption.textContent = on ? (pending ? 'Finish enrollment to resume scanning.' :
        'Auto attendance is on. Place a finger on the reader from any workspace page.') :
        'Start automatic check-in once, or scan one finger manually.';
    }
  }

  async function updateVisits() {
    const table = document.querySelector('#repeat-alerts .table-wrap');
    if (!table || table.contains(document.activeElement)) return;
    try {
      const response = await fetch(location.href, {cache:'no-store'});
      if (!response.ok || response.redirected) return;
      const next = new DOMParser().parseFromString(await response.text(), 'text/html');
      const fresh = next.querySelector('#repeat-alerts .table-wrap');
      if (fresh && !table.contains(document.activeElement)) table.replaceWith(fresh);
    } catch { /* The saved visit remains visible on the next page load. */ }
  }

  async function sync(command = 'status') {
    const current = ++version;
    clearTimeout(timer);
    const changing = command !== 'status';
    if (changing && toggle) toggle.disabled = true;
    try {
      const response = await fetch(config.url.replace(/status\/$/, command + '/'), {
        method: 'POST', credentials:'same-origin', headers:{'X-CSRFToken':csrf.value},
        cache:'no-store', signal:AbortSignal.timeout(6500)
      });
      if (current !== version) return;
      if (response.status === 403 || response.redirected) {
        show(false,false);
        notify('Auto attendance stopped', 'Sign in again to continue.', true);
        return;
      }
      const data = await response.json();
      if (current !== version) return;
      if (!response.ok) {
        notify('Scanner unavailable', data.error || 'Check the reader and try again.',true);
        return;
      }
      const wasOn = on;
      show(data.enabled, data.pending);
      if (changing) {
        channel?.postMessage('sync');
        notify(on ? 'Auto attendance on' : 'Auto attendance paused',
          on ? 'Use any workspace page. Lift your finger between visits.' : 'Automatic check-ins have stopped.');
      }
      if (data.event && sessionStorage.getItem('usb-last-message') !== data.event.id) {
        sessionStorage.setItem('usb-last-message',data.event.id);
        notify(data.event.title, data.event.detail, data.event.warning);
        if (data.event.visit) {
          document.querySelector('#nitgen .usb-result')?.remove();
          updateVisits();
        }
      } else if (wasOn && !on && !changing) {
        notify('Auto attendance stopped', 'Open Attendance to start it again.', true);
      }
    } catch {
      if (current !== version) return;
      notify('Cannot confirm scanner status','Check the local server and reopen Attendance.',true);
    } finally {
      if (current === version) {
        if (toggle && !busy) toggle.disabled = false;
        if (on) timer = setTimeout(() => sync(), 1600);
      }
    }
  }

  toggle?.addEventListener('click', () => sync(on ? 'pause' : 'start'));
  document.querySelector('#nitgen')?.addEventListener('submit', () => { busy = true; });
  if (channel) channel.onmessage = () => sync();
  window.addEventListener('pageshow', event => { if (event.persisted) sync(); });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && on && !toggle?.disabled) sync();
  });
  show(on, false);
  if (on) sync();
})();
