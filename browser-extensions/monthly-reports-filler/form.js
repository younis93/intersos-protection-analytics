// Chrome serializes this function into the active tab's isolated world.
export async function monthlyReportForm(report, contextId) {
  const selector = 'input[type="text"], input[type="number"], input[type="tel"], input:not([type])';
  const headings = document.querySelectorAll('h1, h2, [role="heading"]');
  const isMonthlyReports = [...headings].some(heading =>
    /^(?:edit|add|create|new) record in monthly reports$/i.test(heading.textContent.replace(/\s+/g, ' ').trim()),
  );
  if (!isMonthlyReports) return {error:'Open an editable Monthly Reports record before using the extension.'};

  const editable = field => field instanceof HTMLInputElement && field.matches(selector)
    && !field.matches(':disabled, [readonly], [aria-disabled="true"], [aria-readonly="true"]')
    && field.getClientRects().length > 0 && getComputedStyle(field).visibility !== 'hidden';
  const matchesValue = (field, value) => field.value.trim() !== ''
    && Number(field.value.replaceAll(',', '')) === value;

  function verifyRecord(scope, expected) {
    const controlSelector = 'input, select, textarea, button, [role="combobox"], [role="textbox"]';
    const visible = node => node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden';
    const excluded = '[role="listbox"], [role="option"], [role="menu"], option, [hidden], [aria-hidden="true"]';
    const captionMatches = (text, field) => (text ?? '').trim().replace(/(?:\s*[:*]|\s+\(required\)|\s+required)+$/i, '')
      .match(field === 'month' ? /^month$/i : /^indicators?$/i);
    const normalize = text => text.normalize('NFKC').replace(/[\u2010-\u2015]/g, '-');
    const rendered = node => visible(node) && !node.closest(excluded);

    function renderedText(node) {
      const walker = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
      const parts = [];
      while (walker.nextNode()) {
        const text = walker.currentNode;
        if (text.textContent.trim() && text.parentElement && rendered(text.parentElement)) parts.push(text.textContent);
      }
      return parts.join(' ');
    }

    const selectedText = control => {
      if (control instanceof HTMLSelectElement) return [...control.selectedOptions].map(option => `${option.value} ${option.textContent}`).join(' ');
      if (control instanceof HTMLInputElement || control instanceof HTMLTextAreaElement) {
        if (control.matches('[type="search"], [aria-autocomplete], [aria-expanded="true"]')) return control.getAttribute('aria-valuetext') ?? '';
        return [control.value, control.getAttribute('aria-valuetext')].filter(Boolean).join(' ');
      }
      return control.getAttribute('aria-valuetext') || renderedText(control);
    };

    function readField(root, field) {
      const pattern = field === 'month' ? /\b\d{4}-(?:0[1-9]|1[0-2])\b/g : /\bIND\d{2,4}\s*-\s*\d+\b/gi;
      const extract = text => (normalize(text).match(pattern) ?? []).map(value => value.toUpperCase().replace(/\s/g, ''));
      const controlsIn = node => [node, ...node.querySelectorAll(controlSelector)]
        .filter(control => control.matches(controlSelector) && rendered(control));
      const displayValues = node => {
        // Read native selections and the display text next to custom search inputs.
        const displayed = controlsIn(node).map(selectedText);
        const text = renderedText(node);
        return [...displayed.flatMap(extract), ...extract(text)];
      };
      const values = new Set();
      for (const control of root.querySelectorAll(controlSelector)) {
        if (!rendered(control)) continue;
        const labels = [
          control.getAttribute('aria-label'),
          ...(control.getAttribute('aria-labelledby') ?? '').split(/\s+/).map(id => document.getElementById(id)?.textContent),
          ...[...control.labels ?? []].map(renderedText),
        ];
        if (labels.some(label => captionMatches(label, field))) extract(selectedText(control)).forEach(value => values.add(value));
      }
      if (values.size) return values;

      // Only look around the matching caption, never for indicator codes on the page at large.
      const captions = 'label, legend, dt, th, span, p, div, strong, h2, h3, h4, h5, h6';
      for (const label of root.querySelectorAll(captions)) {
        if (!rendered(label) || !captionMatches(renderedText(label), field)) continue;
        for (let anchor = label, depth = 0; anchor && anchor !== root && depth < 5; anchor = anchor.parentElement, depth++) {
          if (!captionMatches(renderedText(anchor), field)) break;
          let found = [];
          for (let display = anchor.nextElementSibling, steps = 0; display && steps < 3; display = display.nextElementSibling, steps++) {
            if (!rendered(display)) continue;
            const text = renderedText(display);
            if (captionMatches(text, 'month') || captionMatches(text, 'indicator')) break;
            found = displayValues(display);
            if (found.length) break;
            if (text && !controlsIn(display).length) break;
          }
          if (!found.length && anchor.parentElement && anchor.parentElement !== root
            && ![...anchor.parentElement.querySelectorAll(captions)].some(child => rendered(child)
              && captionMatches(renderedText(child), field === 'month' ? 'indicator' : 'month'))) {
            found = displayValues(anchor.parentElement);
          }
          if (found.length) {
            found.forEach(value => values.add(value));
            break;
          }
        }
      }
      return values;
    }

    const issues = [];
    for (const [field, label] of [['month', 'Month'], ['indicator', 'Indicator']]) {
      let candidates = readField(scope, field);
      if (!candidates.size && scope !== document) candidates = readField(document, field);
      const actual = candidates.size === 1 ? candidates.values().next().value : null;
      if (actual !== expected[field]) {
        issues.push({label, copied: expected[field], actual, ambiguous: candidates.size > 1});
      }
    }
    if (!issues.length) return {};
    const fields = issues.map(issue => issue.label.toLowerCase()).join(' and ');
    return {
      error: issues.some(issue => issue.actual === null)
        ? `Check the record’s ${fields}`
        : issues.length === 1 ? `${issues[0].label} does not match` : 'Month and indicator do not match',
      issues,
    };
  }

  const values = report?.values;
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(report?.month)
    || !/^IND\d{2,4}-\d+$/.test(report?.indicator) || ![1, 10].includes(values?.length)
    || values.some(value => !Number.isSafeInteger(value) || value < 0)) {
    return {error:'Paste the month, indicator and figures copied from Activity Info.'};
  }
  let first = document.activeElement;
  if (contextId !== undefined) {
    const target = globalThis.monthlyReportPasteTarget;
    if (target?.id !== contextId || target.url !== location.href || !target.field.isConnected) {
      return {error:'The selected field changed. Right-click the first reporting field again.'};
    }
    delete globalThis.monthlyReportPasteTarget;
    first = target.field;
  }
  if (!editable(first)) return {error:contextId === undefined
    ? 'Click the first text field in the report, then reopen the extension.'
    : 'Right-click the first editable reporting field, then select Check and paste values.'};
  const scope = first.form ?? first.closest('[role="form"]') ?? document;
  const verification = verifyRecord(scope, report);
  if (verification.error) return verification;
  const ages = ['0-4', '5-11', '12-17', '18-59', '60+'];
  const expected = values.length === 1
    ? [{key:'value', label:'Indicator Value'}]
    : ['Males', 'Females'].flatMap(sex => ages.map(age => ({key:`${sex.toLowerCase()} ${age}`, label:`${sex} (${age} Years)`})));

  function reportingLabel(text) {
    const normalized = text.toLowerCase().normalize('NFKC').replace(/[\u2010-\u2015]/g, '-')
      .replace(/\s*-\s*/g, '-').replace(/\s*\+/g, '+');
    const demographic = normalized.match(/\b(male|female)s?\s*\(?\s*(0-4|5-11|12-17|18-59|60\+)(?=\s|\)|$)/);
    if (demographic) return `${demographic[1]}s ${demographic[2]}`;
    return /\bindicator\s+value\b/.test(normalized) ? 'value' : '';
  }

  function fieldLabel(field) {
    const labels = [
      field.getAttribute('aria-label'),
      ...(field.getAttribute('aria-labelledby') ?? '').split(/\s+/)
        .map(id => document.getElementById(id)?.textContent),
      ...[...field.labels ?? []].map(label => label.textContent),
    ];
    for (const label of labels) {
      const key = reportingLabel(label ?? '');
      if (key) return key;
    }
    // Some forms render field headings as ordinary text in a field wrapper.
    for (let parent = field.parentElement, depth = 0; parent && parent !== scope && depth < 5; parent = parent.parentElement, depth++) {
      if ([...parent.querySelectorAll(selector)].filter(editable).length !== 1) break;
      const key = reportingLabel(parent.innerText ?? '');
      if (key) return key;
    }
    return '';
  }

  if (fieldLabel(first) !== expected[0].key) {
    return {error:`Start by selecting the ${expected[0].label} field.`};
  }
  const candidates = [...scope.querySelectorAll(selector)].filter(editable).map(field => ({field, key:fieldLabel(field)}));
  const fields = [];
  for (const {key, label} of expected) {
    const matches = candidates.filter(candidate => candidate.key === key);
    if (matches.length !== 1) return {error:`The form does not have exactly one editable ${label} field. No values were entered.`};
    fields.push(matches[0].field);
  }
  const invalid = fields.findIndex((field, index) => {
    const validator = field.cloneNode(false);
    const input = String(values[index]);
    validator.value = input;
    return validator.value !== input || (validator.maxLength >= 0 && input.length > validator.maxLength) || !validator.validity.valid;
  });
  if (invalid >= 0) return {error:`${expected[invalid].label} does not accept ${values[invalid]}.`};
  const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
  const changes = fields.map((field, index) => ({field, value:values[index]}))
    .filter(({field, value}) => !matchesValue(field, value));
  let applied = 0;
  for (const {field, value} of changes) {
    if (!field.isConnected || !editable(field)) break;
    field.focus({preventScroll:true});
    if (!field.isConnected || !editable(field)) break;
    setValue.call(field, String(value));
    field.dispatchEvent(new Event('input', {bubbles:true, composed:true}));
    field.dispatchEvent(new Event('change', {bubbles:true, composed:true}));
    applied++;
  }
  if (applied > 0) {
    changes[applied - 1].field.blur();
    // Let the form process its input, change and blur events before confirming.
    await new Promise(resolve => setTimeout(resolve, 0));
  }
  const accepted = fields.filter((field, index) => field.isConnected && matchesValue(field, values[index])).length;
  if (applied !== changes.length || accepted !== fields.length) {
    return {error:`${accepted} of ${fields.length} fields show the requested values. Review the form before saving.`};
  }
  return {filled:applied};
}
