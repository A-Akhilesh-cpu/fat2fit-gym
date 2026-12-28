if (navigator.share && navigator.canShare && typeof File !== 'undefined') {
  const sample = new File(['%PDF-'], 'gym-brochure.pdf', {type: 'application/pdf'});
  if (navigator.canShare({files: [sample]})) {
    document.querySelectorAll('.brochure-tools').forEach(tools => {
      const button = tools.querySelector('button');
      const status = tools.querySelector('small');
      const url = tools.querySelector('a').href;
      button.hidden = false;
      button.addEventListener('click', async () => {
        status.textContent = '';
        button.disabled = true;
        try {
          const response = await fetch(url, {credentials: 'omit', redirect: 'error'});
          if (!response.ok || response.headers.get('content-type') !== 'application/pdf') throw Error();
          const file = new File([await response.blob()], 'gym-brochure.pdf', {type: 'application/pdf'});
          await navigator.share({files: [file]});
        } catch (error) {
          if (error.name !== 'AbortError') status.textContent = 'Download the brochure and attach it in WhatsApp.';
        } finally {
          button.disabled = false;
        }
      });
    });
  }
}
