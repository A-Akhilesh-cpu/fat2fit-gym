const selectPage = document.getElementById('select-page');
const boxes = Array.from(document.querySelectorAll('[data-select-member]'));
const counters = document.querySelectorAll('[data-selection-count]');

function updateSelection() {
  const count = boxes.filter(box => box.checked).length;
  selectPage.checked = count > 0 && count === boxes.length;
  selectPage.indeterminate = count > 0 && count < boxes.length;
  for (const counter of counters) counter.textContent = count + ' selected';
}

selectPage.addEventListener('change', () => {
  for (const box of boxes) box.checked = selectPage.checked;
  updateSelection();
});
for (const box of boxes) box.addEventListener('change', updateSelection);
window.addEventListener('pageshow', updateSelection);
document.getElementById('old-client-page-size').addEventListener('change', event => {
  event.target.form.requestSubmit();
});
