const root = document.querySelector('[data-flipbook]');
const find = selector => root.querySelector(selector);
const stage = find('.book-stage'), canvas = find('canvas'), ctx = canvas.getContext('2d');
const status = find('[role=status]'), prev = find('[data-prev]'), next = find('[data-next]');
const reduce = matchMedia('(prefers-reduced-motion: reduce)');
const cache = new Map();
let pdf, ratio, width, height, pageW, pageH, spreads, index = 0, single, turn, drag, frame;
function fail() {
  status.hidden = false;
  status.textContent = 'Unable to display the brochure. Download the PDF above.';
}
async function raster(n) {
  const page = await pdf.getPage(n);
  const raw = page.getViewport({scale:1});
  const view = page.getViewport({scale: Math.min(1600/raw.height, 1500/raw.width)});
  const sheet = document.createElement('canvas');
  sheet.width = Math.ceil(view.width); sheet.height = Math.ceil(view.height);
  await page.render({canvas:sheet, canvasContext:sheet.getContext('2d'), viewport:view}).promise;
  page.cleanup();
  return sheet;
}
function preload() {
  const near = spreads.slice(Math.max(0,index-1),index+2).flat().filter(Boolean);
  for (const n of cache.keys()) if (!near.includes(n)) cache.delete(n);
  for (const n of near) if (!cache.has(n)) {
    cache.set(n,null);
    raster(n).then(sheet => {
      if (cache.has(n)) { cache.set(n,sheet); draw(); }
    }).catch(fail);
  }
  draw();
}
function resize() {
  const current = spreads?.[index].find(Boolean) || 1;
  cancelAnimationFrame(frame); turn = drag = null;
  width = stage.clientWidth; height = stage.clientHeight;
  if (!width || !height) return;
  const scale = Math.min(devicePixelRatio || 1, 2.5, 3000/Math.max(width,height));
  canvas.width = Math.round(width*scale); canvas.height = Math.round(height*scale);
  ctx.setTransform(scale,0,0,scale,0,0);
  single = width < 610 || pdf.numPages === 1;
  pageW = Math.min((width-28)/(single?1:2), (height-24)*ratio);
  pageH = pageW/ratio;
  spreads = [[0,1]];
  for (let n=2; n<=pdf.numPages; n+=single?1:2)
    spreads.push(single?[0,n]:[n,n<pdf.numPages?n+1:0]);
  index = spreads.findIndex(pair => pair.includes(current));
  preload();
}
function spine(pair) {
  return width/2 + (!pair[0] ? -pageW/2 : !pair[1] ? pageW/2 : 0);
}
function shade(x,w,a,b) {
  const gradient=ctx.createLinearGradient(x,0,x+w,0);
  gradient.addColorStop(0,'rgba(0,0,0,'+a+')'); gradient.addColorStop(1,'rgba(0,0,0,'+b+')');
  ctx.fillStyle=gradient; ctx.fillRect(x,-pageH/2,w,pageH);
}
function flat(n,x,side,fold) {
  const sheet=cache.get(n);
  if (!sheet) return;
  const left=side<0?x-pageW:x;
  ctx.save();ctx.shadowColor='#0009'; ctx.shadowBlur=18;ctx.shadowOffsetY=6;
  ctx.fillStyle='#fff';ctx.fillRect(left,-pageH/2,pageW,pageH);ctx.restore();
  ctx.drawImage(sheet,left,-pageH/2,pageW,pageH);
  if (fold) shade(x,pageW*side*.16,.28,0);
}
// Project a flexible leaf in narrow vertical strips. The outer edge lags
// the spine, so the curve and its highlight move across the turning page.
function curl(front,back,x,side,t) {
  const bend=Math.sin(Math.PI*t);
  const strips=Math.max(110,Math.ceil(pageW*.65));
  const outside=t>.5;
  const sheet=cache.get(outside?back:front);
  if (!sheet) return;
  const start=outside?strips:0;
  function point(u) {
    // Both faces meet edge-on at half turn, also the end of a mobile swipe.
    const angle=Math.PI*t - .5*u*bend*Math.cos(Math.PI*t);
    return [x+side*pageW*u*Math.cos(angle),pageH*(1+.056*u*Math.sin(angle))];
  }
  for(let j=0;j<strips;j++){
    const i=outside?start-j-1:j, u=i/strips;
    const [x0,h]=point(u), [x1]=point((i+1)/strips);
    const left=Math.min(x0,x1), w=Math.abs(x1-x0)+.6;
    const sx=(x1>x0?i:strips-1-i)*sheet.width/strips;
    ctx.drawImage(sheet,sx,0,sheet.width/strips,sheet.height,left,-h/2,w,h);
    const light=bend*(.32*Math.cos(Math.PI*u*1.4)+.19);
    ctx.fillStyle=light>0?'rgba(0,0,0,'+light+')':'rgba(255,255,255,'+(-light)+')';
    ctx.fillRect(left,-h/2,w,h);
  }
}
function ready(i) {return spreads[i]?.every(n=>!n||cache.get(n));}
function draw() {
  const here=spreads[index];
  if (!ready(index)) return;
  status.hidden=true;
  prev.disabled=!!turn||!ready(index-1); next.disabled=!!turn||!ready(index+1);
  find('output').textContent=here.filter(Boolean).join('–')+' / '+pdf.numPages;
  ctx.clearRect(0,0,width,height);ctx.save();ctx.translate(0,height/2);
  if (!turn || turn.t===0) {
    flat(here[0],spine(here),-1,!!here[1]);flat(here[1],spine(here),1,!!here[0]);
  } else {
    const {dir,t}=turn, dest=spreads[index+dir], u=dir===1?t:1-t;
    const from=dir===1?here:dest, to=dir===1?dest:here;
    const x=spine(from)*(1-u)+spine(to)*u;
    if(single) {
      flat(to[1],x,1,false);
      shade(x,pageW,.42*Math.sin(Math.PI*u),0);
      curl(from[1],0,x,1,u*.5);
    } else {
      flat(from[0],x,-1,true);flat(to[1],x,1,true);
      if(from[0])shade(x,-pageW,.46*Math.sin(Math.PI*u),0);
      if(to[1])shade(x,pageW,.46*Math.sin(Math.PI*u),0);
      curl(from[1],to[0],x,1,u);
    }
  }
  ctx.restore();
}
function finish(commit) {
  const start=performance.now(), initial=turn.t, end=commit?1:0;
  const duration=reduce.matches?0:Math.max(140,820*Math.abs(end-initial));
  function step(now) {
    const f=duration?Math.min(1,Math.max(0,(now-start)/duration)):1;
    turn.t=initial+(end-initial)*(.5-.5*Math.cos(Math.PI*f));
    if(f<1){draw();frame=requestAnimationFrame(step);return;}
    if(commit)index+=turn.dir;
    turn=null;preload();
  }
  frame=requestAnimationFrame(step);
}
function go(dir) {
  if(!turn && !drag && ready(index+dir)){turn={dir,t:0};finish(true);}
}
prev.onclick=()=>go(-1);next.onclick=()=>go(1);
canvas.onpointerdown=e=>{
  if(!spreads||turn||drag||!e.isPrimary||e.button!==0)return;
  canvas.setPointerCapture(e.pointerId);drag={x:e.clientX,id:e.pointerId};
};
canvas.onpointermove=e=>{
  if(drag?.id!==e.pointerId)return;
  const d=drag.x-e.clientX;
  if(!turn && Math.abs(d)>6 && ready(index+Math.sign(d)))turn={dir:Math.sign(d),t:0};
  if(turn){turn.t=Math.max(0,Math.min(1,turn.dir*d/pageW));draw();}
};
canvas.onpointerup=e=>{
  if(drag?.id!==e.pointerId)return;
  const tap=Math.abs(drag.x-e.clientX)<7;drag=null;
  if(turn)finish(turn.t>.14);
  else if(tap)go(index===0?1:index===spreads.length-1?-1:e.clientX-canvas.getBoundingClientRect().left<width/2?-1:1);
};
canvas.onpointercancel=()=>{drag=null;if(turn){cancelAnimationFrame(frame);finish(false);}};
root.onkeydown=e=>{
  if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();go(e.key==='ArrowRight'?1:-1);}
  if(e.key==='Escape')root.classList.remove('expanded');
};
find('[data-full]').onclick=async()=>{
  if(document.fullscreenElement)return document.exitFullscreen();
  if(root.classList.contains('expanded'))return root.classList.remove('expanded');
  try{await root.requestFullscreen();}catch{root.classList.add('expanded');}
};
async function openBook(){
  const lib=await import('./pdf.min.js');
  lib.GlobalWorkerOptions.workerSrc=new URL('./pdf.worker.min.js',import.meta.url).href;
  pdf=await lib.getDocument({url:find('a[download]').href,isEvalSupported:false}).promise;
  const first=await pdf.getPage(1), view=first.getViewport({scale:1});
  ratio=view.width/view.height;
  new ResizeObserver(resize).observe(stage);
}
openBook().catch(fail);
