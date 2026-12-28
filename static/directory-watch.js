(() => {
  const {scope, revision} = document.currentScript.dataset;
  const filters = document.querySelector('#member-filters, .spt-search');
  let busy = false, edited = false;
  filters?.addEventListener('input', () => edited = true);
  function safe() {
    return !document.hidden && !edited && !document.querySelector('details[open] summary:focus, tbody details[open], [data-select-member]:checked, input:focus, select:focus, textarea:focus');
  }
  async function check() {
    if (busy || !safe()) return;
    busy = true;
    try {
      const res = await fetch('/directory-changes/?scope=' + scope, {cache:'no-store'});
      if (!res.ok || res.redirected) return;
      const current = await res.json();
      if (current.revision !== revision && safe()) location.reload();
    } catch {} finally { busy = false; }
  }
  if (scope === 'spt') {
    document.querySelectorAll('form[method="post"]').forEach(form =>
      form.addEventListener('input', () => edited = true));
  }
  window.addEventListener('pageshow', event => { if (event.persisted) check(); });
  setInterval(check, 60000);
  document.addEventListener('visibilitychange', check);
  window.addEventListener('focus', check);
})();
