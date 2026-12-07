(() => {
  function rememberField(field) {
    delete globalThis.monthlyReportPasteTarget;
    if (field instanceof HTMLInputElement
      && field.matches('input[type="text"], input[type="number"], input[type="tel"], input:not([type])')
      && !field.matches(':disabled, [readonly], [aria-disabled="true"], [aria-readonly="true"]')) {
      globalThis.monthlyReportPasteTarget = {field, url: location.href, id: crypto.randomUUID()};
    }
    return globalThis.monthlyReportPasteTarget;
  }

  document.addEventListener('contextmenu', event => {
    if (event.isTrusted) rememberField(event.composedPath()[0]);
  }, true);

  let notice;
  let prompt;
  let dismissTimer;
  const container = () => document.querySelector('dialog[open]') ?? document.body ?? document.documentElement;

  function showStatus(message, error, issues) {
    clearTimeout(dismissTimer);
    notice?.remove();
    notice = document.createElement('div');
    notice.className = 'monthly-reports-filler-notice';
    notice.setAttribute('role', error ? 'alert' : 'status');
    notice.toggleAttribute('data-error', error);
    globalThis.renderMonthlyReportFeedback(notice, message, issues);
    container().append(notice);
    if (issues?.length) {
      const close = document.createElement('button');
      close.type = 'button';
      close.className = 'monthly-reports-filler-dismiss';
      close.textContent = 'Dismiss';
      close.addEventListener('click', () => notice.remove());
      notice.append(close);
    } else {
      dismissTimer = setTimeout(() => notice.remove(), error ? 12000 : 6500);
    }
  }

  function promptForClipboard(contextId) {
    prompt?.remove();
    prompt = document.createElement('section');
    const panel = prompt;
    panel.className = 'monthly-reports-filler-notice monthly-reports-filler-prompt';
    panel.setAttribute('aria-label', 'Paste report figures');
    const label = document.createElement('label');
    label.textContent = 'Paste the copied figures here to check and fill this record.';
    const input = document.createElement('textarea');
    input.rows = 2;
    input.placeholder = 'Press Ctrl+V';
    label.append(input);
    const cancel = document.createElement('button');
    cancel.type = 'button';
    cancel.textContent = 'Cancel';
    cancel.addEventListener('click', () => {
      panel.remove();
      const target = globalThis.monthlyReportPasteTarget;
      if (target?.id === contextId) target.field.focus({preventScroll: true});
    });
    input.addEventListener('paste', async event => {
      event.preventDefault();
      event.stopPropagation();
      if (input.disabled || !event.isTrusted) return;
      input.disabled = true;
      try {
        const text = event.clipboardData?.getData('text/plain') ?? '';
        const result = await chrome.runtime.sendMessage({type: 'apply-report-clipboard', contextId, text});
        panel.remove();
        showStatus(result?.error || result?.message || 'Unable to fill the reporting fields.', !result?.message, result?.issues);
      } catch (error) {
        panel.remove();
        showStatus(error.message, true);
      }
    });
    panel.append(label, cancel);
    container().append(panel);
    input.focus({preventScroll: true});
  }

  chrome.runtime.onMessage.addListener((message, _sender, respond) => {
    if (message.type === 'report-paste-shortcut') {
      if (!document.hasFocus()) return;
      const target = rememberField(document.activeElement);
      if (!target) return;
      void chrome.runtime.sendMessage({type: 'report-paste-from-shortcut', contextId: target.id}).catch(
        () => showStatus('Refresh ActivityInfo, then try the shortcut again.', true),
      );
      respond(true);
    } else if (message.type === 'get-report-paste-target') {
      const target = message.useFocusedField
        ? rememberField(document.activeElement) : globalThis.monthlyReportPasteTarget;
      respond(target ? {url: target.url, id: target.id} : null);
    } else if (message.type === 'report-paste-status') {
      showStatus(message.message, message.error, message.issues);
      respond(true);
    } else if (message.type === 'prompt-report-clipboard') {
      promptForClipboard(message.contextId);
      respond(true);
    }
  });
})();
