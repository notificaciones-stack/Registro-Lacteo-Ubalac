(() => {
  const normalize = text => text.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLocaleLowerCase('es').trim();
  const pageSize = 200;

  window.createScheduleProducerPicker = (root, {onChange, onRouteChange, limit = Infinity} = {}) => {
    const search = root.querySelector('[data-producer-search]');
    const options = root.querySelector('[data-producer-options]');
    const picked = root.querySelector('[data-selected]');
    const addAll = root.querySelector('[data-add-all-producers]');
    const clear = root.querySelector('[data-clear-producers]');
    const caption = root.querySelector('[data-producer-caption]');
    const more = root.querySelector('[data-more-producers]');
    let choices = [];
    let selected = new Set();
    let hasRoutes = false;
    let visibleCount = pageSize;

    const availableChoices = () => choices.filter(item => item.available && !selected.has(item.id));

    function selectProducers(items) {
      for (const {id} of items.slice(0, Math.max(0, limit - selected.size))) {
        selected.add(id);
        onChange?.(id, true);
      }
    }

    function choiceButton({id, label, active}, add, disabled = false) {
      const button = document.createElement('button');
      button.type = 'button';
      button.disabled = disabled;
      const title = active ? label : `${label} (inactivo)`;
      button.textContent = disabled ? title : add ? `+ ${title}` : `${title} ×`;
      if (!disabled) button.setAttribute('aria-label', `${add ? 'Agregar' : 'Quitar'} ${label}`);
      button.addEventListener('click', () => {
        const container = add ? options : picked;
        const index = [...container.querySelectorAll('button:enabled')].indexOf(button);
        if (add) selected.add(id);
        else selected.delete(id);
        onChange?.(id, add);
        render();
        const buttons = container.querySelectorAll('button:enabled');
        const next = buttons[Math.min(index, buttons.length - 1)];
        (next || search).focus({preventScroll: true});
      });
      return button;
    }

    function renderGroups(items, reachedLimit) {
      const groups = new Map();
      for (const item of items) {
        if (!groups.has('producers')) {
          const group = document.createElement('div');
          group.className = 'planner-producer-group';
          group.setAttribute('role', 'group');
          group.setAttribute('aria-label', 'Productores');
          const heading = document.createElement('strong');
          heading.textContent = 'Productores';
          group.append(heading);
          groups.set('producers', group);
        }
        groups.get('producers').append(choiceButton(item, true, reachedLimit || !item.available));
      }
      options.replaceChildren(...groups.values());
    }

    function render() {
      const query = normalize(search.value);
      const available = availableChoices();
      const matches = choices.filter(item => !selected.has(item.id) && item.search.includes(query));
      const reachedLimit = selected.size >= limit;
      picked.replaceChildren(...choices.filter(item => selected.has(item.id)).map(item => {
        const entry = document.createElement('div');
        entry.className = 'planner-picked-item';
        entry.append(choiceButton(item, false));
        const route = document.createElement('select');
        route.className = 'form-select';
        route.setAttribute('aria-label', `Ruta programada para ${item.label}`);
        route.append(new Option('Seleccione una ruta…', ''));
        for (const option of routeChoices) route.append(new Option(option.label, option.id));
        route.value = producerRoutes.get(item.id) || '';
        route.disabled = !routeChoices.length;
        route.addEventListener('change', () => onRouteChange?.(item.id, route.value));
        entry.append(route);
        return entry;
      }));
      renderGroups(matches.slice(0, visibleCount), reachedLimit);
      more.hidden = matches.length <= visibleCount;
      clear.disabled = selected.size === 0;
      addAll.disabled = !hasRoutes || reachedLimit || !available.length;
      const capacity = limit - selected.size;
      addAll.textContent = capacity > 0 && available.length > capacity
        ? `Agregar ${capacity} hasta el límite`
        : 'Agregar todos los productores';

      const messages = [`${selected.size} seleccionados`];
      if (!hasRoutes) messages.push('Seleccione al menos una ruta para agregar productores');
      else if (reachedLimit) messages.push(`Máximo de ${limit} productores por asignación`);
      else messages.push(`${matches.filter(item => item.available).length} disponibles`);
      if (!matches.length) messages.push(query ? 'No hay coincidencias' : 'No hay otros productores para mostrar');
      else if (!more.hidden) messages.push(`Mostrando ${visibleCount} de ${matches.length}`);
      caption.textContent = messages.join(' · ');
    }

    search.addEventListener('input', () => {
      visibleCount = pageSize;
      render();
    });
    search.addEventListener('keydown', event => {
      if (event.key === 'Enter') event.preventDefault();
    });
    addAll.addEventListener('click', () => {
      selectProducers(availableChoices());
      render();
      search.focus();
    });
    clear.addEventListener('click', () => {
      for (const id of selected) onChange?.(id, false);
      selected.clear();
      render();
      search.focus();
    });
    more.addEventListener('click', () => {
      visibleCount += pageSize;
      const scrollTop = options.scrollTop;
      render();
      options.scrollTop = scrollTop;
      if (more.hidden) search.focus({preventScroll: true});
    });
    root.hidden = false;

    let routeChoices = [];
    let producerRoutes = new Map();
    return (items, selection, routesSelected, routes, assignments) => {
      choices = items.map(item => ({...item, search: normalize(item.label)}));
      selected = selection;
      hasRoutes = routesSelected;
      routeChoices = routes || [];
      producerRoutes = assignments || new Map();
      render();
    };
  };
})();
