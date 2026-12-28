(() => {
  const dialog=document.getElementById('custom-food-dialog');
  const form=dialog.querySelector('form');
  const fields=form.elements;
  const status=form.querySelector('[role=status]');
  document.addEventListener('click', e=>{
    const button=e.target.closest('[data-add-custom]');
    if (!button) return;
    form.reset();
    status.textContent='';
    fields.category.value=button.dataset.addCustom;
    dialog.querySelector('h2').textContent='Add food · '+fields.category.value;
    form.querySelector('[data-unit-weight]').hidden=true;
    fields.grams_per_unit.required=false;
    dialog.showModal();
    fields.name.focus();
  });
  fields.unit.addEventListener('change',()=>{
    const counted=fields.unit.value!=='g';
    form.querySelector('[data-unit-weight]').hidden=!counted;
    fields.grams_per_unit.required=counted;
    fields.quantity.value=counted?1:100;
  });
  form.querySelector('[data-cancel-food]').onclick=()=>dialog.close();
  form.addEventListener('submit',async e=>{
    e.preventDefault();
    const save=form.querySelector('[type=submit]');
    if (save.disabled) return;
    save.disabled=true;
    try {
      const response=await fetch(form.action,{method:'POST',body:new FormData(form)});
      const food=await response.json();
      if (!response.ok) throw new Error(food.error || 'Could not save food.');
      foods.push(food);
      if (filterFoods([food],{diet:state.diet}).length) {
        current().push({id:food.id,grams:food.portion,unit:food.defaultUnit});
        changed();
        toast('Food saved and added to '+state.meal.toLowerCase()+'.');
      } else {
        toast('Food saved. The current meal has a different food preference.');
      }
      dialog.close();
      render();
    } catch(error) {status.textContent=error.message;}
    finally {save.disabled=false;}
  });
})();
