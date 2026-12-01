(() => {
  const form = document.getElementById('schedule-edit');
  if (!form) return;
  const values = JSON.parse(document.getElementById('edit-producers').textContent);
  const producers = new Map(values.map(row => [row.id, row]));
  const routeChecks = [...form.querySelectorAll('[name="routes"]')];
  const product = form.querySelector('[name="collection_type"]');
  const shift = form.querySelector('[name="shift"]');
  const date = form.querySelector('[name="scheduled_date"]');
  const availability = form.querySelector('[data-edit-availability]');
  let booked = JSON.parse(document.getElementById('edit-bookings').textContent);
  let bookedDate = form.dataset.bookedDate;
  const source = form.querySelector('[data-producer-source]');
  const producerChecks = new Map([...source.querySelectorAll('[name="producers"]')].map(check => [check.value, check]));
  const updateProducers = window.createScheduleProducerPicker(form.querySelector('[data-producer-picker]'), {
    onChange: (id, checked) => { producerChecks.get(id).checked = checked; },
  });

  function filter(initial = false) {
    const routes = new Set(routeChecks.filter(check => check.checked).map(check => check.value));
    const reservations = bookedDate === date.value ? booked : [];
    const blocked = new Set(reservations.filter(item => item.shift === shift.value && item.collection_type === product.value)
      .flatMap(item => item.producers));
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
      choices.push({id, label: data?.label || check.closest('label').textContent.trim(), available: Boolean(eligible) && !blocked.has(id)});
    }
    updateProducers(choices, selected, routes.size > 0);
  }
  form.addEventListener('change', event => {
    if (['routes', 'collection_type'].includes(event.target.name)) filter();
    if (event.target === shift) filter(true);
  });
  let requestId = 0;
  date.addEventListener('change', async () => {
    const current = ++requestId;
    const requestedDate = date.value;
    if (!requestedDate) {
      availability.textContent = '';
      filter(true);
      return;
    }
    availability.textContent = 'Consultando disponibilidad…';
    try {
      const response = await fetch(form.dataset.availabilityUrl + '?date=' + encodeURIComponent(requestedDate));
      if (!response.ok) throw Error();
      const result = await response.json();
      if (current !== requestId) return;
      booked = result.bookings.filter(item => item.id !== form.dataset.scheduleId);
      bookedDate = requestedDate;
      availability.textContent = '';
    } catch {
      if (current !== requestId) return;
      availability.textContent = 'No se pudo consultar disponibilidad. El servidor validará al guardar.';
    }
    filter(true);
  });
  filter(true);
  source.hidden = true;
})();
