export function parseValues(raw) {
  const input = raw.replace(/\r\n?/g, '\n').replace(/^\n+|\n+$/g, '');
  const grouped = /^\d{1,3}(,\d{3})+$/;
  const parts = /[\t\n]/.test(input) ? input.split(/[\t\n]/)
    : grouped.test(input.trim()) ? [input] : input.split(',');
  const values = parts.map(part => {
    const text = part.trim();
    const normalized = grouped.test(text) ? text.replaceAll(',', '') : text;
    const value = Number(normalized);
    if (!/^\d+$/.test(normalized) || !Number.isSafeInteger(value)) {
      throw new Error('Paste whole, nonnegative numbers. Enter 0 for empty fields.');
    }
    return value;
  });
  if (values.length === 11 && values.slice(0, 10).reduce((sum, value) => sum + value, 0) === values[10]) {
    values.pop();
  }
  if (values.length !== 1 && values.length !== 10) {
    throw new Error('Paste ten age and sex counts, or one Indicator Value. Leave out the monthly total.');
  }
  return values;
}

export function parseReportClipboard(raw) {
  const input = raw.trim().replace(/\r\n?/g, '\n');
  const endOfHeader = input.indexOf('\n');
  const header = endOfHeader < 0 ? '' : input.slice(0, endOfHeader);
  const metadata = header.match(/^ACTIVITY-INFO\t(\d{4}-(?:0[1-9]|1[0-2]))\t(IND\d{2,4}-\d+)$/i);
  if (!metadata) {
    throw new Error('Select one month in Activity Info and use Copy figures. The extension needs the copied month and indicator.');
  }
  return {month:metadata[1], indicator:metadata[2].toUpperCase(), values:parseValues(input.slice(endOfHeader + 1))};
}
