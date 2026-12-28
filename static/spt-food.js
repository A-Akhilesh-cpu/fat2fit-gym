(() => {
  const el = id => document.getElementById(id);
  const form = el('food-editor');
  if (!form) return;
  const read = id => JSON.parse(el(id).textContent);
  let days = read('week-data'), day = 0, saving = false;
  const previous = read('previous-data'), recipes = read('recipes-data');
  const units = ['g','ml','piece','cup','serving','tbsp','tsp'];
  const names = ['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
  const catalog = new Map();
  const normalize = s => s.trim().toLowerCase();
  const node = (tag, text) => {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    return n;
  };
  function button(text, act) {
    const b = node('button',text);
    b.type = 'button'; b.className = 'secondary'; b.onclick = act;
    return b;
  }
  function field(title,input) {
    const label = node('label',title); label.append(input); return label;
  }
  function numeric(value) {
    const n = node('input'); n.type='number'; n.min='0'; n.step='any'; n.value=value ?? ''; return n;
  }
  function options() {
    const opts = new Set([...Array.from(catalog.values(),f=>f.name),...recipes.map(r=>r.name)]);
    el('food-options').replaceChildren(...Array.from(opts,name=>new Option(name,name)));
  }
  fetch(form.dataset.catalog).then(r=>r.json()).then(foods=>{
    for (const f of foods) catalog.set(normalize(f.name),f);
    options();total();
  }).catch(()=>{});
  options();
  function total() {
    let sum=0,pending=0;
    for (const b of Object.values(days[day].meals)) for (const i of b.items) {
      if (i.kcal === '' || i.kcal == null) pending++;
      else sum+=Number(i.kcal);
    }
    const warnings=new Set(), foods=Array.from(catalog.values());
    const pref=(days[day].preference.trim() || el('food-pref').value).toLowerCase();
    for (const meal of Object.values(days[day].meals)) for (const item of meal.items) {
      const f=catalog.get(normalize(item.name));
      const matches=allergyMatches(f || {id:'custom',name:item.name},el('food-allergies').value,foods);
      if(matches.length)warnings.add(item.name+' · check '+matches.join(', '));
      if(f && ((pref==='vegan' && f.diet!=='vegan') ||
        (['vegetarian','veg','veg only'].includes(pref) && !['vegan','veg'].includes(f.diet))))warnings.add(item.name+' · check food preference');
    }
    el('meal-warning').textContent=Array.from(warnings).join(' / ');
    el('meal-warning').hidden=!warnings.size;
    el('day-kcal').textContent=Math.round(sum)+' kcal'+(pending?' · '+pending+' item(s) pending':'');
  }
  function estimate(item) {
    const key=normalize(item.name), q=Number(item.qty);
    if (!q) return '';
    const recipe=recipes.find(r=>normalize(r.name)===key && r.unit===item.unit);
    const f=catalog.get(key);
    if (recipe) return Math.round(q*recipe.kcal/recipe.quantity);
    if (f?.units?.[item.unit]) return Math.round(q*f.units[item.unit]*f.kcal/100);
    return '';
  }
  function renderItem(meal,item) {
    const row=node('div');row.className='food-item';
    const dish=node('input');dish.setAttribute('list','food-options');dish.maxLength=100;dish.value=item.name;
    const qty=numeric(item.qty),unit=node('select'),kcal=numeric(item.kcal);
    for (const u of units) unit.add(new Option(u,u));
    unit.value=item.unit; kcal.placeholder='Enter kcal';
    function recalc(){item.kcal=estimate(item);kcal.value=item.kcal;total();}
    dish.oninput=()=>{item.name=dish.value;recalc();};
    qty.oninput=()=>{item.qty=qty.value;recalc();};
    unit.onchange=()=>{item.unit=unit.value;recalc();};
    kcal.oninput=()=>{item.kcal=kcal.value;total();};
    const save=node('input');save.type='checkbox';save.checked=!!item.recipe;save.onchange=()=>item.recipe=save.checked;
    const recipe=field('Save this portion as a gym recipe',save);recipe.className='tick recipe-option';
    row.append(field('Dish',dish),field('Quantity',qty),field('Unit',unit),field('Calories (kcal)',kcal),
      button('Remove',()=>{meal.items.splice(meal.items.indexOf(item),1);markEdited();draw();}),recipe);
    return row;
  }
  function draw() {
    el('food-days').replaceChildren(...names.map((name,i)=>{
      const b=button(name,()=>{day=i;draw();});b.className=i===day?'':'secondary';b.setAttribute('aria-pressed',String(i===day));return b;
    }));
    el('day-pref').value=days[day].preference;
    el('copy-target').replaceChildren(...names.flatMap((name,i)=>i===day?[]:[new Option(name,String(i))]));
    const container=el('food-meals');container.replaceChildren();
    for (const [name,meal] of Object.entries(days[day].meals)) {
      const section=node('article');section.className='food-meal';
      const heading=node('div');heading.className='food-heading';
      const delivery=node('input');delivery.type='checkbox';delivery.checked=meal.deliver;
      delivery.onchange=()=>meal.deliver=delivery.checked;
      const tick=field('Gym delivers · lunch trip',delivery);tick.className='tick';
      heading.append(node('h3',name),tick);section.append(heading);
      for (const item of meal.items) section.append(renderItem(meal,item));
      section.append(button('+ Add item',()=>{
        meal.items.push({name:'',qty:1,unit:'serving',kcal:''});markEdited();draw();
        const sections=Array.from(el('food-meals').children);
        const inputs=sections.find(s=>s.querySelector('h3').textContent===name).querySelectorAll('input[list]');
        inputs[inputs.length-1].focus();
      }));
      container.append(section);
    }
    total();
  }
  el('day-pref').oninput=e=>{days[day].preference=e.target.value;total();};
  el('food-allergies').oninput=total;el('food-pref').onchange=total;
  el('copy-day').onclick=()=>{
    const target=Number(el('copy-target').value);
    if(!confirm('Replace meals and preference for '+names[target]+'?'))return;
    days[target]=structuredClone(days[day]);day=target;markEdited();draw();
  };
  if(previous) el('copy-week').onclick=()=>{
    if(confirm('Replace the meals in this editor with last week’s meals?')){
      days=structuredClone(previous);markEdited();draw();
    }
  };
  function markEdited() {
    el('preview-box').hidden=true;
    el('unsaved-note').hidden = false;
  }
  form.addEventListener('input', event => {
    if (event.target.id !== 'copy-target') markEdited();
  });
  async function save(action) {
    if (saving)return;
    saving=true; const status=el('food-status');
    const data={days,preference:el('food-pref').value,allergies:el('food-allergies').value,
      address:el('food-address').value,contact:el('food-contact').value,revision:Number(form.dataset.revision),action};
    const controls=Array.from(form.querySelectorAll('button,input,select')).filter(n=>!n.disabled);
    controls.forEach(n=>n.disabled=true);status.textContent='Saving…';
    try {
      const response=await fetch(location.href,{method:'POST',headers:{'Content-Type':'application/json',
        'X-CSRFToken':form.querySelector('[name=csrfmiddlewaretoken]').value},body:JSON.stringify(data)});
      const result=await response.json();
      if(!response.ok)throw new Error(result.error||'Could not save.');
      form.dataset.revision=result.revision;el('unsaved-note').hidden=true;
      for(const d of days)for(const b of Object.values(d.meals))for(const i of b.items)if(i.recipe){
        const record={name:i.name,quantity:Number(i.qty),unit:i.unit,kcal:Number(i.kcal)};
        const index=recipes.findIndex(r=>normalize(r.name)===normalize(i.name)&&r.unit===i.unit);
        if(index<0)recipes.push(record);else recipes[index]=record;
        delete i.recipe;
      }
      options();draw();
      el('draft').hidden=result.confirmed;el('confirm').textContent=result.confirmed?'Confirm changes':'Confirm weekly plan';
      const box=el('preview-box');
      for(const key of ['wa','email']){
        const link=box.querySelector('.meal-'+key);
        link.hidden=!result.share[key];
        link.href=result.share[key]||'';
      }
      box.querySelector('.meal-actions small').hidden=Boolean(result.share.wa||result.share.email);
      box.hidden=!result.confirmed;el('weekly-preview').textContent=result.preview;
      status.textContent=result.confirmed?'Plan confirmed. Delivery list updated.':'Draft saved.';
    }catch(err){status.textContent=err.message||'Could not save. Try again.';}
    finally{controls.forEach(n=>n.disabled=false);saving=false;}
  }
  form.onsubmit=e=>{e.preventDefault();save('confirm');};
  el('draft').onclick=()=>save('draft');draw();
})();
