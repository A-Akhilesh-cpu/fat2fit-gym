(() => {
  'use strict';
  const {command, result} = document.currentScript.dataset;
  const panel = document.getElementById('nitgen');
  const icon = document.querySelector('.quick-icon[href$="#nitgen"]');
  const pk = panel?.dataset.member || '';
  const owner = panel?.dataset.owner === '1';
  const canEdit = panel?.dataset.edit === '1';
  const controls = panel?.querySelector('.usb-controls');
  const storageKey = 'fat2fit.usb.v1';
  const notice = document.createElement('div');
  notice.id = 'nitgen-notice';
  notice.hidden = true;
  notice.setAttribute('role', 'status');
  document.body.append(notice);
  let timer, cached, ack, busy = false, last = '', failures = 0;
  const enabled = () => localStorage.getItem(storageKey) === 'on';

  function notify(title, detail = '', warning = false) {
    clearTimeout(timer);
    const head = document.createElement('strong');
    head.textContent = title;
    notice.replaceChildren(head, document.createTextNode(detail));
    notice.classList.toggle('warn', warning);
    notice.hidden = false;
    timer = setTimeout(() => notice.hidden = true, warning ? 8500 : 5000);
  }

  async function site(url, fields) {
    const response = await fetch(url, {
      method:'POST', redirect:'error', cache:'no-store',
      headers:{'X-CSRFToken':document.querySelector('[name=csrfmiddlewaretoken]').value},
      body:new URLSearchParams(fields)
    });
    if (response.status === 403) throw Error('Access denied. Refresh and check your sign-in and permissions.');
    if (response.status === 404) throw Error('Member unavailable. No visit saved.');
    if (!response.ok && response.status !== 409) throw Error('Website unavailable. Check attendance before retrying.');
    const data = await response.json();
    if (data.error) throw Error(data.error);
    return data;
  }

  async function local(payload) {
    let response;
    try {
      response = await fetch('http://127.0.0.1:18976/nitgen', {
        method:'POST', redirect:'error', credentials:'omit', cache:'no-store',
        headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload),
        signal:AbortSignal.timeout(['status','hello'].includes(payload.type) ? 4000 : 85000)
      });
    } catch {
      throw Error('Open Fat2Fit Nitgen on this PC and allow local network access. Then reconnect.');
    }
    const data = await response.json();
    if (data.error) throw Error(data.error);
    return data;
  }

  function action(op, name, secondary = false) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = name;
    button.dataset.usb = op;
    if (secondary) button.className = 'secondary';
    controls.append(button);
  }

  function render(state, info, success = false) {
    if (!panel) return;
    const badge = panel.querySelector('#usb-state');
    badge.textContent = state;
    badge.classList.toggle('usb-success', success);
    panel.querySelector('#usb-info').textContent = info;
    controls.replaceChildren();
  }

  function display(d) {
    const live = d.auto && !d.pending && d.ready;
    icon?.classList.toggle('usb-enabled', live);
    if (icon) icon.title = live ? 'Automatic fingerprint attendance is on' : 'Fingerprint attendance';
    const key = JSON.stringify({...d, event:null});
    if (!panel || key === last) return;
    last = key;
    if (d.pending) {
      render('Awaiting confirmation', d.mine ? 'Lift the finger, then scan the same finger again. The previous enrollment stays until confirmed.' : 'Finish the pending enrollment on the member profile.');
      if (d.mine && canEdit) {
        action('confirm', d.linked ? 'Confirm replacement' : 'Confirm fingerprint');
        action('cancel', 'Cancel', true);
      }
    } else if (pk) {
      render(d.linked ? 'Enrolled' : 'Not enrolled', d.linked ?
        'One finger linked on this PC. Confirm a new finger to replace it.' :
        'Use the same finger for each prompt. Lift it between scans.', d.linked);
      if (canEdit) action(d.linked ? 'replace' : 'enroll', d.linked ? 'Change fingerprint' : 'Add fingerprint');
      if (d.linked && owner) action('forget', 'Remove fingerprint', true);
    } else {
      render(live ? 'Live' : d.ready ? 'Reader ready' : 'PC paired',
        d.count ? d.count + ' enrolled on this PC · ' + (live ? 'Touch the scanner on any workspace page.' : 'Start automatic attendance or scan once.') :
        'Open a member profile to add the first fingerprint.', live || d.ready);
      if (d.count) {
        action(live ? 'pause' : 'start', live ? 'Pause automatic attendance' : 'Start automatic attendance', live);
        if (!live) action('scan', 'Scan fingerprint', true);
      }
      if (!live) action('probe', 'Check scanner', !!d.count);
    }
  }

  async function show(d) {
    if (d.busy) return;
    display(d);
    if (d.event?.error) notify(d.event.error, 'No visit saved.', true);
    if (d.event?.body) {
      const saved = await site(result, {body:d.event.body, sig:d.event.sig});
      ack = d.event.id;
      if (saved.title) notify(saved.title, saved.detail, saved.warning);
    }
    failures = 0;
  }

  async function status() {
    if (!cached || cached.until < Date.now()) {
      cached = {...await site(command, {op:'status', pk}), until:Date.now()+265000};
    }
    await show(await local({...cached, type:'status', ack}));
  }

  const questions = {
    pair:'Pair this gym PC? This replaces the previous PC connection. Enrollments stay on the original PC.',
    revoke:'Disconnect the gym fingerprint PC? This stops new visits. Local fingerprints are retained.',
    forget:'Remove this fingerprint from this PC? The member will need to enroll again. Attendance history stays.',
    enroll:'Does this member agree to save one fingerprint on this gym PC for attendance?',
    replace:'Does this member agree to replace the current fingerprint? The new one must be confirmed first.'
  };

  async function run(op) {
    if (op === 'revoke') {
      await site(command, {op});
      localStorage.removeItem(storageKey);
      location.reload();
      return;
    }
    if (op === 'pair' || op === 'connect') {
      const hello = await local({hello:true, type:'hello'});
      if (op === 'pair') {
        const paired = await local(await site(command, {op}));
        if (!paired.paired) throw Error('Scanner busy. Try pairing again.');
      } else if (!hello.paired) {
        if (!pk && owner) {
          render('Setup', 'Pair this computer once to get started.');
          action('pair', 'Pair this PC');
          return;
        }
        throw Error('Ask the owner to pair this PC in Attendance.');
      }
      cached = null;
      await status();
      localStorage.setItem(storageKey, 'on');
      return;
    }
    if (['enroll','replace','confirm','scan'].includes(op)) {
      notify('Follow the Nitgen prompt', 'Keep the sensor clear until prompted, then place one finger.');
    }
    const d = await local({...await site(command, {op, pk}), ack});
    if (d.busy) throw Error('Scanner busy. Finish the open prompt.');
    await show(d);
    if (op === 'confirm') notify('Fingerprint saved', 'Only the confirmed finger can check in.');
    if (op === 'enroll' || op === 'replace') notify('First scan complete', 'Lift your finger and confirm it.');
    if (op === 'forget') notify('Fingerprint removed', 'Attendance history kept.');
    if (op === 'probe') notify('Nitgen scanner ready');
  }

  function error(err) {
    last = '';
    icon?.classList.remove('usb-enabled');
    if (panel) {
      render('Check connection', err.message);
      action('connect', 'Reconnect');
    }
    notify('Fingerprint desk', err.message, true);
  }

  panel?.addEventListener('click', async e => {
    const op = e.target.closest('[data-usb]')?.dataset.usb;
    if (!op || busy || (questions[op] && !confirm(questions[op]))) return;
    busy = true;
    last = '';
    panel.setAttribute('aria-busy','true');
    try {
      await run(op);
    } catch (err) {
      error(err);
    } finally {
      panel.removeAttribute('aria-busy');
      busy = false;
    }
  });

  async function poll() {
    if (busy || !enabled() || document.hidden || failures >= 3) return;
    busy = true;
    try {
      await status();
    } catch (err) {
      if (++failures === 1) error(err);
    } finally {
      busy = false;
    }
  }
  window.addEventListener('pageshow', e => { if (e.persisted) { cached = null; poll(); } });
  document.addEventListener('visibilitychange', poll);
  setInterval(poll, 1500);
  poll();
})();
