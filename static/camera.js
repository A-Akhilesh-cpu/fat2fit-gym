// A captured JPEG uses the same validated upload field as an uploaded photo.
(() => {
  const input = document.getElementById('id_photo');
  if (!input) return;
  const open = document.getElementById('open-camera');
  // Upload-only forms (such as Edit About) also have an id_photo field.
  if (!open) return;
  const panel = document.getElementById('camera-panel');
  const video = document.getElementById('camera-video');
  const preview = document.getElementById('camera-preview');
  const selected = document.getElementById('selected-photo');
  const status = document.getElementById('camera-status');
  const capture = document.getElementById('capture-photo');
  const use = document.getElementById('use-photo');
  const retake = document.getElementById('retake-photo');
  let stream, draft, draftUrl, selectedUrl, generation = 0;
  function stop() {
    stream?.getTracks().forEach(track => track.stop());
    stream = null;
    video.srcObject = null;
  }
  function close() {
    generation++;
    stop();
    panel.hidden = true;
    open.disabled = false;
    draft = null;
    if (draftUrl) URL.revokeObjectURL(draftUrl);
    draftUrl = null;
  }
  function showSelection() {
    if (selectedUrl) URL.revokeObjectURL(selectedUrl);
    selectedUrl = null;
    selected.hidden = true;
    const file = input.files[0];
    if (file && /^image\/(jpeg|png|webp)$/.test(file.type)) {
      selectedUrl = URL.createObjectURL(file);
      selected.src = selectedUrl;
      selected.hidden = false;
    }
  }
  async function start() {
    close();
    const request = generation;
    panel.hidden = false;
    open.disabled = true;
    video.hidden = false;
    preview.hidden = use.hidden = retake.hidden = true;
    capture.hidden = false;
    capture.disabled = true;
    status.textContent = 'Allow camera access in your browser to take a photo.';
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw {name:'Unsupported'};
      const acquired = await navigator.mediaDevices.getUserMedia({video:{width:{ideal:1280},height:{ideal:960},facingMode:'user'},audio:false});
      if (request !== generation) { acquired.getTracks().forEach(track => track.stop()); return; }
      stream = acquired;
      video.srcObject = acquired;
      await video.play();
      if (request !== generation) return;
      capture.disabled = false;
      status.textContent = 'Position the member in the preview, then press Capture.';
    } catch (error) {
      if (request !== generation) return;
      close();
      const messages = {
        NotAllowedError:'Camera permission was not allowed. Allow camera access in browser settings, or upload a photo.',
        NotFoundError:'No camera found. Connect the gym webcam and try again, or upload a photo.',
        NotReadableError:'Camera is busy or unavailable. Close other camera apps and try again.',
        Unsupported:'Camera capture needs a supported browser on localhost or HTTPS. You can still upload a photo.'
      };
      status.textContent = messages[error.name] || 'Could not start the camera. Try again or upload a photo.';
    }
  }
  open.addEventListener('click', start);
  retake.addEventListener('click', start);
  document.getElementById('cancel-camera').addEventListener('click', () => {
    close(); status.textContent = 'Camera closed. Your previously selected photo is unchanged.'; open.focus();
  });
  capture.addEventListener('click', () => {
    if (!video.videoWidth || !video.videoHeight) { status.textContent = 'Wait for the camera preview, then capture again.'; return; }
    const request = generation;
    capture.disabled = true;
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 1200 / Math.max(video.videoWidth, video.videoHeight));
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
    canvas.toBlob(blob => {
      if (request !== generation) return;
      if (!blob) { capture.disabled = false; status.textContent = 'Capture failed. Please try again.'; return; }
      draft = blob;
      draftUrl = URL.createObjectURL(blob);
      preview.src = draftUrl;
      stop();
      video.hidden = capture.hidden = true;
      preview.hidden = use.hidden = retake.hidden = false;
      status.textContent = 'Review the photo. Use this photo or Retake.';
    }, 'image/jpeg', .88);
  });
  function attachPhoto(file) {
    const transfer = new DataTransfer();
    transfer.items.add(file);
    input.files = transfer.files;
    input.dispatchEvent(new Event('change', {bubbles:true}));
  }
  use.addEventListener('click', () => {
    if (!draft) return;
    try {
      attachPhoto(new File([draft], 'camera-photo.jpg', {type:'image/jpeg'}));
      status.textContent = 'Photo attached. Save the form to save it with the record.';
      open.focus();
    } catch {
      status.textContent = 'This browser could not attach the photo. Please use Upload instead.';
    }
  });
  input.addEventListener('change', () => { close(); showSelection(); });
  const retry = document.getElementById('retry-member-photo');
  if (retry) {
    try {
      const bytes = Uint8Array.from(atob(JSON.parse(retry.textContent)), c => c.charCodeAt(0));
      attachPhoto(new File([bytes], 'member-photo.jpg', {type:'image/jpeg'}));
      status.textContent = 'Photo retained. Correct the highlighted fields and save again.';
    } catch {
      status.textContent = 'Photo could not be restored. Please select it again.';
    }
    retry.remove();
    const error = input.form.querySelector('.errorlist');
    if (error) {
      error.scrollIntoView({block:'center'});
      error.closest('.field, fieldset')?.querySelector('input:not([type=hidden]), select, textarea')?.focus({preventScroll:true});
    }
  }
  input.form.addEventListener('submit', close);
  window.addEventListener('pagehide', () => { close(); if (selectedUrl) URL.revokeObjectURL(selectedUrl); });
})();
