(() => {
  const clock = document.querySelector('.owner-clock');
  if (window.top!==window) { clock.hidden=true; return; }
  const day = new Intl.DateTimeFormat('en-IN', {timeZone:'Asia/Kolkata',dateStyle:'full'});
  const time = new Intl.DateTimeFormat('en-IN', {timeZone:'Asia/Kolkata',hour:'numeric',minute:'2-digit',second:'2-digit',hour12:true});
  function tick() {
    if (!clock.open) return;
    const now = new Date();
    clock.querySelector('[data-owner-date]').textContent = day.format(now);
    clock.querySelector('[data-owner-time]').textContent = time.format(now) + ' IST';
  }
  clock.addEventListener('toggle',tick);
  setInterval(tick,1000);
  document.addEventListener('click', e => { if (!clock.contains(e.target)) clock.open=false; });
  document.addEventListener('keydown', e => { if (clock.open && e.key==='Escape') {clock.open=false;clock.querySelector('summary').focus();} });
  const lease=document.getElementById('owner-backup-heartbeat');
  if (lease && window.top===window) {
    const ping=()=>fetch(lease.action,{method:'POST',body:new FormData(lease)}).catch(()=>{});
    ping();
    setInterval(ping,30000);
  }
})();
