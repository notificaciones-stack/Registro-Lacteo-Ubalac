(() => {
  const form = document.getElementById('schedule-edit');
  if (!form) return;
  const values = JSON.parse(document.getElementById('edit-producers').textContent);
  const producers = new Map(values.map(row => [row.id, row]));
  const routeChecks = [...form.querySelectorAll('[name="routes"]')];
  const product = form.querySelector('[name="collection_type"]');
  const source = form.querySelector('[data-producer-source]');
  const producerChecks = new Map([...source.querySelectorAll('[name="producers"]')].map(check => [check.value, check]));
  const updateProducers = window.createScheduleProducerPicker(form.querySelector('[data-producer-picker]'), {
    onChange: (id, checked) => { producerChecks.get(id).checked = checked; },
  });

  function filter(initial = false) {
    const routes = new Set(routeChecks.filter(check => check.checked).map(check => check.value));
    const choices = [];
    const selected = new Set();
    for (const [id, check] of producerChecks) {
      const data = producers.get(id);
      const eligible = routes.size && data?.products.includes(product.value)
        && (routes.has(data.route) || (!data.route && routes.size === 1));
      if (!eligible && !(initial && check.checked)) {
        check.checked = false;
        continue;
      }
      if (check.checked) selected.add(id);
      choices.push({id, label: data?.label || check.closest('label').textContent.trim(), available: Boolean(eligible)});
    }
    updateProducers(choices, selected, routes.size > 0);
  }
  form.addEventListener('change', event => {
    if (['routes', 'collection_type'].includes(event.target.name)) filter();
  });
  filter(true);
  source.hidden = true;
})();
