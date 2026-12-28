document.querySelectorAll('select[name="trainer"],select[name$="-trainer"]').forEach(select => {
  if (!select.closest('.field') || !select.options.length || select.options[0].text !== 'Unassigned') return;
  const search = document.createElement('input');
  search.type = 'search';
  search.placeholder = 'Search trainer by name or ID';
  search.setAttribute('aria-label', search.placeholder);
  const choices = Array.from(select.options).slice(1);
  function filter() {
    const term = search.value.trim().toLowerCase();
    const matches = choices.filter(option => option.text.toLowerCase().includes(term));
    const current = select.value;
    select.replaceChildren(select.options[0], ...matches);
    select.value = matches.some(option => option.value === current) ? current : '';
    search.setCustomValidity(term && !select.value ? 'Choose a matching trainer or clear the search.' : '');
  }
  search.addEventListener('input', filter);
  select.addEventListener('change', () => {search.value = ''; filter();});
  if (choices.length) select.before(search);
  else select.options[0].text = 'Unassigned — no active trainers';
});
const category = document.querySelector('select#id_category');
const sessions = document.getElementById('id_session_limit');
function togglePlanField(input, visible) {
  const wrapper = input.closest('.field');
  wrapper.hidden = !visible;
  wrapper.style.display = visible ? '' : 'none';
  input.disabled = !visible;
  input.required = visible;
}
if (category && sessions) {
  const days = document.getElementById('id_days');
  function updateCategory() {
    const spt = category.value === 'spt';
    togglePlanField(sessions, spt);
    togglePlanField(days, !spt);
    sessions.min = '1';
    if (spt && sessions.value === '0') sessions.value = '';
  }
  category.addEventListener('change', updateCategory);
  window.addEventListener('pageshow', updateCategory);
  updateCategory();
}
document.querySelectorAll('[data-remove-sub]').forEach(button => {
  const panel = document.getElementById(button.getAttribute('aria-controls'));
  function toggle() {
    panel.hidden = !panel.hidden;
    button.setAttribute('aria-expanded', String(!panel.hidden));
    if (panel.hidden) {
      panel.querySelector('form').reset();
      button.focus();
    } else panel.querySelector('[name=reason]').focus();
  }
  button.addEventListener('click', toggle);
  panel.querySelector('[data-close-sub]').addEventListener('click', toggle);
});
const prices=document.getElementById('plan-prices');
if(prices){
  const entries=JSON.parse(prices.textContent);
  document.querySelectorAll('select[name="plan"],select[name$="-plan"]').forEach(select=>{
    const section = select.closest('[data-package]') || select.form;
    const months = document.getElementById(select.id.replace(/plan$/, 'months'));
    const selected = () => entries.find(item => String(item.id) === select.value);
    const units = plan => plan?.monthlyPT && months ? (months.validity.valid ? months.valueAsNumber : 0) : 1;
    const total = plan => Math.round(Number(plan.price) * 100) * units(plan) / 100;
    if (months) {
      const showMonths = () => togglePlanField(months, Boolean(selected()?.monthlyPT));
      select.addEventListener('change', showMonths);
      window.addEventListener('pageshow', showMonths);
      showMonths();
    }
    const trainer = document.getElementById(select.id.replace(/plan$/, 'trainer'));
    if (trainer) {
      const field = trainer.closest('.field');
      function showTrainer() {
        const show = entries.some(item => String(item.id) === select.value && item.coached);
        field.hidden = !show;
        field.style.display = show ? '' : 'none';
        trainer.disabled = !show;
        const search = field.querySelector('input[type="search"]');
        if (search) search.disabled = !show;
      }
      select.addEventListener('change', showTrainer);
      window.addEventListener('pageshow', showTrainer);
      showTrainer();
    }
    const end = section?.querySelector('[data-package-end]');
    if (end) {
      const start = section.querySelector('[name="start"],[name$="-start"]');
      const noExpiry = section.querySelector('[data-no-expiry]');
      const coverage = document.getElementById('gt-coverage');
      const note = document.createElement('small');
      note.setAttribute('aria-live','polite');
      end.after(note);
      function updateEnd() {
        note.textContent = '';
        const plan = entries.find(entry => String(entry.id) === select.value);
        const date = start.valueAsDate;
        const preview = document.querySelector('[data-pt-preview]');
        if (preview) {
          preview.hidden = !plan?.gt;
          const output = preview.querySelector('p');
          const {expiry, today, remaining} = preview.dataset;
          if (!date || start.value <= expiry || start.value > today) {
            output.textContent = 'Choose a date after GT expiry, up to today.';
          } else {
            const elapsed = (Date.parse(today) - date.getTime()) / 86400000;
            const left = Math.max(0, Number(remaining) - Math.min(elapsed, plan.days));
            output.textContent = left + ' PT days remaining today after renewal. ' +
              (elapsed >= plan.days && left ? 'This GT period has already ended. PT will remain paused.' :
              'PT days count from the selected GT start date.');
          }
        }
        end.value = '';
        if (noExpiry) {
          end.hidden = Boolean(plan && !plan.days);
          noExpiry.hidden = !end.hidden;
        }
        if (date && plan?.days && units(plan)) {
          const days = plan.days * units(plan);
          if (plan.monthlyPT && coverage) {
            const day = 86400000;
            let next = date.getTime(), remaining = days;
            for (const [from, to] of JSON.parse(coverage.textContent)) {
              const first = Date.parse(from), last = Date.parse(to);
              if (last < next) continue;
              if (remaining === days && first > next) break;
              next = Math.max(next, first);
              const count = Math.min(remaining, (last - next) / day + 1);
              next += count * day;
              remaining -= count;
              if (!remaining) break;
            }
            if (remaining) {
              note.textContent = remaining === days ? 'Add or renew GT for this start date.' :
                remaining + ' PT days will pause until GT is renewed.';
              return;
            }
            end.valueAsDate = new Date(next - day);
          } else {
            date.setUTCDate(date.getUTCDate() + days - 1);
            end.valueAsDate = date;
          }
        }
      }
      months?.addEventListener('input', updateEnd);
      start.addEventListener('input', updateEnd);
      start.addEventListener('change', updateEnd);
      window.addEventListener('pageshow', updateEnd);
      select.addEventListener('change', updateEnd);
      updateEnd();
    }
    const price = document.getElementById(select.id.replace(/plan$/, 'price'));
    const reason = document.getElementById(select.id.replace(/plan$/, 'reason'));
    if (price && reason) {
      const label = reason.labels[0];
      const star = label.querySelector('.required') || document.createElement('span');
      star.className = 'required';
      star.textContent = ' *';
      function syncReason() {
        const plan = entries.find(item => String(item.id) === select.value);
        reason.required = Boolean(plan && price.value !== '' && Number(price.value) !== total(plan));
        if (reason.required) label.append(star);
        else star.remove();
      }
      price.addEventListener('input', syncReason);
      price.addEventListener('change', syncReason);
      window.addEventListener('pageshow', syncReason);
      syncReason();
    }
    function updatePrice() {
      const plan = selected();
      if (price) {
        price.value = plan && units(plan) ? total(plan) : '';
        price.dispatchEvent(new Event('input', {bubbles:true}));
      }
    }
    select.addEventListener('change', updatePrice);
    months?.addEventListener('input', updatePrice);
  });
}
document.querySelectorAll('[data-package]').forEach(section=>{
  const toggle=section.querySelector('input[type="checkbox"]');
  const fields=section.querySelector('fieldset');
  const balance=section.querySelector('[data-balance]');
  const price=section.querySelector('[name$="-price"]');
  const paid=section.querySelector('[name$="-paid"]');
  const due=section.querySelector('[name$="-due_date"]');
  const promise = document.getElementById('id_promised_date');
  if (promise) {
    let autoDate = '';
    function copyDate() {
      if (!due.value || due.value === autoDate) {
        autoDate = promise.value;
        due.value = autoDate;
      }
    }
    promise.addEventListener('input', copyDate);
    toggle.addEventListener('change', copyDate);
    copyDate();
  }
  function update(){
    fields.disabled=!toggle.checked;fields.hidden=!toggle.checked;
    const amount=Math.round(Number(price.value)*100)-Math.round(Number(paid.value)*100);
    balance.textContent=price.value===''?'Choose a package':(amount<0?'Received amount exceeds price':new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR'}).format(amount/100));
    due.required=toggle.checked && amount>0;
  }
  toggle.addEventListener('change',update);price.addEventListener('input',update);paid.addEventListener('input',update);update();
});
document.querySelector('#print-result, #print-receipt')?.addEventListener('click',()=>window.print());
const voice=document.getElementById('play-warning');
if(voice){voice.addEventListener('click',()=>{if(!('speechSynthesis' in window)){voice.textContent='Voice unavailable — read the warning above';return;}speechSynthesis.cancel();const message=new SpeechSynthesisUtterance(voice.dataset.warning);message.lang='en-IN';message.rate=.9;speechSynthesis.speak(message);});}

const enableVoice=document.getElementById('enable-voice');
function speak(text){if(!('speechSynthesis' in window))return false;const utterance=new SpeechSynthesisUtterance(text);utterance.lang='en-IN';speechSynthesis.speak(utterance);return true;}
if(enableVoice){enableVoice.addEventListener('click',()=>{if(speak('Voice warnings enabled')){sessionStorage.setItem('gymVoice','on');enableVoice.textContent='Voice warnings enabled';}else{enableVoice.textContent='Voice unavailable on this browser';}});if(sessionStorage.getItem('gymVoice')==='on')enableVoice.textContent='Voice enabled — click to test';}
if(voice && sessionStorage.getItem('gymVoice')==='on')speak(voice.dataset.warning);

// Keep the owner informed during network-backed saves and prevent double clicks.
document.querySelectorAll('form[data-save-feedback]').forEach(form => {
  form.addEventListener('submit', event => {
    if (event.defaultPrevented || !form.checkValidity()) return;
    if (form.dataset.saving === '1') { event.preventDefault(); return; }
    form.dataset.saving = '1';
    const button = event.submitter;
    if (button && !button.name) {
      button.dataset.originalText = button.textContent;
      button.textContent = 'Saving... please wait';
      button.disabled = true;
    }
    form.setAttribute('aria-busy', 'true');
  });
});
window.addEventListener('pageshow', () => {
  document.querySelectorAll('form[data-saving]').forEach(form => {
    delete form.dataset.saving;
    form.removeAttribute('aria-busy');
    form.querySelectorAll('[data-original-text]').forEach(button => {
      button.textContent = button.dataset.originalText; button.disabled = false;
    });
  });
});

function focusRecordField() {
  if (!/^#(promise-\d+|id_blood_group)$/.test(location.hash)) return;
  const target = document.getElementById(location.hash.slice(1));
  if (!target) return;
  if (target.tagName === 'DETAILS') target.open = true;
  (target.querySelector('input[type=date]') || target).focus({preventScroll:true});
  target.scrollIntoView({block:'center'});
}
window.addEventListener('hashchange', focusRecordField);
window.addEventListener('pageshow', event => {
  if (event.persisted && document.getElementById('record-alerts')) location.reload();
  else focusRecordField();
});

const sidebar = document.getElementById('workspace-menu');
if (sidebar) {
  const nav = sidebar.querySelector('nav');
  const close = sidebar.querySelector('.menu-toggle');
  document.querySelector('.menu-open')?.remove();
  const brand = sidebar.querySelector('.brand a');
  brand.before(document.createElement('span'));
  brand.previousElementSibling.className = 'brand-logo-slot';
  brand.parentElement.append(close);
  for (const link of nav.querySelectorAll('a')) {
    const label = document.createElement('span');
    const count = link.querySelector('.record-count');
    label.textContent = link.textContent.trim();
    if (count) {
      label.textContent = 'Alerts ';
      label.append(count);
    }
    link.replaceChildren(label);
    link.title = label.textContent;
    link.setAttribute('aria-label', label.textContent);
  }
  const groups = [
    ['Members', ['/members/', '/members/new/', '/new-clients/', '/old-clients/', '/feedback/', '/feedback/new/']],
    ['Leads & follow-ups', ['/leads/', '/leads/new/', '/reminders/']],
    ['Gym operations', ['/attendance/', '/trainers/', '/holidays/', '/lockers/']],
    ['Training', ['/personal-training/', '/spt/']],
    ['Nutrition', ['/diet-plan/', '/food-for-spt/', '/body-calculators/']],
    ['Memberships & finance', ['/plans/', '/payments/', '/reports/']],
    ['About', ['/about/', '/about/edit/']],
    ['Management', ['/settings/', '/staff/shifts/', '/staff/', '/audit/', '/backups/', '/status/']],
  ];
  const memberList = nav.querySelector('a[href="/members/"]');
  if (memberList) {
    memberList.firstElementChild.textContent = 'All members';
    memberList.setAttribute('aria-label', 'All members');
    memberList.title = 'All members';
    for (const [status, title] of [['active', 'Active members'], ['inactive', 'Inactive members'], ['none', 'Awaiting package']]) {
      const link = memberList.cloneNode(true);
      link.search = '?status=' + status;
      link.firstElementChild.textContent = title;
      link.setAttribute('aria-label', title);
      link.title = title;
      nav.append(link);
    }
  }
  const links = [...nav.querySelectorAll('a')];
  const status = new URLSearchParams(location.search).get('status');
  const navPath = location.pathname === '/whatsapp/' ? '/settings/' : location.pathname;
  const candidates = links.filter(link => navPath.startsWith(link.pathname));
  const active = candidates.find(link => link.search && new URLSearchParams(link.search).get('status') === status)
    || candidates.filter(link => !link.search).sort((a, b) => b.pathname.length - a.pathname.length)[0];
  if (active) {
    active.classList.add('current');
    active.setAttribute('aria-current', 'page');
  }
  nav.querySelector('.nav-label')?.remove();
  for (const [title, paths] of groups) {
    const children = paths.flatMap(path => links.filter(link => link.pathname === path));
    if (!children.length) continue;
    const group = document.createElement('details');
    group.name = 'workspace-sections';
    const summary = document.createElement('summary');
    summary.textContent = title;
    summary.title = title;
    summary.style.setProperty('--group-icon', getComputedStyle(children[0]).getPropertyValue('--nav-icon'));
    group.append(summary, ...children);
    nav.insertBefore(group, nav.querySelector('[data-contact]'));
    group.open = children.includes(active);
    summary.addEventListener('click', event => {
      if (document.body.classList.contains('menu-closed')) {
        event.preventDefault();
        close.click();
        group.open = true;
      }
    });
  }
  function read(key) {
    try { return sessionStorage.getItem('gym.menu.' + key); } catch { return null; }
  }
  function write(key, value) {
    try { sessionStorage.setItem('gym.menu.' + key, value); } catch { /* Storage may be disabled. */ }
  }
  function restorePosition() {
    sidebar.scrollTop = Number(read('top')) || 0;
    nav.scrollLeft = Number(read('left')) || 0;
  }
  function savePosition() {
    if (document.body.classList.contains('menu-closed')) return;
    if (sidebar.scrollHeight > sidebar.clientHeight) write('top', sidebar.scrollTop);
    if (nav.scrollWidth > nav.clientWidth) write('left', nav.scrollLeft);
  }
  const phone = matchMedia('(max-width:760px)');
  const trigger = document.createElement('button');
  trigger.type = 'button';
  trigger.className = 'quick-icon phone-menu';
  trigger.setAttribute('aria-label', 'Open navigation');
  trigger.setAttribute('aria-controls', sidebar.id);
  trigger.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5h18M3 12h18M3 19h18"/></svg>';
  const main = document.querySelector('main');
  (main.querySelector('.quick-tools') || main).prepend(trigger);
  const shade = document.createElement('div');
  shade.className = 'phone-shade';
  sidebar.before(shade);
  function setClosed(closed) {
    const drawer = phone.matches && !closed;
    shade.hidden = !drawer;
    main.inert = drawer;
    trigger.hidden = !phone.matches;
    trigger.setAttribute('aria-expanded', String(drawer));
    document.body.classList.toggle('menu-closed', closed);
    close.setAttribute('aria-expanded', String(!closed));
    close.title = closed ? 'Expand sidebar' : 'Collapse sidebar';
    close.setAttribute('aria-label', close.title);
    if (!closed) restorePosition();
  }
  function resetMenu() { setClosed(phone.matches || read('closed') === 'yes'); }
  resetMenu();
  phone.addEventListener('change', resetMenu);
  trigger.addEventListener('click', () => { setClosed(false); close.focus(); });
  shade.addEventListener('click', () => close.click());
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !shade.hidden) close.click();
  });
  sidebar.addEventListener('scroll', savePosition, {passive:true});
  nav.addEventListener('scroll', savePosition, {passive:true});
  window.addEventListener('pagehide', savePosition);
  window.addEventListener('pageshow', () => resetMenu());
  close.addEventListener('click', () => {
    const closed = !document.body.classList.contains('menu-closed');
    savePosition();
    if (!phone.matches) write('closed', closed ? 'yes' : 'no');
    setClosed(closed);
    if (phone.matches && closed) trigger.focus();
  });
}

const memberFilters = document.getElementById('member-filters');
if (memberFilters) {
  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'secondary phone-filters';
  const update = () => {
    const open = memberFilters.classList.contains('show-filters');
    const count = [...memberFilters.querySelectorAll('select,input[type=month]')]
      .filter(field => field.value && !(field.name === 'section' && field.value === 'all')).length;
    toggle.textContent = open ? 'Hide filters' : 'Filters' + (count ? ' (' + count + ')' : '');
    toggle.setAttribute('aria-expanded', String(open));
  };
  toggle.onclick = () => { memberFilters.classList.toggle('show-filters'); update(); };
  memberFilters.addEventListener('change', update);
  memberFilters.querySelector('.actions').prepend(toggle);
  update();
}

document.addEventListener('click', event => {
  const cancel = event.target.closest('[data-cancel-lead]');
  if (cancel) {
    const panel = cancel.closest('details');
    panel.open = false;
    panel.querySelector('summary').focus();
  }
});
