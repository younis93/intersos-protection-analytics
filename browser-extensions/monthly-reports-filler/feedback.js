globalThis.renderMonthlyReportFeedback = (container, message, issues) => {
  if (!issues?.length) {
    container.textContent = message;
    return;
  }

  const document = container.ownerDocument;
  const card = document.createElement('div');
  card.className = 'monthly-report-check';
  const heading = document.createElement('strong');
  heading.textContent = message;
  const summary = document.createElement('p');
  summary.textContent = 'Paste blocked. No fields were changed.';

  const table = document.createElement('table');
  table.className = 'monthly-report-check-table';
  table.setAttribute('aria-label', 'Copied figures compared with the open record');
  const header = table.createTHead().insertRow();
  for (const label of ['Field', 'Copied', 'Open record']) {
    const cell = document.createElement('th');
    cell.scope = 'col';
    cell.textContent = label;
    header.append(cell);
  }
  const rows = table.createTBody();
  for (const {label, copied, actual, ambiguous} of issues) {
    const row = rows.insertRow();
    const field = document.createElement('th');
    field.scope = 'row';
    field.textContent = label;
    row.append(field);
    row.insertCell().textContent = copied;
    row.insertCell().textContent = actual ?? (ambiguous ? 'Multiple values found' : 'Could not verify');
  }

  const next = document.createElement('p');
  next.textContent = issues.some(issue => issue.actual === null)
    ? 'Make sure the selected month and indicator are visible in the record, then try again.'
    : 'Open the matching record, or copy the figures for this record and try again.';
  card.append(heading, summary, table, next);
  container.replaceChildren(card);
};
