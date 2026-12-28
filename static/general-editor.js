const generalSave = document.getElementById('general-save');
const generalStatus = document.getElementById('server-save-status');
if (generalData.state) {
  Object.assign(state, generalData.state);
  normalizeSavedPortions();
} else {
  state.goal = generalData.goal;
  state.notes = generalData.notes;
}
let generalSaving = false;
async function saveGeneral(approve = false) {
  if (generalSaving) return;
  if (approve && !document.getElementById('review-check')?.checked) {
    toast('Review the week and tick the confirmation first.');
    return;
  }
  generalSaving = true;
  generalSave.disabled = true;
  const workspace = document.getElementById('workspace');
  workspace.inert = true;
  generalStatus.textContent = 'Saving template…';
  try {
    const response = await fetch(location.pathname, {
      method: 'POST',
      headers: {'Content-Type':'application/json','X-CSRFToken':document.querySelector('[name=csrfmiddlewaretoken]').value},
      body: JSON.stringify({...state, approved:approve})
    });
    if (response.redirected) throw new Error('Sign in again to save this template.');
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Could not save template.');
    location.assign(data.url);
  } catch (error) {
    generalStatus.textContent = error.message;
    workspace.inert = false;
    generalSave.disabled = false;
    generalSaving = false;
  }
}
const renderGeneral = render;
render = function() {
  renderGeneral();
  if ($('#save')) $('#save').onclick = () => saveGeneral();
  if ($('#approve')) $('#approve').onclick = () => saveGeneral(true);
};
generalSave.onclick = () => saveGeneral();
render();
