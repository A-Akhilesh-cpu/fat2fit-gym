const fullScreenControl = document.querySelector('[data-fullscreen]');
if (fullScreenControl && document.fullscreenEnabled) {
  fullScreenControl.hidden = false;
  const update = () => {
    const active = Boolean(document.fullscreenElement);
    const label = active ? 'Exit full screen' : 'Enter full screen';
    fullScreenControl.title = label;
    fullScreenControl.setAttribute('aria-label', label);
    fullScreenControl.setAttribute('aria-pressed', String(active));
  };
  fullScreenControl.addEventListener('click', async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch { update(); }
  });
  document.addEventListener('fullscreenchange', update);
  update();
}
const userMenu = document.querySelector('.user-menu');
if (userMenu) {
  document.addEventListener('click', event => {
    if (!userMenu.contains(event.target)) userMenu.open = false;
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && userMenu.open) {
      userMenu.open = false;
      userMenu.querySelector('summary').focus();
    }
  });
}

const deskSearch = document.querySelector('.desk-search');
if (deskSearch) {
  const input = deskSearch.querySelector('input[type=search]');
  const popup = deskSearch.querySelector('.desk-popup');
  const status = popup.querySelector('[role=status]');
  const list = popup.querySelector('[role=listbox]');
  let selected = -1, timer, pending;

  const toggle = deskSearch.querySelector('.search-toggle');
  function setOpen(open) {
    deskSearch.classList.toggle('is-open', open);
    toggle.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-label', open ? 'Close search' : 'Open search');
    toggle.title = open ? 'Close search' : 'Search';
    if (open) input.focus();
    else {
      input.value = '';
      closeSearch();
    }
  }
  toggle.addEventListener('click', () => setOpen(!deskSearch.classList.contains('is-open')));
  deskSearch.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      setOpen(false);
      toggle.focus();
    }
  });

  function closeSearch() {
    clearTimeout(timer);
    pending?.abort();
    selected = -1;
    list.replaceChildren();
    popup.hidden = true;
    input.setAttribute('aria-expanded','false');
    input.removeAttribute('aria-activedescendant');
  }

  function search() {
    closeSearch();
    const q = input.value.trim();
    if (!q) return;
    popup.hidden = false;
    input.setAttribute('aria-expanded','true');
    status.textContent = 'Searching…';
    timer = setTimeout(async () => {
      const controller = pending = new AbortController();
      try {
        const response = await fetch(deskSearch.dataset.url, {
          method: 'POST', signal: controller.signal,
          headers: {'X-CSRFToken': deskSearch.querySelector('[name=csrfmiddlewaretoken]').value},
          body: new URLSearchParams({q})
        });
        if (!response.ok) throw Error();
        const {results} = await response.json();
        if (controller.signal.aborted) return;
        for (const link of document.querySelectorAll('#workspace-menu nav a')) {
          const name = link.textContent.trim();
          if (name.toLowerCase().includes(q.toLowerCase())) {
            results.push({name, detail:'Page', url:link.href});
          }
        }
        status.textContent = results.length ? '' : 'No matches. Try another name, phone or ID.';
        results.forEach(({name, detail, url}, i) => {
          const link = document.createElement('a');
          link.href = url;
          link.id = 'desk-match-' + i;
          link.setAttribute('role','option');
          const title = document.createElement('strong');
          title.textContent = name;
          const info = document.createElement('small');
          info.textContent = detail;
          link.append(title, info);
          list.append(link);
        });
      } catch {
        if (!controller.signal.aborted) status.textContent = 'Search unavailable. Please try again.';
      }
    }, 220);
  }
  input.addEventListener('input', search);
  input.addEventListener('focus', search);
  input.addEventListener('keydown', e => {
    const options = list.children;
    if (!options.length) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      options[Math.max(0,selected)].click();
    }
    if (!['ArrowDown','ArrowUp'].includes(e.key)) return;
    e.preventDefault();
    options[selected]?.removeAttribute('aria-selected');
    selected = e.key === 'ArrowDown' ? (selected + 1) % options.length :
      (selected <= 0 ? options.length : selected) - 1;
    options[selected].setAttribute('aria-selected','true');
    input.setAttribute('aria-activedescendant', options[selected].id);
    options[selected].scrollIntoView({block:'nearest'});
  });
  for (const event of ['pointerdown','focusin']) {
    document.addEventListener(event, e => { if (deskSearch.classList.contains('is-open') && !deskSearch.contains(e.target)) setOpen(false); });
  }
  window.addEventListener('pagehide', () => setOpen(false));
}
