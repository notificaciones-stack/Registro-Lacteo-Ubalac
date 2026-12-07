(() => {
  const form = document.querySelector('#schedule-planner');
  const catalog = JSON.parse(document.querySelector('#schedule-catalog').textContent);
  const rows = form.querySelector('[data-rows]');
  const data = form.querySelector('[data-planning-assignments]');
  const add = form.querySelector('[data-add]');
  const save = form.querySelector('[data-save]');
  const template = document.querySelector('#schedule-assignment-template');
  const date = form.querySelector('[name=date]');
  const availability = form.querySelector('[data-availability]');
  const overview = form.querySelector('[data-schedule-overview]');
  const retry = form.querySelector('[data-retry]');
  const dayLink = document.querySelector('[data-schedule-day-link]');
  const active = [];
  let booked = JSON.parse(document.querySelector('#schedule-bookings').textContent);
  let bookedDate = form.dataset.bookedDate;
  const mkCheck = (label, id, checked, update) => {
    const text = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'checkbox'; input.value = id; input.checked = checked;
    input.addEventListener('change', () => update(input.checked));
    text.append(input, ' ', label);
    return text;
  };
  const selected = (row, name) => row.el.querySelector('[data-field="' + name + '"]').value;
  const occupied = row => (bookedDate === date.value ? booked : []).filter(item => item.shift === selected(row, 'shift'));
  function render(row, addedRoute) {
    const product = selected(row, 'collection_type');
    const reservations = occupied(row);
    const blocked = new Set(reservations.filter(item => item.collection_type === product).flatMap(item => item.producers));
    const choices = catalog.producers.map(producer => ({
      ...producer,
      available: row.routes.size > 0 && (!(producer.routes || (producer.route ? [producer.route] : [])).length
        || (producer.routes || [producer.route]).some(route => row.routes.has(route))) &&
        producer.products.includes(product) && !blocked.has(producer.id),
    }));
    const allowed = new Set(choices.filter(item => item.available).map(item => item.id));
    row.producers = new Set([...row.producers].filter(id => allowed.has(id)));
    row.updateProducers(choices, row.producers, row.routes.size > 0, addedRoute);
    for (const name of ['driver', 'vehicle']) {
      const select = row.el.querySelector('[data-field="' + name + '"]');
      for (const option of select.options) option.disabled = reservations.some(item => item[name] === option.value);
    }
    row.el.querySelector('[data-used-resources]').hidden = !reservations.some(item => (
      item.driver === selected(row, 'driver') || item.vehicle === selected(row, 'vehicle')
    ));
  }
  function push(initial = {}) {
    if (active.length >= catalog.limits.assignments) return;
    const el = template.content.firstElementChild.cloneNode(true);
    const row = {el, routes: new Set(initial.routes || (initial.route ? [initial.route] : [])), producers: new Set(initial.producers || [])};
    row.updateProducers = window.createScheduleProducerPicker(el.querySelector('[data-producer-picker]'), {
      limit: catalog.limits.producers,
    });
    for (const [name, items] of [['driver', catalog.drivers], ['vehicle', catalog.vehicles]]) {
      const select = el.querySelector('[data-field="' + name + '"]');
      select.replaceChildren(new Option('Seleccione…', ''), ...items.map(item => new Option(item.label, item.id)));
      select.value = initial[name] || '';
      select.addEventListener('change', () => render(row));
    }
    for (const name of ['shift', 'collection_type']) {
      const input = el.querySelector('[data-field="' + name + '"]');
      if (initial[name]) input.value = initial[name];
      input.addEventListener('change', () => render(row));
    }
    el.querySelector('[data-routes]').replaceChildren(...catalog.routes.map(r => mkCheck(r.label, r.id, row.routes.has(r.id), checked => {
      if (checked) row.routes.add(r.id); else row.routes.delete(r.id);
      render(row, checked ? r.id : undefined);
    })));
    el.querySelector('[data-notes]').value = initial.notes || '';
    el.querySelector('[data-remove]').addEventListener('click', () => {
      active.splice(active.indexOf(row), 1);
      el.remove();
      if (!active.length) push();
    });
    active.push(row); rows.append(el); render(row);
  }
  let initial;
  try { initial = JSON.parse(data.value); } catch { initial = []; }
  if (Array.isArray(initial) && initial.length) initial.forEach(push); else push();
  add.disabled = false; save.disabled = false;
  add.addEventListener('click', () => push());
  let pending = 0;
  async function fetchDate() {
    const current = ++pending;
    const requestedDate = date.value;
    const overviewUrl = new URL(dayLink.href);
    overviewUrl.searchParams.set('date', requestedDate);
    dayLink.href = overviewUrl.href;
    retry.hidden = true;
    save.disabled = true;
    overview.replaceChildren();
    if (!requestedDate) {
      availability.textContent = 'Seleccione una fecha para consultar sus asignaciones.';
      return;
    }
    availability.textContent = 'Consultando asignaciones…';
    try {
      const response = await fetch(form.dataset.availabilityUrl + '?date=' + encodeURIComponent(requestedDate));
      if (!response.ok) throw Error();
      const value = await response.json();
      if (pending !== current) return;
      booked = value.bookings || value.occupied || [];
      bookedDate = requestedDate;
      overview.innerHTML = value.overview;
      active.forEach(row => render(row));
      availability.textContent = 'Disponibilidad consultada.';
    } catch {
      if (pending === current) {
        availability.textContent = 'No se pudo consultar disponibilidad. El servidor validará al guardar.';
        retry.hidden = false;
        active.forEach(row => render(row));
      }
    } finally { if (pending === current) save.disabled = false; }
  }
  date.addEventListener('change', fetchDate);
  retry.addEventListener('click', fetchDate);
  form.addEventListener('submit', event => {
    const assignments = active.map(row => ({
      shift: selected(row, 'shift'), collection_type: selected(row, 'collection_type'),
      driver: selected(row, 'driver'), vehicle: selected(row, 'vehicle'), routes: [...row.routes],
      producers: [...row.producers], notes: row.el.querySelector('[data-notes]').value,
    }));
    if (assignments.some(row => !row.routes.length || !row.producers.length)) {
      event.preventDefault(); availability.textContent = 'Cada asignación necesita rutas y productores.'; availability.scrollIntoView();
      return;
    }
    data.value = JSON.stringify(assignments);
  });
})();
