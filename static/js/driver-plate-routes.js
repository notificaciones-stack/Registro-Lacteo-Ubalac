(() => {
  'use strict';
  const input = document.querySelector('[data-driver-plate-routes]');
  if (!input) return;
  const form = input.form;
  const {plates, routes} = JSON.parse(document.querySelector('#driver-plate-catalog').textContent);
  const container = form.querySelector('[data-driver-plate-list]');
  const empty = form.querySelector('[data-driver-plate-empty]');
  const checked = name => [...form.querySelectorAll(`input[name="${name}"]:checked`)].map(box => box.value);
  let initial;
  try { initial = JSON.parse(input.value); } catch { initial = {}; }
  const explicit = new Map(Object.entries(initial || {}).filter(([, value]) => Object.hasOwn(routes, value)));
  const entries = Object.entries(routes);

  function sync() {
    const values = [...container.querySelectorAll('select')].filter(select => select.value).map(select => [select.dataset.plate, select.value]);
    input.value = JSON.stringify(Object.fromEntries(values));
    input.dataset.routeChanges = values.filter(([id, route]) => plates[id].route !== route)
      .map(([id, route]) => `${plates[id].plate}: ${routes[plates[id].route] || 'sin ruta activa'} → ${routes[route]}`)
      .join('; ');
  }

  function render() {
    const selected = checked('vehicles').filter(id => Object.hasOwn(plates, id));
    const baseRoutes = checked('routes');
    empty.hidden = Boolean(selected.length);
    container.replaceChildren(...selected.map(id => {
      const field = document.createElement('div');
      field.className = 'field';
      const select = document.createElement('select');
      select.id = `plate-route-${id}`;
      select.className = 'form-select';
      select.dataset.plate = id;
      select.required = true;
      select.append(new Option('Seleccione la ruta base', ''), ...entries.map(([key, name]) => new Option(name, key)));
      select.value = explicit.get(id) || plates[id].route || (baseRoutes.length === 1 ? baseRoutes[0] : '');
      select.addEventListener('change', () => {
        if (select.value) explicit.set(id, select.value); else explicit.delete(id);
        sync();
      });
      const label = document.createElement('label');
      label.htmlFor = select.id;
      label.textContent = `Ruta de ${plates[id].plate}`;
      field.append(label, select);
      return field;
    }));
    sync();
  }
  form.addEventListener('change', event => {
    if (['vehicles', 'routes'].includes(event.target.name)) render();
  });
  render();
})();
