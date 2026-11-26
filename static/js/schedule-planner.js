(() => {
  'use strict';
  const form = document.querySelector('#schedule-planner');
  if (!form) return;

  const take = (scope, name) => scope.querySelector(`[data-${name}]`);
  const fields = ['driver', 'route', 'vehicle'];
  const resourceName = {driver: 'conductor', route: 'ruta', vehicle: 'camión', producers: 'productores'};
  const plurals = {driver: 'drivers', route: 'routes', vehicle: 'vehicles', producers: 'producers'};
  const normal = s => s.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLocaleLowerCase('es').trim();
  const string = (value, max = 36) => typeof value === 'string' ? value.slice(0, max) : '';
  const catalog = JSON.parse(document.querySelector('#schedule-catalog').textContent);
  const choices = Object.fromEntries(Object.keys(plurals).map(name => [
    name, catalog[plurals[name]].map(item => ({...item, search: normal(item.label)})),
  ]));
  const byId = Object.fromEntries(Object.keys(choices).map(name => [
    name, new Map(choices[name].map(item => [item.id, item])),
  ]));
  const input = take(form, 'planning-assignments');
  const date = form.elements.date;
  const email = form.elements.send_email;
  const container = take(form, 'rows');
  const template = document.querySelector('#schedule-assignment-template');
  const add = take(form, 'add');
  const save = take(form, 'save');
  const summary = take(form, 'summary');
  const availability = take(form, 'availability');
  const retry = take(form, 'retry');
  const rows = [];
  const pageSize = 30;
  let booked = JSON.parse(document.querySelector('#schedule-bookings').textContent);
  let bookedDate = form.dataset.bookedDate;
  let requestNumber = 0;
  let sequence = 0;
  let saving = false;
  let tally = new Map();

  function key(row, field, id) {
    return field === 'producers'
      ? `${row.shift}:producer:${row.collection_type}:${id}`
      : `${row.shift}:${field}:${id}`;
  }

  function updateTally() {
    tally = new Map();
    for (const row of [...booked, ...rows]) {
      for (const [field, ids] of [
        ...['driver', 'vehicle'].map(name => [name, [row[name]]]), ['producers', row.producers],
      ]) {
        for (const id of ids.filter(Boolean)) {
          const slot = key(row, field, id);
          tally.set(slot, (tally.get(slot) || 0) + 1);
        }
      }
    }
  }

  function reserved(row, field, id) {
    if (field === 'route') return false;
    const isOwn = field === 'producers' ? row.producers.includes(id) : id === row[field];
    return (tally.get(key(row, field, id)) || 0) > Number(isOwn);
  }

  function related(row, field, item) {
    const driver = byId.driver.get(row.driver);
    if (field === 'route') return !!row.driver || !!row.vehicle;
    if (field === 'vehicle') return !!row.driver || !!row.route;
    return (
      (!item.driver || !row.driver || item.driver === row.driver)
      && (!item.route || !row.route || item.route === row.route)
      && (!item.vehicle || !row.vehicle || item.vehicle === row.vehicle)
      && (
        (!!row.driver && (item.driver === row.driver || driver?.producers.includes(item.id)))
        || (!!row.route && item.route === row.route)
        || (!!row.vehicle && item.vehicle === row.vehicle)
      )
    );
  }

  function compatible(row, field, item) {
    const availableVehicle = v => !reserved(row, 'vehicle', v.id);
    if (field === 'driver') return choices.vehicle.some(v => v.driver === item.id && availableVehicle(v));
    if (field === 'route') return choices.vehicle.some(v => v.route === item.id && (!row.driver || v.driver === row.driver) && availableVehicle(v));
    if (field === 'vehicle') return (!row.driver || item.driver === row.driver) && (!row.route || item.route === row.route);
    if (field === 'producers') return item.products.includes(row.collection_type === 'WHEY' ? 'suero' : 'leche');
    return true;
  }

  function freeChoices(row, field) {
    return choices[field].filter(item => (
      (field !== 'producers' || !row.producers.includes(item.id))
      && !reserved(row, field, item.id) && compatible(row, field, item)
    ));
  }

  function renderSelect(row, field) {
    const select = row.selects[field];
    const current = row[field];
    const free = freeChoices(row, field);
    const suggested = field === 'driver' ? [] : free.filter(item => related(row, field, item));
    const narrowed = !row.other.checked && suggested.length > 0;
    const query = normal(row.searches[field].value);
    const available = narrowed ? suggested : free;
    const visible = available.filter(item => !query || item.search.includes(query) || item.id === current);
    const options = [new Option(`Seleccione ${resourceName[field]}`, '')];
    if (current && !visible.some(item => item.id === current)) {
      const item = byId[field].get(current);
      options.push(new Option(item?.label || 'Opción ya no disponible', current));
    }
    options.push(...visible.map(item => new Option(item.label, item.id)));
    select.replaceChildren(...options);
    select.value = current;
    row.counts[field].textContent = narrowed
      ? `${visible.length} vinculados disponibles`
      : (visible.length ? `${visible.length} disponibles` : 'No hay coincidencias disponibles');
  }

  function soloRecommendation(row, field) {
    const candidates = freeChoices(row, field).filter(item => related(row, field, item));
    return candidates.length === 1 ? candidates[0].id : '';
  }

  function fillSuggestions(row, manuallyChanged = '') {
    for (const field of ['route', 'vehicle']) {
      if (row.auto[field] && (!related(row, field, byId[field].get(row[field]) || {}) || reserved(row, field, row[field]))) {
        row[field] = '';
        row.auto[field] = false;
        updateTally();
      }
      if (!row[field] && field !== manuallyChanged) {
        const value = soloRecommendation(row, field);
        if (value) {
          row[field] = value;
          row.auto[field] = true;
          updateTally();
        }
      }
    }
  }

  function optionButton(text, id, action) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = text;
    button.dataset.producerId = id;
    button.dataset.producerAction = action;
    return button;
  }

  function renderProducers(row, {keepFocus = false} = {}) {
    const focused = document.activeElement?.dataset.producerId;
    const options = take(row.el, 'producer-options');
    const selected = take(row.el, 'selected');
    const cap = take(row.el, 'producer-caption');
    const addAll = take(row.el, 'add-related');
    const more = take(row.el, 'show-more');
    const query = normal(row.producerSearch.value);
    const free = freeChoices(row, 'producers');
    const suggested = free.filter(item => related(row, 'producers', item));
    const showingOthers = row.other.checked;
    const pool = showingOthers ? free : suggested;
    const matching = pool.filter(item => !query || item.search.includes(query));
    const capacity = catalog.limits.producers - row.producers.length;
    selected.replaceChildren(...row.producers.map(id => {
      const message = byId.producers.get(id)?.label || 'Productor ya no disponible';
      const btn = optionButton(`${message} ×`, id, 'remove');
      btn.setAttribute('aria-label', `Quitar ${message}`);
      if (reserved(row, 'producers', id) || !byId.producers.has(id) || !compatible(row, 'producers', byId.producers.get(id))) btn.dataset.unavailable = '';
      return btn;
    }));
    let info = showingOthers
      ? `${matching.length} productores disponibles`
      : `${matching.length} productores sugeridos`;
    if (!matching.length && !showingOthers) {
      info = query ? 'Sin coincidencias en las sugerencias.' : 'No hay sugerencias disponibles.';
      info += ' Active «Ver también otras…» para consultar el catálogo libre.';
    }
    if (capacity <= 0) info = `Máximo de ${catalog.limits.producers} productores en esta asignación.`;
    cap.textContent = `${row.producers.length} seleccionados. ${info}`;
    options.replaceChildren(...(capacity > 0 ? matching.slice(0, row.page * pageSize) : []).map(item => {
      const btn = optionButton(`+ ${item.label}`, item.id, 'add');
      btn.setAttribute('aria-label', `Agregar ${item.label}`);
      return btn;
    }));
    const matchingSuggested = suggested.filter(item => !query || item.search.includes(query));
    row.suggestedProducers = matchingSuggested.slice(0, Math.max(0, capacity));
    addAll.hidden = !row.suggestedProducers.length;
    addAll.textContent = `Agregar sugeridos (${row.suggestedProducers.length})`;
    more.hidden = capacity <= 0 || matching.length <= row.page * pageSize;
    row.producerSearch.setCustomValidity(row.producers.length ? '' : 'Seleccione al menos un productor.');
    if (keepFocus && focused) {
      const same = [...row.el.querySelectorAll('[data-producer-id]')].find(btn => btn.dataset.producerId === focused);
      (same || row.producerSearch).focus({preventScroll: true});
    }
  }

  function conflictFields(row) {
    return [
      ...fields.filter(field => row[field] && (reserved(row, field, row[field]) || !byId[field].has(row[field]) || !compatible(row, field, byId[field].get(row[field])))),
      ...(row.producers.some(id => reserved(row, 'producers', id) || !byId.producers.has(id) || !compatible(row, 'producers', byId.producers.get(id))) ? ['producers'] : []),
    ];
  }

  function renderRow(row, index, {keepFocus = false} = {}) {
    take(row.el, 'row-title').textContent = `Asignación ${index + 1}`;
    take(row.el, 'remove').disabled = rows.length <= 1;
    fields.forEach(field => renderSelect(row, field));
    renderProducers(row, {keepFocus});
    const clashes = conflictFields(row);
    const conflict = take(row.el, 'conflict');
    conflict.hidden = !clashes.length;
    conflict.textContent = clashes.length
      ? `Ya reservado o no disponible: ${clashes.map(field => resourceName[field]).join(', ')}. Cambie la selección o el turno.`
      : '';

    const note = take(row.el, 'assignment-warning');
    note.hidden = true;

  }

  function status() {
    const day = rows.filter(row => row.shift === 'DAY').length;
    const n = rows.reduce((sum, row) => sum + row.producers.length, 0);
    summary.textContent = `${rows.length} asignaciones: ${day} de día y ${rows.length - day} de noche. ${n} visitas a productores.`;
    const conflict = rows.some(row => conflictFields(row).length);
    if (conflict) summary.textContent += ' Revise los recursos marcados antes de guardar.';
    add.disabled = saving || rows.length >= catalog.limits.assignments;
    take(form, 'limit').hidden = rows.length < catalog.limits.assignments;
    save.disabled = saving || !date.value || bookedDate !== date.value || conflict;
    save.textContent = saving ? 'Guardando…' : (email.checked ? 'Guardar y enviar Excel' : 'Guardar programación');
  }

  function refresh(focusRow) {
    updateTally();
    rows.forEach((row, index) => renderRow(row, index, {keepFocus: row === focusRow}));
    status();
  }

  function addRow(data = {}) {
    const el = template.content.firstElementChild.cloneNode(true);
    const row = {
      el, shift: data.shift === 'NIGHT' ? 'NIGHT' : 'DAY',
      collection_type: data.collection_type === 'WHEY' ? 'WHEY' : 'MILK',
      ...Object.fromEntries(fields.map(field => [field, string(data[field])])),
      producers: Array.isArray(data.producers)
        ? [...new Set(data.producers.slice(0, catalog.limits.producers).map(id => string(id)).filter(Boolean))]
        : [],
      auto: {route: false, vehicle: false},
      other: take(el, 'other'), notes: take(el, 'notes'),
      producerSearch: take(el, 'producer-search'),
      selects: {}, searches: {}, counts: {}, page: 1,
    };
    rows.push(row);
    container.append(el);
    sequence++;
    for (const field of ['shift', 'collection_type']) {
      const select = el.querySelector(`[data-field="${field}"]`);
      select.value = row[field];
      select.addEventListener('change', () => {
        row[field] = select.value;
        row.page = 1;
        updateTally();
        if (field === 'shift') fillSuggestions(row);
        refresh();
      });
    }
    for (const field of fields) {
      const group = el.querySelector(`[data-control="${field}"]`);
      const select = group.querySelector('select');
      select.id = `assignment-${sequence}-${field}`;
      take(group, 'label').htmlFor = select.id;
      const search = take(group, 'search');
      row.selects[field] = select;
      row.searches[field] = search;
      row.counts[field] = take(group, 'choice-count');
      search.addEventListener('input', () => renderSelect(row, field));
      select.addEventListener('change', () => {
        row[field] = select.value;
        row.auto[field] = false;
        search.value = '';
        if (field === 'driver') {
          for (const link of ['route', 'vehicle']) {
            if (row.auto[link] || !compatible(row, link, byId[link].get(row[link]) || {})) row[link] = '';
            row.auto[link] = false;
            row.searches[link].value = '';
          }
        }
        if (field === 'route') {
          row.searches.vehicle.value = '';
          if (row.vehicle && !compatible(row, 'vehicle', byId.vehicle.get(row.vehicle))) row.vehicle = '';
        }
        if (field === 'vehicle' && row.vehicle) {
          const truck = byId.vehicle.get(row.vehicle);
          row.driver = truck.driver;
          row.route = truck.route;
        }
        row.page = 1;
        updateTally();
        fillSuggestions(row, field);
        refresh();
      });
    }
    row.notes.value = string(data.notes, 1500);
    take(el, 'notes-details').open = !!row.notes.value;
    row.other.addEventListener('change', () => { row.page = 1; renderRow(row, rows.indexOf(row)); });
    row.producerSearch.addEventListener('input', () => { row.page = 1; renderProducers(row); });
    take(el, 'show-more').addEventListener('click', () => { row.page++; renderProducers(row); });
    take(el, 'add-related').addEventListener('click', () => {
      row.producers.push(...row.suggestedProducers.map(item => item.id));
      refresh();
      row.producerSearch.focus({preventScroll: true});
    });
    for (const group of ['selected', 'producer-options']) {
      take(el, group).addEventListener('click', event => {
        const btn = event.target.closest('button[data-producer-id]');
        if (!btn) return;
        const id = btn.dataset.producerId;
        if (btn.dataset.producerAction === 'remove') {
          row.producers = row.producers.filter(producer => producer !== id);
        } else if (!reserved(row, 'producers', id) && !row.producers.includes(id) && row.producers.length < catalog.limits.producers) {
          row.producers.push(id);
        }
        refresh(row);
      });
    }
    take(el, 'remove').addEventListener('click', () => {
      if (rows.length <= 1) return;
      rows.splice(rows.indexOf(row), 1);
      el.remove();
      refresh();
      add.focus();
    });
    return row;
  }

  function daySummary() {
    if (!date.value) {
      availability.textContent = 'Seleccione una fecha.';
      return;
    }
    const day = booked.filter(row => row.shift === 'DAY').length;
    availability.textContent = `Asignaciones ya ocupadas: ${day} de día y ${booked.length - day} de noche.`;
  }

  async function refreshDay() {
    const lookup = ++requestNumber;
    const selected = date.value;
    bookedDate = '';
    booked = [];
    retry.hidden = true;
    if (!selected) {
      daySummary();
      refresh();
      return;
    }
    availability.textContent = 'Consultando puestos reservados…';
    refresh();
    try {
      const url = new URL(form.dataset.availabilityUrl, window.location.origin);
      url.searchParams.set('date', selected);
      const result = await fetch(url, {headers: {'Accept': 'application/json'}, cache: 'no-store'});
      if (!result.ok) throw new Error('Disponibilidad');
      const data = await result.json();
      if (lookup !== requestNumber) return;
      booked = data.bookings;
      bookedDate = selected;
      daySummary();
    } catch {
      if (lookup !== requestNumber) return;
      availability.textContent = 'No se pudo consultar la disponibilidad de esta fecha.';
      retry.hidden = false;
    }
    refresh();
  }

  let restored;
  try { restored = JSON.parse(input.value); } catch { restored = []; }
  if (!Array.isArray(restored) || !restored.length) restored = [{}];
  restored.slice(0, catalog.limits.assignments).forEach(data => addRow(data || {}));
  updateTally();
  // Only fill a fresh first assignment. Keep all submitted fields on a validation error.
  if (rows.length === 1 && rows[0].driver && !rows[0].route && !rows[0].vehicle && !take(form, 'posted')) {
    fillSuggestions(rows[0]);
  }
  add.addEventListener('click', () => {
    if (rows.length >= catalog.limits.assignments) return;
    const last = rows.at(-1);
    const row = addRow({shift: last.shift, collection_type: last.collection_type});
    refresh();
    row.searches.driver.focus();
  });
  date.addEventListener('change', refreshDay);
  retry.addEventListener('click', refreshDay);
  email.addEventListener('change', status);
  window.addEventListener('pageshow', () => { saving = false; status(); });
  form.addEventListener('submit', event => {
    if (save.disabled) { event.preventDefault(); return; }
    input.value = JSON.stringify(rows.map(row => ({
      shift: row.shift, collection_type: row.collection_type,
      driver: row.driver, route: row.route, vehicle: row.vehicle,
      producers: row.producers, notes: row.notes.value,
    })));
    saving = true;
    status();
  });
  if (bookedDate === date.value) daySummary();
  else refreshDay();
  refresh();
})();
