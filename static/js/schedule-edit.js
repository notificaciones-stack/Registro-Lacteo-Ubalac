(() => {
  'use strict';
  const form = document.querySelector('#schedule-edit');
  if (!form) return;
  const {driver, route, vehicle, status, override_reason: reason} = form.elements;
  const hint = form.querySelector('[data-plate-hint]');
  const toggle = form.querySelector('[data-edit-override]');
  const comparison = form.querySelector('[data-edit-comparison]');
  const reasonField = form.querySelector('[data-edit-reason-field]');
  const baselines = JSON.parse(document.querySelector('#edit-driver-baselines').textContent);
  const plates = new Map(Object.entries(JSON.parse(document.querySelector('#edit-linked-plates').textContent)));

  const label = (select, fallback) => select.value ? select.selectedOptions[0]?.textContent || fallback : fallback;

  function preview() {
    const isOverride = toggle.checked && status.value !== 'CANCELLED';
    comparison.hidden = !isOverride;
    reasonField.hidden = !isOverride;
    reason.disabled = !isOverride;
    if (!isOverride) return;
    const base = baselines[driver.value];
    const selected = plates.get(vehicle.value);
    const differs = selected && driver.value && route.value && (selected.driver !== driver.value || selected.route !== route.value);
    reason.required = Boolean(differs);
    comparison.textContent = base
      ? `Rutas base: ${base.routes.join(', ') || 'sin rutas base'}. Placas base: ${base.plates.join(', ') || 'sin placas base'}. Para este turno: ${label(route, 'ruta por seleccionar')} · ${label(vehicle, 'placa por seleccionar')}.`
      : 'Seleccione un conductor para comparar su asignación base con la del turno.';
    hint.textContent = vehicle.value && !selected
      ? 'Esta placa necesita una ruta base activa en el maestro de vehículos.'
      : 'El cambio se guardará solo en esta programación. Indique el motivo si cambia la ruta o la placa.';
  }

  function usePlate() {
    if (toggle.checked || status.value === 'CANCELLED') { preview(); return; }
    const item = plates.get(vehicle.value);
    if (item?.driver && baselines[item.driver]) {
      driver.value = item.driver;
      route.value = item.route;
      hint.textContent = 'Ruta y conductor completados con los datos de la placa.';
    } else if (vehicle.value) {
      hint.textContent = 'La placa seleccionada no tiene un conductor y una ruta activos. Revise el maestro de vehículos.';
    }
  }

  function suggestPlate(source) {
    if (toggle.checked || status.value === 'CANCELLED') { preview(); return; }
    const matchesDriver = [...plates].filter(([, item]) => baselines[item.driver] && (!driver.value || item.driver === driver.value));
    if (source === driver && driver.value && route.value && !matchesDriver.some(([, item]) => item.route === route.value)) {
      route.value = '';
    }
    const matches = matchesDriver.filter(([, item]) => !route.value || item.route === route.value);
    if (vehicle.value && matches.some(([id]) => id === vehicle.value)) return;
    vehicle.value = '';
    if ((driver.value || route.value) && matches.length === 1) {
      vehicle.value = matches[0][0];
      usePlate();
    } else {
      hint.textContent = matches.length
        ? 'Elija una placa vinculada al conductor y a la ruta.'
        : 'No hay una placa vinculada para esta selección. Elija un conductor o ruta compatible, o revise el maestro de vehículos.';
    }
  }

  driver.addEventListener('change', () => suggestPlate(driver));
  route.addEventListener('change', () => suggestPlate(route));
  vehicle.addEventListener('change', usePlate);
  status.addEventListener('change', preview);
  toggle.addEventListener('change', () => {
    preview();
    if (!toggle.checked) suggestPlate(driver);
  });
  preview();
})();
