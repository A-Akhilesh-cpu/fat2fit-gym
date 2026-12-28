// V1 persistence adapter. The standalone food builder remains reusable.
let saveAttempt = null;
let approvedCopy = null;

async function downloadWeek(button) {
  const payload = approvedCopy ? {id:approvedCopy.id} : {state:persistentPlan(false)};
  const filename = 'Diet-' + state.start + '.pdf';
  button.disabled=true;
  try {
    const res=await fetch('/diet-plan/pdf/', {method:'POST',
      headers:{'Content-Type':'application/json','X-CSRFToken':csrfToken},
      body:JSON.stringify(payload)});
    if (!res.ok || res.headers.get('Content-Type')!=='application/pdf') {
      throw new Error('Check your login and plan details, then retry.');
    }
    const a=document.createElement('a');
    a.href=URL.createObjectURL(await res.blob());
    a.download=filename;
    const previous=document.getElementById('open-week-pdf');
    if(previous){URL.revokeObjectURL(previous.href);previous.remove();}
    const preview=document.createElement('a');
    preview.id='open-week-pdf';
    preview.href=a.href;
    preview.target='_blank';
    preview.rel='noopener';
    preview.textContent='Open PDF in a new tab';
    preview.style.cssText='display:block;margin-top:1rem;text-align:center';
    button.parentElement.after(preview);
    document.body.append(a);
    a.click();
    a.remove();
  } catch (err) {toast(err.message);}
  finally {button.disabled=false;}
}
let savingPlan = false;
let loadingPlan = false;
const serverStatus = document.getElementById('server-save-status');
const serverSave = document.getElementById('server-save');
const memberHistory = document.getElementById('member-plan-history');
const ownerCanApprove = dietRoot.dataset.canApprove === 'yes';
const csrfToken = dietRoot.querySelector('[name=csrfmiddlewaretoken]').value;

function persistentPlan(approved) {
  const plan = {};
  for (const key of ['start','weight','diet','goal','activity','allergies','targets','week','notes']) {
    plan[key] = structuredClone(state[key]);
  }
  plan.memberKey = members[state.member].key;
  plan.approved = approved;
  return plan;
}

async function saveToGym(approve = false) {
  if (savingPlan || loadingPlan || !members[state.member]) return;
  if (approve && (!ownerCanApprove || !document.getElementById('review-check')?.checked)) {
    toast('Owner: review the plan and tick the confirmation first.'); return;
  }
  const snapshot = persistentPlan(approve);
  const signature = JSON.stringify(snapshot);
  // Keep the same key after a network failure so retrying cannot create duplicates.
  if (!saveAttempt || saveAttempt.signature !== signature) {
    saveAttempt = {signature, key: crypto.randomUUID()};
  }
  savingPlan = true;
  serverSave.disabled = true;
  serverStatus.textContent = 'Saving to gym records…';
  try {
    const response = await fetch('/diet-plan/save/', {method:'POST', credentials:'same-origin',
      headers:{'Content-Type':'application/json','X-CSRFToken':csrfToken},
      body:JSON.stringify({request_key:saveAttempt.key,state:snapshot})});
    if (response.redirected) throw new Error('Sign in again, then retry. Your open draft is still here.');
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Could not save. Please check your access and retry.');
    // Do not approve new edits made while a save was in progress.
    const current = persistentPlan(approve);
    const unchanged = JSON.stringify(current) === signature;
    if (unchanged) {
      state.approved = data.approved;
      approvedCopy = data.approved ? data : null;
    }
    render();
    serverStatus.textContent = unchanged
      ? `${approve?'Approved plan':'Draft'} saved to gym records · Version #${data.id}.`
      : `Earlier version #${data.id} saved. Current changes are unsaved — save again to keep them.`;
    if (unchanged && data.approved) {
      const link = document.createElement('a');
      link.href = '/diet-plan/history/' + encodeURIComponent(data.id) + '/';
      link.target = '_top';
      link.textContent = 'View saved plan';
      serverStatus.append(' ', link);
    }
    toast('Saved permanently. Previous versions are unchanged.');
  } catch (error) {
    serverStatus.textContent = error.message || 'Save failed. Keep this page open and retry.';
    toast('Not saved to gym records. Please retry.');
  } finally {
    savingPlan = false;
    serverSave.disabled = !members.length;
  }
}

