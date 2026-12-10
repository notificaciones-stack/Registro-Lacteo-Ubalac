(() => {
  const form = document.getElementById('schedule-edit');
  if (!form) return;
  const values = JSON.parse(document.getElementById('edit-producers').textContent);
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

  function filter(preserveSelection = false, addedRoute) {
    const routes = new Set(routeChecks.filter(check => check.checked).map(check => check.value));
    const reservations = bookedDate === date.value ? booked : [];
    const assigned = new Set(reservations.filter(item => item.shift === shift.value && item.collection_type === product.value)
      .flatMap(item => item.producers));
    const choices = [];
    const selected = new Set();
    for (const data of values) {
      const check = producerChecks.get(data.id);
      const eligible = Boolean(check) && routes.size > 0 && data.products.includes(product.value)
        && (!(data.routes || (data.route ? [data.route] : [])).length
          || (data.routes || [data.route]).some(route => routes.has(route)));
      if (check && !eligible && !preserveSelection) check.checked = false;
      if (check?.checked) selected.add(data.id);
      choices.push({...data, available: eligible, alreadyAssigned: assigned.has(data.id)});
    }
    updateProducers(choices, selected, routes.size > 0, addedRoute);
  }
  form.addEventListener('change', event => {
    if (event.target.name === 'routes') filter(false, event.target.checked ? event.target.value : undefined);
    if (event.target === product) filter();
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
