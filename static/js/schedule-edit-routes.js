(() => {
  const form = document.getElementById('schedule-edit');
  if (!form) return;
  const values = JSON.parse(document.getElementById('edit-producers').textContent);
  const producerRoutesField = form.querySelector('[name="producer_routes"]');
  const producerRoutes = new Map(Object.entries(JSON.parse(document.getElementById('edit-producer-routes').textContent)));
  const routeChecks = [...form.querySelectorAll('[name="routes"]')];
  const product = form.querySelector('[name="collection_type"]');
  const source = form.querySelector('[data-producer-source]');
  const producerChecks = new Map([...source.querySelectorAll('[name="producers"]')].map(check => [check.value, check]));
  const updateProducers = window.createScheduleProducerPicker(form.querySelector('[data-producer-picker]'), {
    onChange: (id, checked) => {
      producerChecks.get(id).checked = checked;
      if (checked) producerRoutes.set(id, [...routeChecks].find(route => route.checked)?.value || '');
      else producerRoutes.delete(id);
      syncProducerRoutes();
    },
    onRouteChange: (id, route) => {
      producerRoutes.set(id, route);
      syncProducerRoutes();
    },
  });

  function syncProducerRoutes() {
    producerRoutesField.value = JSON.stringify(Object.fromEntries(
      [...producerChecks].filter(([id, check]) => check.checked).map(([id]) => [id, producerRoutes.get(id) || '']),
    ));
  }

  function filter(preserveSelection = false) {
    const routes = new Set(routeChecks.filter(check => check.checked).map(check => check.value));
    const routeChoices = routeChecks.filter(check => check.checked).map(check => ({
      id: check.value,
      label: check.closest('label').textContent.trim(),
    }));
    const choices = [];
    const selected = new Set();
    for (const data of values) {
      const check = producerChecks.get(data.id);
      const eligible = Boolean(check) && routes.size > 0 && data.products.includes(product.value);
      if (check && !eligible && !preserveSelection) check.checked = false;
      if (check?.checked) selected.add(data.id);
      choices.push({...data, available: eligible});
      if (check?.checked && !routes.has(producerRoutes.get(data.id))) {
        producerRoutes.set(data.id, routeChoices[0]?.id || '');
      }
    }
    updateProducers(choices, selected, routes.size > 0, routeChoices, producerRoutes);
    syncProducerRoutes();
  }
  form.addEventListener('change', event => {
    if (event.target.name === 'routes') filter(true);
    if (event.target === product) filter();
  });
  form.addEventListener('submit', event => {
    const routes = new Set(routeChecks.filter(check => check.checked).map(check => check.value));
    const assigned = [...producerChecks].filter(([, check]) => check.checked);
    if (assigned.some(([id]) => !routes.has(producerRoutes.get(id)))) {
      event.preventDefault();
      form.querySelector('[data-producer-caption]').textContent = 'Asigne cada productor a una de las rutas seleccionadas.';
      return;
    }
    syncProducerRoutes();
  });
  filter(true);
  source.hidden = true;
})();