const builderRender = render;
render = function() {
  const preview=document.getElementById('open-week-pdf');
  if (preview) URL.revokeObjectURL(preview.href);
  builderRender();
  const download = document.getElementById('download');
  if (download) download.onclick = () => downloadWeek(download);
  const share = document.getElementById('share-plan');
  if (share && approvedCopy && state.approved) {
    const link = approvedCopy.contact;
    const hint = document.getElementById('share-hint');
    if (link && (link.startsWith('https://wa.me/') || link.startsWith('mailto:'))) {
      if (link.startsWith('mailto:')) share.textContent='Email';
      const params = new URL(link).searchParams;
      document.querySelector('.whatsapp .bubble').textContent=params.get('text') || params.get('body');
      document.querySelector('.whatsapp').previousElementSibling.textContent='Message preview';
      share.disabled=false;
      hint.textContent='Open the approved plan link in a draft, then press Send.';
      share.onclick=()=>window.open(link, '_blank', 'noopener,noreferrer');
    } else hint.textContent='Add a valid WhatsApp number or email to share.';
  }
  const key = members[state.member]?.key;
  memberHistory.href = '/diet-plan/history/' + (key ? '?member='+encodeURIComponent(key) : '');
  serverSave.disabled = !key || savingPlan || loadingPlan;
  if (document.getElementById('save')) document.getElementById('save').onclick = () => saveToGym(false);
  const approve = document.getElementById('approve');
  if (approve) {
    approve.onclick = () => saveToGym(true);
    if (!ownerCanApprove) {approve.disabled = true; approve.textContent = 'Owner approval required';}
  }
};
const builderChanged = changed;
changed = function() {approvedCopy=null; builderChanged(); serverStatus.textContent='Unsaved changes — save to keep this version.';};
serverSave.onclick = () => saveToGym(false);
document.getElementById('new-member-plan').onclick = () => {
  if (!confirm('Start a new week for this member? Save any unsaved changes first.')) return;
  const selected = state.member;
  state = fresh(); state.member = selected; state.memberKey = members[selected]?.key;
  state.weight = members[selected]?.weight || 0;
  query = ''; selectedGroups = []; saveAttempt = null;
  changed(); render();
};

async function loadRequestedPlan() {
  const params = new URLSearchParams(location.search);
  const requested = params.get('plan');
  const memberKey = params.get('member');
  if (!requested && !memberKey) {state.approved=false; render(); return;}
  loadingPlan = true;
  document.getElementById('workspace').inert = true;
  document.querySelectorAll('[data-step]').forEach(button=>button.disabled=true);
  document.getElementById('new-member-plan').disabled=true;
  serverSave.disabled = true;
  try {
    if (requested) {
      const response = await fetch('/diet-plan/saved/'+encodeURIComponent(requested)+'/', {credentials:'same-origin'});
      if (!response.ok || response.redirected) throw new Error('Saved plan could not be opened. Check your login and try again.');
      const data = await response.json();
      const index = members.findIndex(m=>m.key===data.state.memberKey);
      if (index<0) throw new Error('This member is archived or unavailable. View the saved version in history.');
      if (data.state.week.some(day=>Object.values(day).some(rows=>rows.some(row=>!foods.some(f=>f.id===row.id))))) {
        throw new Error('A food in this plan is no longer in the catalogue. View the original in history.');
      }
      state = {...fresh(),...data.state,member:index,approved:false,step:0};
      normalizeSavedPortions();
      serverStatus.textContent='Opened version #'+data.id+' as an editable draft. Review current food values before saving a new version.';
    } else {
      const index = members.findIndex(m=>m.key===memberKey);
      if (index<0) throw new Error('Member is unavailable.');
      state=fresh(); state.member=index; state.memberKey=memberKey; state.weight=members[index].weight;
    }
    loadingPlan=false;
    document.getElementById('workspace').inert=false;
    document.querySelectorAll('[data-step]').forEach(button=>button.disabled=false);
    document.getElementById('new-member-plan').disabled=false;
    render();
  } catch (error) {
    serverStatus.textContent=error.message;
    document.getElementById('workspace').innerHTML='<section class="card"><h2>Unable to open this plan</h2><p>Return to saved plan history to view the original.</p></section>';
    serverSave.disabled=true;
    document.querySelectorAll('[data-step]').forEach(button=>button.disabled=true);
    document.getElementById('new-member-plan').disabled=true;
  }
}
loadRequestedPlan();
