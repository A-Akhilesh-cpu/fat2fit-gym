const recipient = document.getElementById('diet-recipient');
const message = document.getElementById('id_message');
recipient.addEventListener('input', () => recipient.setCustomValidity(''));
document.getElementById('general-plan-share').addEventListener('submit', event => {
  event.preventDefault();
  let number = recipient.value.trim().replace(/[\s()-]/g, '');
  if (/^\d{10}$/.test(number)) number = '+91' + number;
  else if (/^91\d{10}$/.test(number)) number = '+' + number;
  if (!/^\+[1-9]\d{6,14}$/.test(number)) {
    recipient.setCustomValidity('Enter a 10-digit Indian number, or include + and the country code.');
    recipient.reportValidity();
    return;
  }
  const plan = message.textContent.trim();
  const title = document.getElementById('general-plan-title').textContent;
  const link = new URL('https://wa.me/' + number.slice(1));
  link.searchParams.set('text', title + '\n\n' + plan);
  window.open(link.href, '_blank', 'noopener,noreferrer');
});
