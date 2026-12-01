(() => {
  const sprite = document.currentScript.dataset.sprite;
  const svgNamespace = 'http://www.w3.org/2000/svg';
  const iconsByType = {
    date: 'calendar', 'datetime-local': 'calendar', time: 'clock', email: 'mail',
    password: 'key', file: 'camera', search: 'search',
  };
  const iconsByField = {
    q: 'search', query: 'search', driver: 'drivers', producer: 'producers', producers: 'producers',
    vehicle: 'vehicles', plate: 'vehicles', route: 'routes', routes: 'routes', trip: 'trips',
    sleep_hours: 'moon', sleepy: 'moon', rested: 'moon', fatigue: 'fatigue',
    odometer_km: 'scale', gallons: 'fuel', liters: 'scale', total_price: 'money', price: 'money',
    review_status: 'check', status: 'check', safe_to_operate: 'check',
  };
  const selector = 'label, legend, button.button[type="submit"], button.button:not([type])';

  function withIcon(element, name) {
    if (element.querySelector('svg') || element.hidden || element.classList.contains('sr-only')) return;
    const svg = document.createElementNS(svgNamespace, 'svg');
    const use = document.createElementNS(svgNamespace, 'use');
    svg.setAttribute('class', 'form-icon');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('focusable', 'false');
    use.setAttribute('href', `${sprite}#${name}`);
    svg.append(use);
    element.prepend(svg);
  }

  function decorate(element) {
    const form = element.closest('form');
    if (!form) return;
    if (element.tagName === 'BUTTON') {
      withIcon(element, form.method === 'get' ? 'search' : element.classList.contains('button-danger') ? 'warning' : 'check');
      return;
    }
    const control = element.control || element.querySelector('input, select, textarea')
      || (element.nextElementSibling?.matches('input, select, textarea') ? element.nextElementSibling : null)
      || (element.tagName === 'LEGEND' ? element.parentElement.querySelector('input, select, textarea') : null);
    if (!control) {
      if (element.tagName === 'LEGEND') withIcon(element, 'clipboard');
      return;
    }
    if (element.tagName === 'LABEL' && ['radio', 'checkbox', 'hidden'].includes(control.type)) return;
    const field = control.dataset.field || control.name.replace(/^.*-\d+-/, '');
    withIcon(element, iconsByField[field] || iconsByType[control.type] || 'clipboard');
  }

  function scan(root) {
    if (root.matches?.(selector)) decorate(root);
    root.querySelectorAll(selector).forEach(decorate);
  }

  scan(document);
  // New planner rows and replaced filter results can contain controls of their own.
  new MutationObserver(records => {
    for (const record of records) {
      for (const node of record.addedNodes) if (node instanceof HTMLElement) scan(node);
    }
  }).observe(document.body, {childList: true, subtree: true});
})();
