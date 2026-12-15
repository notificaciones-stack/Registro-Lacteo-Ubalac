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
  const driversToggle = document.querySelector('[data-drivers-toggle]');
  const driversPanel = document.querySelector('#planner-drivers');
  const driversCount = driversToggle.querySelector('[data-drivers-count]');
  const driversList = driversPanel.querySelector('[data-drivers-list]');
  const driversStatus = driversPanel.querySelector('[data-drivers-status]');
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

  let driversUpdateQueued = false;
  function updateAssignedDrivers() {
    if (driversUpdateQueued) return;
    driversUpdateQueued = true;
    queueMicrotask(() => {
      driversUpdateQueued = false;
      const saved = bookedDate === date.value
        ? booked.map(item => ({...item, producerCount: item.producers.length}))
        : [];
      const drafts = active.map(row => {
        const driver = row.el.querySelector('[data-field="driver"]');
        return {
          driver: driver.value, driver_label: driver.selectedOptions[0]?.textContent,
          shift: selected(row, 'shift'), producerCount: row.producers.size, draft: true,
        };
      });
      const assignments = [...saved, ...drafts].filter(item => (
        item.driver && item.producerCount > 0
      ));
      const count = String(new Set(assignments.map(item => item.driver)).size);
      if (driversCount.textContent !== count) driversCount.textContent = count;
      driversList.replaceChildren(...assignments.map(item => {
        const entry = document.createElement('li');
        const name = document.createElement('strong');
        const details = document.createElement('p');
        const producers = item.producerCount;
        name.textContent = item.driver_label;
        details.textContent = `Turno ${item.shift === 'DAY' ? 'AM' : 'PM'} · ${producers} ${producers === 1 ? 'productor' : 'productores'} · ${item.draft ? 'Sin guardar' : 'Guardada'}`;
        entry.append(name, details);
        return entry;
      }));
      driversStatus.textContent = bookedDate !== date.value
        ? availability.textContent
        : assignments.length ? '' : 'Todavía no hay conductores con productores asignados.';
      driversStatus.hidden = !driversStatus.textContent;
    });
  }

  function render(row) {
    const product = selected(row, 'collection_type');
    const reservations = occupied(row);
    const routeChoices = catalog.routes.filter(route => row.routes.has(route.id));
    const routeIds = new Set(routeChoices.map(route => route.id));
    for (const id of row.producers) {
      if (!routeIds.has(row.producerRoutes.get(id))) {
        row.producerRoutes.set(id, routeChoices[0]?.id || '');
      }
    }
    const choices = catalog.producers.map(producer => ({
      ...producer,
      available: row.routes.size > 0 && producer.products.includes(product),
    }));
    const allowed = new Set(choices.filter(item => item.available).map(item => item.id));
    row.producers = new Set([...row.producers].filter(id => allowed.has(id)));
    row.updateProducers(choices, row.producers, row.routes.size > 0, routeChoices, row.producerRoutes);
    for (const name of ['driver', 'vehicle']) {
      const select = row.el.querySelector('[data-field="' + name + '"]');
      for (const option of select.options) option.disabled = reservations.some(item => item[name] === option.value);
    }
    row.el.querySelector('[data-used-resources]').hidden = !reservations.some(item => (
      item.driver === selected(row, 'driver') || item.vehicle === selected(row, 'vehicle')
    ));
    updateAssignedDrivers();
  }
  function push(initial = {}) {
    if (active.length >= catalog.limits.assignments) return;
    const el = template.content.firstElementChild.cloneNode(true);
    const row = {
      el,
      routes: new Set(initial.routes || (initial.route ? [initial.route] : [])),
      producers: new Set(initial.producers || []),
      producerRoutes: new Map(Object.entries(initial.producer_routes || {})),
    };
    row.updateProducers = window.createScheduleProducerPicker(el.querySelector('[data-producer-picker]'), {
      limit: catalog.limits.producers,
      onChange: (id, addProducer) => {
        if (addProducer) row.producerRoutes.set(id, [...row.routes][0] || '');
        else row.producerRoutes.delete(id);
        updateAssignedDrivers();
      },
      onRouteChange: (id, route) => row.producerRoutes.set(id, route),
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
      render(row);
    })));
    el.querySelector('[data-notes]').value = initial.notes || '';
    el.querySelector('[data-remove]').addEventListener('click', () => {
      active.splice(active.indexOf(row), 1);
      el.remove();
      if (!active.length) push();
      updateAssignedDrivers();
    });
    active.push(row); rows.append(el); render(row);
  }
  let initial;
  try { initial = JSON.parse(data.value); } catch { initial = []; }
  if (Array.isArray(initial) && initial.length) initial.forEach(push); else push();
  add.disabled = false; save.disabled = false;
  if (typeof driversPanel.showPopover === 'function') {
    driversPanel.hidden = false;
    driversToggle.hidden = false;
  }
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
    bookedDate = null;
    updateAssignedDrivers();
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
      producers: [...row.producers],
      producer_routes: Object.fromEntries([...row.producers].map(id => [id, row.producerRoutes.get(id) || ''])),
      notes: row.el.querySelector('[data-notes]').value,
    }));
    if (assignments.some(row => (
      !row.routes.length || !row.producers.length
      || row.producers.some(id => !row.routes.includes(row.producer_routes[id]))
    ))) {
      event.preventDefault(); availability.textContent = 'Cada asignación necesita rutas, productores y una ruta seleccionada para cada productor.'; availability.scrollIntoView();
      return;
    }
    data.value = JSON.stringify(assignments);
  });
})();
