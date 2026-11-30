(() => {
  const normalize = text => text.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLocaleLowerCase('es').trim();

  window.createScheduleProducerPicker = (root, {onChange, limit = Infinity} = {}) => {
    const search = root.querySelector('[data-producer-search]');
    const options = root.querySelector('[data-producer-options]');
    const picked = root.querySelector('[data-selected]');
    const clear = root.querySelector('[data-clear-producers]');
    const caption = root.querySelector('[data-producer-caption]');
    let choices = [];
    let selected = new Set();
    let hasRoutes = false;

    function choiceButton({id, label}, add) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = add ? `+ ${label}` : `${label} ×`;
      button.setAttribute('aria-label', `${add ? 'Agregar' : 'Quitar'} ${label}`);
      button.addEventListener('click', () => {
        const siblings = button.parentElement;
        const index = Array.from(siblings.children).indexOf(button);
        if (add) selected.add(id);
        else selected.delete(id);
        onChange?.(id, add);
        render();
        const next = siblings.children[Math.min(index, siblings.children.length - 1)];
        (next || search).focus({preventScroll: true});
      });
      return button;
    }

    function render() {
      const query = normalize(search.value);
      const available = choices.filter(item => item.available !== false && !selected.has(item.id));
      const matches = available.filter(item => item.search.includes(query));
      const reachedLimit = selected.size >= limit;
      picked.replaceChildren(...choices.filter(item => selected.has(item.id)).map(item => choiceButton(item, false)));
      options.replaceChildren(...(reachedLimit ? [] : matches.slice(0, 500).map(item => choiceButton(item, true))));
      clear.disabled = selected.size === 0;

      const messages = [`${selected.size} seleccionados`];
      if (!hasRoutes) messages.push('Seleccione al menos una ruta para ver sus productores');
      else if (reachedLimit) messages.push(`Máximo de ${limit} productores por asignación`);
      else if (!available.length) messages.push('No hay más productores disponibles');
      else if (!matches.length) messages.push('No hay coincidencias');
      else if (matches.length > 500) messages.push('Escriba para acotar los resultados');
      else messages.push(`${matches.length} disponibles`);
      caption.textContent = messages.join(' · ');
    }

    search.addEventListener('input', render);
    search.addEventListener('keydown', event => {
      if (event.key === 'Enter') event.preventDefault();
    });
    clear.addEventListener('click', () => {
      for (const id of selected) onChange?.(id, false);
      selected.clear();
      render();
      search.focus();
    });
    root.hidden = false;

    return (items, selection, routesSelected) => {
      choices = items.map(item => ({...item, search: normalize(item.label)}));
      selected = selection;
      hasRoutes = routesSelected;
      render();
    };
  };
})();
