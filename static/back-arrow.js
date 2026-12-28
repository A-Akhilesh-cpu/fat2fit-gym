(() => {
  const button = document.querySelector('[data-page-back]');
  if (!button || window.self !== window.top) return;

  const key = 'gym.backSession';
  const navType = performance.getEntriesByType('navigation')[0]?.type;
  const fromApp = document.referrer && new URL(document.referrer).origin === location.origin;
  const restored = navType === 'back_forward';
  const parent = document.querySelector('a[data-back-parent]');
  const nav = window.navigation;
  const pendingKey = 'gym.pendingPost';
  const savedKey = 'gym.savedForms';
  const revisionKey = 'gym.pageRevision';
  try {
    const revision = sessionStorage.getItem(revisionKey);
    let session = sessionStorage.getItem(key);
    const refreshing = navType === 'reload' && history.state?.gymBack?.refreshing;
    if (refreshing) {
      history.replaceState({...history.state, gymBack: {...history.state.gymBack, refreshing: false}}, '');
    } else if (!restored) {
      const fresh = !session || navType === 'reload' || !fromApp || location.pathname === '/login/';
      if (fresh) {
        session = crypto.randomUUID();
        sessionStorage.setItem(key, session);
        sessionStorage.removeItem(savedKey);
      }
      history.replaceState({...history.state, gymBack: {session, root: fresh}}, '');
    }

    // Keep only navigation keys, never form values. A validation response
    // is still a POST and must remain editable.
    const saved = () => JSON.parse(sessionStorage.getItem(savedKey) || '[]');
    const previous = () => nav?.entries().slice(0, nav.currentEntry.index).reverse() || [];
    const pending = sessionStorage.getItem(pendingKey);
    sessionStorage.removeItem(pendingKey);
    if (pending && fromApp && !restored && navType === 'navigate' &&
        button.dataset.method === 'GET' && previous()[0]?.key === pending) {
      sessionStorage.setItem(savedKey, JSON.stringify([...saved(), pending].slice(-100)));
    }
    document.addEventListener('submit', event => {
      if (event.defaultPrevented || event.target.method !== 'post' ||
          event.target.target === '_blank' ||
          new URL(event.target.getAttribute('action') || location.href, document.baseURI).origin !== location.origin) return;
      sessionStorage.setItem(revisionKey, crypto.randomUUID());
      if (nav) sessionStorage.setItem(pendingKey, nav.currentEntry.key);
    });

    function goBack() {
      const entries = previous();
      const completed = saved();
      let skip = 0;
      while (skip < entries.length) {
        const entry = entries[skip];
        if (!entry.url) break;
        const path = new URL(entry.url).pathname;
        if (!completed.includes(entry.key) && !(skip && path === location.pathname)) break;
        skip++;
      }
      if (parent) {
        const target = new URL(parent.href);
        const prior = entries[skip]?.url;
        if (!prior || new URL(prior).pathname !== target.pathname ||
            (new URL(prior).search && new URL(prior).search !== target.search)) {
          location.replace(target.href);
          return;
        }
      }
      if (skip && !entries[skip]) {
        location.replace('/');
        return;
      }
      history.go(-1 - skip);
    }
    function update() {
      if (parent) {
        button.hidden = false;
        return;
      }
      const entry = history.state?.gymBack;
      const navigation = window.navigation;
      const currentSession = sessionStorage.getItem(key);
      button.hidden = !entry || entry.root || entry.session !== currentSession ||
        (navigation ? !navigation.canGoBack : history.length < 2);
    }
    button.addEventListener('click', () => {
      update();
      if (!button.hidden) goBack();
    });
    window.addEventListener('pageshow', event => {
      update();
      // Native Back can also restore a submitted form from the browser cache.
      if ((restored || event.persisted) && nav?.activation?.from?.index > nav.currentEntry.index &&
          saved().includes(nav.currentEntry.key)) {
        const next = nav.entries()[nav.currentEntry.index + 1];
        const prior = previous();
        const destination = next?.url && new URL(next.url).pathname;
        const index = prior.findIndex(entry => entry.url && new URL(entry.url).pathname !== destination &&
          !saved().includes(entry.key));
        if (index >= 0) {
          history.go(-1 - index);
          return;
        }
      }
      // A cached page predating a save can still show the old record or list.
      // Keep its URL (including filters), and never replay a POST.
      if (event.persisted && button.dataset.method === 'GET' &&
          revision !== sessionStorage.getItem(revisionKey)) {
        history.replaceState({...history.state, gymBack: {...history.state?.gymBack, refreshing: true}}, '');
        location.reload();
      }
    });
    window.addEventListener('popstate', update);
    update();
  } catch {
    button.hidden = !parent;
    if (parent) button.onclick = () => location.replace(parent.href);
  }
})();
