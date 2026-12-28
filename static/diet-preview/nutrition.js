function scale(value, grams) { return Number.isFinite(value) ? value * grams / 100 : null; }
function totals(rows) {
 const result={kcal:0,protein:0,carbs:0,fat:0,fibre:0};
 for (const key of Object.keys(result)) {
   const known=rows.map(row=>scale(row.food[key],row.grams)).filter(Number.isFinite);
   if(rows.length && (!known.length || (key==='kcal' && known.length<rows.length))) result[key]=null;
   else result[key]=known.reduce((a,b)=>a+b,0);
 }
 return result;
}
function filterFoods(foods,{query='',groups=[],focus=[],diet='all'}={}) {
 const search=query.trim().toLowerCase();
 return foods.filter(f=>(f.name+' '+f.detail).toLowerCase().includes(search)
  && (!groups.length||f.groups.some(g=>groups.includes(g)))
  && (!focus.length||f.tags.some(t=>focus.includes(t)))
  && (diet==='all'||f.diet==='vegan'||diet==='egg'&&['veg','egg'].includes(f.diet)||diet==='veg'&&f.diet==='veg'));
}
function portionGrams(food,unit,quantity){
 const factor=food.units[unit],grams=quantity*factor;
 if(!factor||!Number.isFinite(quantity)||quantity<=0||!Number.isFinite(grams)||grams>1000)throw new Error('Invalid portion');
 return grams;
}
function portionText(food,row){
 const unit=food.units[row.unit]?row.unit:'g',amount=row.grams/food.units[unit];
 const number=n=>Number(n.toFixed(3));
 return unit==='g'?`${number(row.grams)} g`:`${number(amount)} ${unit}${unit==='piece'&&amount!==1?'s':''} (${number(row.grams)} g)`;
}
function allergyMatches(food,notes,catalogue,visited=new Set()){
 if(!food||visited.has(food.id))return [];
 visited.add(food.id);
 const words=s=>String(s||'').toLowerCase().replace(/[^a-z0-9]+/g,' ').trim();
 const text=words(notes),contains=(text,term)=>(' '+text+' ').includes(' '+term+' ');
 if(!text)return [];
 const matches=[];
 const milkTerms=['milk','dairy','paalu','palu','lactose'];
 if(milkTerms.some(t=>contains(text,t))&&(food.groups?.includes('Dairy')||food.id==='ghee'))matches.push('milk / dairy');
 for(const term of String(notes).split(/[,;\n]+/).map(words).filter(Boolean)){
  const name=words(food.name);
  if(contains(name,term))matches.push(term);
 }
 for(const ingredient of food.recipe?.ingredients||[]){
  matches.push(...allergyMatches(catalogue.find(f=>f.id===ingredient.id),notes,catalogue,visited));
 }
 return [...new Set(matches)];
}
if(typeof module!=='undefined') module.exports={scale,totals,filterFoods,portionGrams,portionText,allergyMatches};
