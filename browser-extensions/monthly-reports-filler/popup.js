import {monthlyReportForm} from './form.js';
import {parseReportClipboard} from './values.js';

const values = document.getElementById('values');
const fill = document.getElementById('fill');
const status = document.getElementById('status');
const record = document.querySelector('.record-info');
const breakdown = document.getElementById('breakdown');
const singleValue = document.getElementById('single-value');
const cells = breakdown.querySelectorAll('td');
let report;
let pending = false;

function refreshControls() {
  values.disabled = pending;
  fill.disabled = pending || !report;
  fill.textContent = pending ? 'Checking record…' : 'Check and paste values';
}

function announce(message, error = false, issues) {
  globalThis.renderMonthlyReportFeedback(status, message, issues);
  status.toggleAttribute('data-error', error);
}

values.addEventListener('input', () => {
  report = undefined;
  announce('');
  if (values.value.trim()) {
    try {
      report = parseReportClipboard(values.value);
    } catch (error) {
      announce(error.message, true);
    }
  }

  record.hidden = !report;
  breakdown.hidden = report?.values.length !== 10;
  singleValue.hidden = report?.values.length !== 1;
  if (report) {
    document.getElementById('record-month').textContent = report.month;
    document.getElementById('record-indicator').textContent = report.indicator;
    if (report.values.length === 1) {
      singleValue.querySelector('dd').textContent = report.values[0].toLocaleString();
    } else {
      cells.forEach((cell, index) => {
        const value = report.values[index];
        cell.textContent = value.toLocaleString();
        cell.classList.toggle('has-value', value > 0);
      });
    }
  }
  refreshControls();
});

fill.addEventListener('click', async () => {
  if (pending || !report) return;
  pending = true;
  refreshControls();
  announce('');
  try {
    const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
    if (tab?.id === undefined) throw new Error('No active reporting tab was found.');
    const [response] = await chrome.scripting.executeScript({
      target: {tabId: tab.id},
      func: monthlyReportForm,
      args: [report],
    });
    const result = response?.result;
    if (!Number.isInteger(result?.filled)) {
      announce(result?.error || 'Unable to fill the reporting fields.', true, result?.issues);
      return;
    }
    announce(result.filled
      ? `${result.filled} ${result.filled === 1 ? 'field updated' : 'fields updated'}. Review and save the record on the platform.`
      : 'The month and indicator match. The fields already have the copied values.');
  } catch (error) {
    announce(error.message || 'Unable to access the reporting tab.', true);
  } finally {
    pending = false;
    refreshControls();
  }
});
