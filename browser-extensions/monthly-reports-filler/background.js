import {monthlyReportForm} from './form.js';
import {parseReportClipboard} from './values.js';

const menuId = 'monthly-report-paste';
const activityInfoPages = 'https://*.activityinfo.org/*';
let busy = false;

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: menuId,
      title: 'Check and paste values',
      contexts: ['editable'],
      documentUrlPatterns: [activityInfoPages],
    });
  });
});

async function readClipboard() {
  const url = chrome.runtime.getURL('clipboard.html');
  const contexts = await chrome.runtime.getContexts({contextTypes: ['OFFSCREEN_DOCUMENT'], documentUrls: [url]});
  if (!contexts.length) {
    await chrome.offscreen.createDocument({
      url: 'clipboard.html',
      reasons: ['CLIPBOARD'],
      justification: 'Read the report figures when the user selects Check and paste values.',
    });
  }
  try {
    const response = await chrome.runtime.sendMessage({type: 'read-report-clipboard'});
    if (!response?.text?.trim()) throw new Error('No clipboard text was available.');
    return response.text;
  } finally {
    await chrome.offscreen.closeDocument();
  }
}

const send = (tabId, frameId, message) => chrome.tabs.sendMessage(tabId, message, {frameId});

async function status(tabId, frameId, message, error = false, issues) {
  try {
    await send(tabId, frameId, {type: 'report-paste-status', message, error, issues});
  } catch {
    await chrome.action.setTitle({tabId, title: message}).catch(() => {});
    await chrome.action.setBadgeText({tabId, text: '!'}).catch(() => {});
  }
}

async function applyReport(tabId, frameId, contextId, text) {
  const report = parseReportClipboard(text);
  const [response] = await chrome.scripting.executeScript({
    target: {tabId, frameIds: [frameId]},
    func: monthlyReportForm,
    args: [report, contextId],
  });
  const result = response?.result;
  if (!Number.isInteger(result?.filled)) {
    throw Object.assign(new Error(result?.error || 'Unable to fill the reporting fields.'), {issues: result?.issues});
  }
  return result.filled
    ? `${result.filled} ${result.filled === 1 ? 'field updated' : 'fields updated'}. Review and save the record.`
    : 'The month and indicator match. The fields already have the copied values.';
}

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.tab?.id === undefined || typeof message.contextId !== 'string' ||
    !sender.url || !isActivityInfo(new URL(sender.url))) return;
  if (message.type === 'report-paste-from-shortcut') {
    void runPaste(sender.tab.id, sender.frameId ?? 0, new URL(sender.url), message.contextId);
    return;
  }
  if (message.type !== 'apply-report-clipboard' || typeof message.text !== 'string') return;
  applyReport(sender.tab.id, sender.frameId ?? 0, message.contextId, message.text).then(
    result => respond({message: result}),
    error => respond({error: error.message, issues: error.issues}),
  );
  return true;
});

function isActivityInfo(page) {
  return page.protocol === 'https:' && (page.hostname === 'activityinfo.org' || page.hostname.endsWith('.activityinfo.org'));
}

async function runPaste(tabId, frameId, page, contextId, fromKeyboard = false) {
  if (busy || !isActivityInfo(page)) return;
  busy = true;
  try {
    if (!contextId) {
      const request = {type: 'get-report-paste-target', useFocusedField: fromKeyboard};
      let target;
      try {
        target = await send(tabId, frameId, request);
      } catch {
        // An already-open tab may have lost its listener when the extension was reloaded.
        const frame = {tabId, frameIds: [frameId]};
        await chrome.scripting.insertCSS({target: frame, files: ['feedback.css', 'context.css']});
        await chrome.scripting.executeScript({target: frame, files: ['feedback.js', 'context.js']});
        target = await send(tabId, frameId, {...request, useFocusedField: true});
      }
      if (!target?.id || new URL(target.url).origin !== page.origin) {
        throw new Error(fromKeyboard
          ? 'Click the first editable reporting field, then press the shortcut again.'
          : 'Right-click the first editable reporting field, then select Check and paste values.');
      }
      contextId = target.id;
    }
    let text;
    try {
      text = await readClipboard();
    } catch {
      await send(tabId, frameId, {type: 'prompt-report-clipboard', contextId});
      return;
    }
    await status(tabId, frameId, await applyReport(tabId, frameId, contextId, text));
  } catch (error) {
    await status(tabId, frameId, error.message || 'Unable to paste the copied values.', true, error.issues);
  } finally {
    busy = false;
  }
}

chrome.contextMenus.onClicked.addListener((info, tab) => {
  const url = info.frameUrl ?? info.pageUrl;
  if (info.menuItemId === menuId && tab?.id !== undefined && url) {
    return runPaste(tab.id, info.frameId ?? 0, new URL(url));
  }
});

chrome.commands.onCommand.addListener(async (command, tab) => {
  if (command !== 'check-and-paste-values' || tab?.id === undefined || !tab.url) return;
  const page = new URL(tab.url);
  if (!isActivityInfo(page)) return;
  // The focused ActivityInfo frame responds, including when the form is embedded.
  const handled = await chrome.tabs.sendMessage(tab.id, {type: 'report-paste-shortcut'}).catch(() => false);
  if (!handled) await runPaste(tab.id, 0, page, undefined, true);
});
