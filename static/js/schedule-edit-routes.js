(() => {
  const form = document.getElementById('schedule-edit');
  if (!form) return;
  const values = JSON.parse(document.getElementById('edit-producers').textContent);
  const routeChecks = [...form.querySelectorAll('[name="routes"]')];
  const product = form.querySelector('[name="collection_type"]');
  const source = form.querySelector('[data-producer-source]');
  const producerChecks = new Map([...source.querySelectorAll('[name="producers"]')].map(check => [check.value, check]));
  const updateProducers = window.createScheduleProducerPicker(form.querySelector('[data-producer-picker]'), {
    onChange: (id, checked) => { producerChecks.get(id).checked = checked; },
  });

  function filter(preserveSelection = false, addedRoute) {
    const routes = new Set(routeChecks.filter(check => check.checked).map(check => check.value));
    const choices = [];
    const selected = new Set();
    for (const data of values) {
      const check = producerChecks.get(data.id);
      const eligible = Boolean(check) && routes.size > 0 && data.products.includes(product.value)
        && (!(data.routes || (data.route ? [data.route] : [])).length
          || (data.routes || [data.route]).some(route => routes.has(route)));
      if (check && !eligible && !preserveSelection) check.checked = false;
      if (check?.checked) selected.add(data.id);
      choices.push({...data, available: eligible});
    }
    updateProducers(choices, selected, routes.size > 0, addedRoute);
  }
  form.addEventListener('change', event => {
    if (event.target.name === 'routes') filter(false, event.target.checked ? event.target.value : undefined);
    if (event.target === product) filter();
  });
  filter(true);
  source.hidden = true;
})();
