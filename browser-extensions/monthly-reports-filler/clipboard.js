const clipboard = document.querySelector('textarea');

chrome.runtime.onMessage.addListener((message, _sender, respond) => {
  if (message.type !== 'read-report-clipboard') return;
  try {
    clipboard.focus();
    clipboard.select();
    document.execCommand('paste');
    respond({text: clipboard.value});
  } catch {
    respond({});
  } finally {
    clipboard.value = '';
  }
});
