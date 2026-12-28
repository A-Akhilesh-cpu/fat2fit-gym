(() => {
  const key = 'fat2fit-preview-theme';
  const root = document.documentElement;
  const paletteKey = 'fat2fit-palette';
  const palettes = ['original','blue','orange','yellow','green','purple'];
  function select(value) {
    root.dataset.palette = palettes.includes(value) ? value : 'original';
    const radio = document.querySelector('#palette-panel input[value="' + root.dataset.palette + '"]');
    if (radio) radio.checked = true;
  }
  try { select(localStorage.getItem(paletteKey)); } catch { select('original'); }
  function apply(mode) {
    root.dataset.theme = mode === 'dark' ? 'dark' : 'light';
    document.querySelector('[data-theme-switch]')?.setAttribute('aria-checked', String(root.dataset.theme === 'dark'));
  }
  try { apply(localStorage.getItem(key)); } catch { apply('light'); }
  document.addEventListener('DOMContentLoaded', () => {
    const panel = document.getElementById('palette-panel');
    const trigger = document.getElementById('palette-open');
    if (panel && trigger) {
      select(root.dataset.palette);
      trigger.addEventListener('click', () => panel.showModal());
      panel.addEventListener('click', event => {
        if (event.target === panel && event.clientX < panel.getBoundingClientRect().left) panel.close();
      });
      panel.addEventListener('change', event => {
        if (event.target.name !== 'palette') return;
        select(event.target.value);
        try { localStorage.setItem(paletteKey, root.dataset.palette); } catch {}
      });
    }
    const button = document.querySelector('[data-theme-switch]');
    if (!button) return;
    if (window.self !== window.top) button.hidden = true;
    apply(root.dataset.theme);
    button.addEventListener('click', () => {
      apply(root.dataset.theme === 'dark' ? 'light' : 'dark');
      try { localStorage.setItem(key, root.dataset.theme); } catch {}
    });
  });
  window.addEventListener('storage', event => {
    if (event.key === paletteKey || event.key === null) select(event.newValue);
    if (event.key === key || event.key === null) apply(event.newValue);
  });
})();
