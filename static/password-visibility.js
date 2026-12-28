document.querySelectorAll('input[type="password"]').forEach((input, index) => {
  const field = input.closest('label') || input;
  const wrapper = document.createElement('div');
  wrapper.className = 'password-field';
  field.before(wrapper);
  wrapper.append(field);
  if (!input.id) input.id = 'password-field-' + index;
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'password-eye';
  button.setAttribute('aria-controls', input.id);
  const name = input.getAttribute('aria-label') || input.labels?.[0]?.textContent.trim() || 'password';
  function setVisible(visible) {
    input.type = visible ? 'text' : 'password';
    const label = (visible ? 'Hide ' : 'Show ') + name.replace(/:$/, '').toLowerCase();
    button.setAttribute('aria-label', label);
    button.title = label;
    button.classList.toggle('revealed', visible);
  }
  button.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/><path class="eye-slash" d="m3 3 18 18"/></svg>';
  button.addEventListener('mousedown', event => event.preventDefault());
  button.addEventListener('click', () => setVisible(input.type === 'password'));
  window.addEventListener('pagehide', () => setVisible(false));
  setVisible(false);
  wrapper.append(button);
});
