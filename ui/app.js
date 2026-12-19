// Console shell. The browser never holds a token: it signs in through the platform BFF on this same
// origin (/bff) and only ever has the BFF's session cookie. Text reaches the page through textContent.
const $ = (id) => document.getElementById(id);
const say = (text) => { $('message').textContent = text; };

const xsrf = () => decodeURIComponent(document.cookie.match(/(?:^|; )XSRF-TOKEN=([^;]*)/)?.[1] ?? '');
const bff = (path, options = {}) => fetch(`/bff${path}`, {
  ...options,
  headers: { 'Content-Type': 'application/json', 'X-XSRF-TOKEN': xsrf(), ...options.headers },
});

function show(session) {
  $('sign-in').hidden = session.authenticated;
  $('signed-in').hidden = !session.authenticated;
  $('who').textContent = session.user?.email ?? '';
}

async function start() {
  const ready = await fetch('/readyz').catch(() => null);
  $('service').textContent = ready?.ok ? 'Service is ready.' : 'Service is not ready.';
  const session = await fetch('/bff/session').catch(() => null);
  if (!session?.ok) return say('Sign-in is not available on this address yet.');
  show(await session.json());
}

$('sign-in').addEventListener('submit', async (event) => {
  event.preventDefault();
  say('');
  const { username, password } = Object.fromEntries(new FormData(event.target));
  const response = await bff('/login', { method: 'POST', body: JSON.stringify({ username, password }) });
  if (response.ok) { event.target.reset(); return show(await response.json()); }
  say(response.status === 401 ? 'Wrong e-mail or password.' : 'Sign-in failed. Try again later.');
});

$('sign-out').addEventListener('click', async () => {
  await bff('/logout', { method: 'POST' });
  show({ authenticated: false });
});

start();
