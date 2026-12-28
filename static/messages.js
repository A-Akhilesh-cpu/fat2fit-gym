document.querySelectorAll('[data-message-editor]').forEach(editor => {
  const input = editor.querySelector('[data-message-input]') || editor.querySelector('textarea[name="message"]');
  const preview = editor.querySelector('[data-message-preview]');
  const status = editor.querySelector('[data-edit-status]');
  const initial = input.value;
  const example = {Name:'Arjun', Type:'Gym membership', Plan:'Monthly fitness', Date:'26 Oct 2026', Start:'28 Oct 2026', End:'26 Nov 2026', Sessions:'26'};
  if (editor.id === 'spt_plan') { example.Plan = 'Super Personal Training 26 sessions'; }
  function update() {
    const text = editor.querySelector('input[name=kind]') ? input.value.replace(/\[([^\[\]]+)\]/g, (match, key) => example[key] || match) : input.value;
    preview.textContent = text || 'Your message will appear here.';
    if (status) status.textContent = input.value === initial ? 'Preview only. Save to apply your wording.' : 'Unsaved changes — save when ready.';
  }
  editor.querySelectorAll('[data-use-preset]').forEach(button => {
    button.addEventListener('click', () => {
      input.value = button.dataset.message;
      update();
      input.focus();
    });
  });
  input.addEventListener('input', update);
  update();
});

