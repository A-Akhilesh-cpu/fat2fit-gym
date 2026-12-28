// Keep feedback visible when a food filter immediately redraws its checkbox.
document.addEventListener('change', event => {
  const box = event.target;
  if (!(box instanceof HTMLInputElement) || box.type !== 'checkbox' ||
      matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const rect = box.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const pulse = document.createElement('span');
  pulse.className = 'checkbox-press-ring';
  pulse.setAttribute('aria-hidden', 'true');
  Object.assign(pulse.style, {
    left: rect.left + 'px', top: rect.top + 'px',
    width: rect.width + 'px', height: rect.height + 'px'
  });
  document.body.append(pulse);
  pulse.animate([
    { transform: 'scale(.8)', opacity: .9 },
    { transform: 'scale(2.15)', opacity: 0 }
  ], { duration: 420, easing: 'ease-out' }).finished.finally(() => pulse.remove());
}, true);
