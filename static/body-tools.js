const formula = document.querySelector('#id_sex');
const hips = document.querySelector('#id_hips');
function updateHipField() {
  const show = formula.value === 'female';
  hips.disabled = !show;
  hips.required = show;
  hips.closest('.field').hidden = !show;
  hips.closest('.field').style.display = show ? '' : 'none';
}
formula.addEventListener('change', updateHipField);
updateHipField();
