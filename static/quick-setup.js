(() => {
  const form = document.querySelector('#pair-pc');
  const fields = form.elements;
  const output = document.querySelector('#pc-code');
  const code = output.querySelector('input');
  const copy = output.querySelector('button');
  const result = document.querySelector('#pc-result');
  const error = document.querySelector('#pc-error');
  const live = document.querySelector('#pc-live');
  const [reader, backup] = live.querySelectorAll('span');
  let timer, generation = 0;
  function toggle() {
    const fresh = fields.attendance.checked && !fields.existing?.value;
    document.querySelector('#machine-fields').hidden = !fields.attendance.checked;
    document.querySelector('#new-machine').hidden = !fresh;
    fields.device.required = fields.serial.required = fresh;
  }
  form.onchange = toggle;
  toggle();
  function clear(text) {
    clearTimeout(timer);
    code.value = '';
    output.hidden = true;
    result.textContent = text;
  }
  form.onsubmit = async event => {
    event.preventDefault();
    generation++;
    clear('');
    error.textContent = '';
    const submit = form.querySelector('[type=submit]');
    submit.disabled = true;
    try {
      const res = await fetch(form.action, {method:'POST',body:new FormData(form)});
      const data = await res.json();
      if (!res.ok) {
        error.textContent = data.error || 'Please try again.';
        return;
      }
      generation++;
      code.value = data.code;
      output.hidden = false;
      update();
      copy.textContent = 'Copy code';
      copy.focus();
      timer = setTimeout(() => clear('Code expired. Get a fresh code.'), 600000);
    } catch {
      error.textContent = 'Check the local site and sign in again.';
    } finally {
      fields.password.value = '';
      submit.disabled = false;
    }
  };
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(code.value);
      copy.textContent = 'Copied';
    } catch {
      code.select();
      copy.textContent = 'Press Ctrl+C';
    }
  };
  let pollTimer, checking = false;
  async function update() {
    if (checking || document.hidden) return;
    clearTimeout(pollTimer);
    checking = true;
    const current = generation;
    try {
      const res = await fetch(live.dataset.check,{cache:'no-store'});
      const data = await res.json();
      reader.textContent = data.reader || 'No reader paired';
      backup.textContent = data.backup;
      if (current === generation && data.used && code.value) clear('PC paired. Code used.');
    } catch {
      reader.textContent = backup.textContent = 'Status unavailable';
    } finally {
      checking = false;
      pollTimer = setTimeout(update, code.value ? 5000 : 60000);
    }
  }
  document.addEventListener('visibilitychange', update);
  window.addEventListener('pageshow', event => { if (event.persisted) update(); });
  window.addEventListener('pagehide', () => clear(''));
  update();
})();
