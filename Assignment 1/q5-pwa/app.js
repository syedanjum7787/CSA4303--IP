const list = document.getElementById('list');
let notes = [];
try { notes = JSON.parse(localStorage.getItem('notes')) || []; } catch (e) {}

function render() {
  list.innerHTML = '';
  notes.forEach(n => {
    const li = document.createElement('li');
    li.textContent = n;
    list.appendChild(li);
  });
}
document.getElementById('form').addEventListener('submit', e => {
  e.preventDefault();
  const input = document.getElementById('note');
  notes.push(input.value);
  localStorage.setItem('notes', JSON.stringify(notes));
  input.value = '';
  render();
});
function showStatus() {
  document.getElementById('status').textContent = navigator.onLine ? 'Status: online' : 'Status: offline';
}
window.addEventListener('online', showStatus);
window.addEventListener('offline', showStatus);

document.getElementById('notify').addEventListener('click', async () => {
  if (!('Notification' in window) || !('serviceWorker' in navigator)) return alert('Notifications are not supported here');
  if (await Notification.requestPermission() === 'granted') {
    const reg = await navigator.serviceWorker.ready;
    reg.showNotification('Study Notes', { body: 'Notifications are enabled.', icon: 'icon-192.png' });
  }
});
if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js');
render();
showStatus();
