for (const panel of document.querySelectorAll('.staff-permissions')) {
  const toggles = panel.querySelectorAll('[data-all], [data-group]');
  const controls = new Map();
  for (const toggle of toggles) {
    const scope = toggle.closest('fieldset') || panel;
    controls.set(toggle, [...scope.querySelectorAll('input[name="permissions"]:enabled')]);
    toggle.parentElement.hidden = false;
  }
  function sync() {
    for (const [toggle, boxes] of controls) {
      const count = boxes.filter(box => box.checked).length;
      toggle.checked = count > 0 && count === boxes.length;
      toggle.indeterminate = count > 0 && count < boxes.length;
    }
  }
  panel.addEventListener('change', event => {
    for (const box of controls.get(event.target) || []) box.checked = event.target.checked;
    sync();
  });
  sync();
  window.addEventListener('pageshow', sync);
}
