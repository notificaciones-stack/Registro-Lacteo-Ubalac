(() => {
  const form = document.querySelector('[data-request-filters]');
  if (!form) return;
  const status = document.querySelector('[data-request-filter-status]');
  let trigger;
  let active;

  async function refresh(controller) {
    const url = new URL(form.action);
    url.search = new URLSearchParams(new FormData(form));
    try {
      const response = await fetch(url, {signal: controller.signal});
      if (!response.ok) throw Error();
      const page = new DOMParser().parseFromString(await response.text(), 'text/html');
      const results = page.querySelector('[data-request-results]');
      if (!results) throw Error();
      if (controller.signal.aborted) return;
      document.querySelector('[data-request-results]').replaceWith(results);
      history.replaceState(history.state, '', url);
      status.classList.add('sr-only');
      status.textContent = results.querySelector('[data-request-count]').textContent;
    } catch (error) {
      if (error.name !== 'AbortError') {
        status.classList.remove('sr-only');
        status.textContent = 'No se pudo actualizar. Use el botón Filtrar para intentarlo de nuevo.';
      }
    }
  }

  function schedule(delay) {
    clearTimeout(trigger);
    active?.abort();
    const controller = new AbortController();
    active = controller;
    trigger = setTimeout(() => refresh(controller), delay);
  }

  form.addEventListener('input', event => {
    if (event.target.name === 'q') schedule(280);
  });
  form.addEventListener('change', event => {
    if (event.target.name && event.target.name !== 'q') schedule(0);
  });
})();
