(() => {
  const form = document.getElementById('schedule-edit');
  if (!form) return;
  const values = JSON.parse(document.getElementById('edit-producers').textContent);
  const producers = new Map(values.map(row => [row.id, row]));
  const routeChecks = [...form.querySelectorAll('[name="routes"]')];
  const product = form.querySelector('[name="collection_type"]');
  const producerChecks = [...form.querySelectorAll('[name="producers"]')];
  function filter(initial = false) {
    const routes = new Set(routeChecks.filter(check => check.checked).map(check => check.value));
    for (const check of producerChecks) {
      const data = producers.get(check.value);
      const eligible = routes.size && data?.products.includes(product.value)
        && (routes.has(data.route) || (!data.route && routes.size === 1));
      if (initial && check.checked) continue;
      check.disabled = !eligible;
      check.closest('label').hidden = !eligible;
      if (!eligible) check.checked = false;
    }
  }
  form.addEventListener('change', event => {
    if (['routes', 'collection_type'].includes(event.target.name)) filter();
  });
  filter(true);
})();
