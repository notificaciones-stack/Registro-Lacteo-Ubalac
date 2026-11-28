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
  function render(row) {
    const parent = row.el.querySelector('[data-producer-options]');
    const text = row.el.querySelector('[data-producer-search]').value.toLowerCase();
    const blocked = occupied(row).filter(item => item.collection_type === selected(row, 'collection_type'));
    const eligible = catalog.producers.filter(p => p.products.includes(selected(row, 'collection_type')) &&
      (row.routes.has(p.route) || (!p.route && row.routes.size === 1)) &&
      !blocked.some(item => item.producers.includes(p.id)));
    const allowed = new Set(eligible.map(p => p.id));
    row.producers = new Set([...row.producers].filter(id => allowed.has(id)));
    parent.replaceChildren(...eligible.filter(p => p.label.toLowerCase().includes(text) || row.producers.has(p.id)).slice(0, 500)
      .map(p => mkCheck(p.label, p.id, row.producers.has(p.id), checked => {
        if (checked) row.producers.add(p.id); else row.producers.delete(p.id);
        caption();
      })));
    function caption() {
      row.el.querySelector('[data-producer-caption]').textContent = row.routes.size
        ? row.producers.size + ' seleccionados · ' + eligible.length + ' disponibles'
        : 'Seleccione al menos una ruta para ver sus productores.';
    }
    caption();
    for (const name of ['driver', 'vehicle']) {
      const select = row.el.querySelector('[data-field="' + name + '"]');
      for (const option of select.options) option.disabled = occupied(row).some(item => item[name] === option.value);
    }
  }
  function push(initial = {}) {
    if (active.length >= catalog.limits.assignments) return;
    const el = template.content.firstElementChild.cloneNode(true);
    const row = {el, routes: new Set(initial.routes || (initial.route ? [initial.route] : [])), producers: new Set(initial.producers || [])};
    for (const [name, items] of [['driver', catalog.drivers], ['vehicle', catalog.vehicles]]) {
      const select = el.querySelector('[data-field="' + name + '"]');
      select.replaceChildren(new Option('Seleccione…', ''), ...items.map(item => new Option(item.label, item.id)));
      select.value = initial[name] || '';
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
    el.querySelector('[data-producer-search]').addEventListener('input', () => render(row));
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
    if (!date.value) return;
    save.disabled = true;
    try {
      const response = await fetch(form.dataset.availabilityUrl + '?date=' + encodeURIComponent(date.value));
      if (!response.ok) throw Error();
      const value = await response.json();
      if (pending !== current) return;
      booked = value.bookings || value.occupied || [];
      bookedDate = date.value; active.forEach(render);
      availability.textContent = 'Disponibilidad consultada.';
    } catch {
      if (pending === current) availability.textContent = 'No se pudo consultar disponibilidad. El servidor validará al guardar.';
    } finally { if (pending === current) save.disabled = false; }
  }
  date.addEventListener('change', fetchDate);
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
