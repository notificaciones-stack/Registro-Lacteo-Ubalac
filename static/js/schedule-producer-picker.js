(() => {
  const normalize = text => text.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLocaleLowerCase('es').trim();
  const pageSize = 200;

  window.createScheduleProducerPicker = (root, {onChange, limit = Infinity} = {}) => {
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

    const availableRoutedChoices = () => choices.filter(
      item => (item.routes || (item.route ? [item.route] : [])).length && item.available && !selected.has(item.id),
    );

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
        if (!groups.has(item.route)) {
          const group = document.createElement('div');
          group.className = 'planner-producer-group';
          group.setAttribute('role', 'group');
          group.setAttribute('aria-label', item.route_label);
          const heading = document.createElement('strong');
          heading.textContent = item.route_label;
          group.append(heading);
          groups.set(item.route, group);
        }
        groups.get(item.route).append(choiceButton(item, true, reachedLimit || !item.available));
      }
      options.replaceChildren(...groups.values());
    }

    function render() {
      const query = normalize(search.value);
      const available = availableRoutedChoices();
      const matches = choices.filter(item => !selected.has(item.id) && item.search.includes(query));
      const reachedLimit = selected.size >= limit;
      picked.replaceChildren(...choices.filter(item => selected.has(item.id)).map(item => choiceButton(item, false)));
      renderGroups(matches.slice(0, visibleCount), reachedLimit);
      more.hidden = matches.length <= visibleCount;
      clear.disabled = selected.size === 0;
      addAll.disabled = !hasRoutes || reachedLimit || !available.length;
      const capacity = limit - selected.size;
      addAll.textContent = capacity > 0 && available.length > capacity
        ? `Agregar ${capacity} hasta el límite`
        : 'Agregar todos los de las rutas';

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
      selectProducers(availableRoutedChoices());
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

    return (items, selection, routesSelected, addedRoute) => {
      choices = items.map(item => ({...item, search: normalize(`${item.label} ${item.route_label}`)}));
      selected = selection;
      hasRoutes = routesSelected;
      if (addedRoute) selectProducers(availableRoutedChoices().filter(
        item => !item.alreadyAssigned && (item.routes || [item.route]).includes(addedRoute),
      ));
      render();
    };
  };
})();
