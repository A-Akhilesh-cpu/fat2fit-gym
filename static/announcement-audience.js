(() => {
  const audience = document.getElementById('id_audience');
  if (!audience) return;
  const picker = document.querySelector('[data-member-picker]');
  const status = document.querySelector('[data-audience-status]');
  function showPicker() { picker.hidden = audience.value !== 'selected'; }
  function invalidate() {
    showPicker();
    document.querySelector('[data-audience-count]').textContent = 'Audience changed — preview again for an updated count';
    const preview = document.querySelector('[data-recipients-preview]');
    if (preview) preview.hidden = true;
    status.textContent = 'Audience or message changed. Preview again to see the current member list and message.';
  }
  audience.addEventListener('change', invalidate);
  picker.addEventListener('change', invalidate);
  document.querySelector('textarea[name="message"]').addEventListener('input', invalidate);
  document.querySelectorAll('[data-use-preset]').forEach(button => button.addEventListener('click', invalidate));
  document.querySelector('[data-member-filter]').addEventListener('input', event => {
    const term = event.target.value.trim().toLowerCase();
    picker.querySelectorAll('#id_selected_members > div').forEach(row => {row.hidden = !row.textContent.toLowerCase().includes(term);});
  });
  showPicker();
})();

