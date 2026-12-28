const recoveryForm = document.querySelector('form.recovery');
const submitRecovery = recoveryForm.querySelector('button[type="submit"], button:not([type])');
recoveryForm.addEventListener('submit', event => {
  if (submitRecovery.disabled) event.preventDefault();
  submitRecovery.disabled = true;
});
window.addEventListener('pageshow', () => { submitRecovery.disabled = false; });
