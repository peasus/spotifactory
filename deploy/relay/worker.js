/**
 * Spotifactory PKCE Auth Relay
 *
 * Routes:
 *   POST /register           — Pi registers {session_id, authorize_url}, stored for 10 min
 *   GET  /:session_id        — Redirects user's browser to the stored Spotify authorize URL
 *   GET  /callback           — Spotify posts code here; stores it keyed by state (session_id)
 *   GET  /poll/:session_id   — Pi polls until code is available, then receives it
 *
 * Speaker key (the box's Spotify Soloist API key, src/spotifactory/player_login.py):
 *   A box that registers with key_secret gets a setup page that goes on, after
 *   the Spotify login (or on its own, with no authorize_url), to ask for the
 *   key. Spotify issues those per household, so the person setting the box up
 *   makes one and pastes it here.
 *   POST /key/:session_id      — the page sends {key} or {keep: true}
 *   GET  /poll-key/:session_id — the Pi (X-Key-Secret header) collects it once
 *
 * Requires a Workers KV namespace bound as SESSIONS.
 * Create with: wrangler kv namespace create SESSIONS
 * Then set the returned id in wrangler.toml.
 */

const SUCCESS_HTML = `<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Spotifactory</title>
  <style>
    body { font-family: sans-serif; text-align: center; padding: 60px 20px;
           background: #191414; color: #fff; }
    h1   { color: #A9C23F; font-size: 2em; margin-bottom: 0.5em; }
    p    { color: #ccc; }
  </style>
</head>
<body>
  <h1>&#10003; Connected!</h1>
  <p>Your Spotifactory is ready.<br>You can close this tab.</p>
</body>
</html>`;

const KEY_TTL = 1800;   // making a key takes a few minutes; keep the session 30 min
const SESSION_RE = /^[0-9a-f]{8,32}$/;
const SECRET_RE = /^[0-9a-f]{32,128}$/;
const KEY_RE = /^spak_[A-Za-z0-9_\-]{8,256}$/;
const KEY_PAGE_URL = 'https://developer.spotify.com/dashboard/soloist';

function keyPage(sessionId, { connected, hasKey }) {
  // sessionId is checked against SESSION_RE before it gets here.
  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Spotifactory setup</title>
  <style>
    body { font-family: -apple-system, system-ui, sans-serif; margin: 0; padding: 28px 20px 40px;
           background: #191414; color: #fff; line-height: 1.45; }
    main { max-width: 460px; margin: 0 auto; }
    h1   { color: #A9C23F; font-size: 1.5em; margin: 0 0 .2em; }
    h2   { font-size: 1.15em; margin: 1.6em 0 .4em; }
    p, li { color: #ddd; }
    ol   { padding-left: 1.3em; }
    .btn { display: block; width: 100%; box-sizing: border-box; text-align: center; padding: 14px;
           border-radius: 999px; border: 0; font-size: 1.05em; font-weight: 600; cursor: pointer;
           background: #A9C23F; color: #191414; text-decoration: none; margin: 12px 0; }
    .btn.ghost { background: transparent; color: #A9C23F; border: 2px solid #A9C23F; }
    textarea { width: 100%; box-sizing: border-box; font: 1em ui-monospace, monospace; padding: 12px;
               border-radius: 10px; border: 1px solid #555; background: #222; color: #fff; }
    .tip { font-size: .9em; color: #aaa; }
    .err { color: #ff8a80; min-height: 1.2em; }
    .step { color: #A9C23F; font-size: .85em; font-weight: 600; letter-spacing: .04em; text-transform: uppercase; }
    #done { display: none; }
  </style>
</head>
<body><main>
  <div id="ask">
    ${connected ? '<h1>&#10003; Spotify connected</h1>' : '<h1>Set up your speaker</h1>'}
    <p class="step">${connected ? 'Step 2 of 3' : 'Step 1 of 2'}: your speaker key</p>
    <p>Spotify asks each home to make its own key for a speaker like this one. It takes about a minute,
       with the Spotify login of whoever has <b>Premium</b> in your home.</p>
    <a class="btn" href="${KEY_PAGE_URL}" target="_blank" rel="noopener">Get my speaker key</a>
    <ol>
      <li>Log in with Spotify, and accept the terms if asked.</li>
      <li>Press <b>Generate</b>, then <b>Copy</b>.</li>
      <li>Come back to this page and paste it below.</li>
    </ol>
    <p class="tip">No Generate button? Press <b>Create app</b> first (any name will do), then open
       <a href="${KEY_PAGE_URL}" target="_blank" rel="noopener" style="color:#A9C23F">the key page</a> again.</p>
    <textarea id="key" rows="3" placeholder="spak_..." autocomplete="off" autocapitalize="off" spellcheck="false"></textarea>
    <button class="btn ghost" id="paste" type="button">Paste</button>
    <button class="btn" id="save" type="button">Save key</button>
    <p class="err" id="err"></p>
    ${hasKey ? '<p class="tip">This box already has a key.</p><button class="btn ghost" id="keep" type="button">Keep the key it has</button>' : ''}
  </div>
  <div id="done">
    <h1>&#10003; Key saved</h1>
    <p class="step">${connected ? 'Step 3 of 3' : 'Step 2 of 2'}: pick the speaker</p>
    <ol>
      <li>Open the <b>Spotify</b> app on this phone (on the same WiFi as the box).</li>
      <li>Tap the <b>speaker icon</b> at the bottom of the screen.</li>
      <li>Pick <b>Spotifactory</b>.</li>
    </ol>
    <p>The box says <b>Box can play now!</b> and you're done. You can close this page.</p>
  </div>
<script>
  const S = ${JSON.stringify(sessionId)};
  const $ = (id) => document.getElementById(id);
  async function send(body) {
    $('err').textContent = '';
    const r = await fetch('/key/' + S, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                         body: JSON.stringify(body) });
    if (r.ok) { $('ask').style.display = 'none'; $('done').style.display = 'block'; return; }
    $('err').textContent = r.status === 404
      ? 'This setup page has expired. Start again on the box.'
      : 'That doesn\\'t look like a speaker key. It starts with spak_ — copy it again from Spotify.';
  }
  $('save').onclick = () => {
    const key = $('key').value.replace(/\\s+/g, '');
    if (!/^spak_[A-Za-z0-9_\\-]{8,256}$/.test(key)) {
      $('err').textContent = 'That doesn\\'t look like a speaker key. It starts with spak_ — copy it again from Spotify.';
      return;
    }
    send({ key });
  };
  $('paste').onclick = async () => {
    try { $('key').value = (await navigator.clipboard.readText()).trim(); }
    catch { $('key').focus(); $('err').textContent = 'Press and hold in the box above, then tap Paste.'; }
  };
  if ($('keep')) $('keep').onclick = () => send({ keep: true });
</script>
</main></body>
</html>`;
}

function html(body, status = 200) {
  return new Response(body, { status, headers: { 'Content-Type': 'text/html; charset=utf-8',
                                                 'Cache-Control': 'no-store' } });
}

function isSpotifyAuthorizeUrl(value) {
  try {
    const u = new URL(value);
    return u.protocol === 'https:' && u.hostname === 'accounts.spotify.com'
      && u.pathname === '/authorize';
  } catch {
    return false;
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const { pathname } = url;

    // ------------------------------------------------------------------
    // POST /register — Pi registers the PKCE authorize URL for this session
    // ------------------------------------------------------------------
    if (request.method === 'POST' && pathname === '/register') {
      let body;
      try {
        body = await request.json();
      } catch {
        return new Response('Bad Request', { status: 400 });
      }
      const { session_id, authorize_url, key_secret, has_key } = body;
      if (!session_id || (!authorize_url && !key_secret)) {
        return new Response('Bad Request', { status: 400 });
      }
      // GET /:session_id redirects to this URL, so only accept Spotify's own
      // authorize page — otherwise anyone could use this domain to redirect
      // people to an arbitrary site (open redirect).
      if (!SESSION_RE.test(session_id)
          || (authorize_url && !isSpotifyAuthorizeUrl(authorize_url))
          || (key_secret && !SECRET_RE.test(key_secret))) {
        return new Response('Bad Request', { status: 400 });
      }
      const session = { authorize_url: authorize_url || null, code: null };
      if (key_secret) Object.assign(session, { key_secret, has_key: !!has_key, key: null, keep: false });
      await env.SESSIONS.put(
        session_id,
        JSON.stringify(session),
        { expirationTtl: key_secret ? KEY_TTL : 600 }
      );
      return new Response('OK', { status: 200 });
    }

    // ------------------------------------------------------------------
    // GET /callback — Spotify redirects here after user authorises
    // ------------------------------------------------------------------
    if (pathname === '/callback') {
      const code = url.searchParams.get('code');
      const state = url.searchParams.get('state');
      if (!code || !state) {
        return new Response('Bad Request', { status: 400 });
      }
      const stored = await env.SESSIONS.get(state, 'json');
      if (stored) {
        // Keep code available for 2 minutes — Pi should poll it up within seconds.
        // A box that also wants its speaker key keeps the session for that.
        await env.SESSIONS.put(
          state,
          JSON.stringify({ ...stored, code }),
          { expirationTtl: stored.key_secret ? KEY_TTL : 120 }
        );
        if (stored.key_secret && SESSION_RE.test(state)) {
          return html(keyPage(state, { connected: true, hasKey: stored.has_key }));
        }
      }
      return new Response(SUCCESS_HTML, {
        status: 200,
        headers: { 'Content-Type': 'text/html; charset=utf-8' },
      });
    }

    // ------------------------------------------------------------------
    // POST /key/:session_id — the setup page sends the speaker key
    // ------------------------------------------------------------------
    if (request.method === 'POST' && pathname.startsWith('/key/')) {
      const session_id = pathname.slice(5);
      const stored = SESSION_RE.test(session_id) && await env.SESSIONS.get(session_id, 'json');
      if (!stored || !stored.key_secret) {
        return new Response('Not Found', { status: 404 });
      }
      let body;
      try {
        body = await request.json();
      } catch {
        return new Response('Bad Request', { status: 400 });
      }
      const key = typeof body.key === 'string' ? body.key.replace(/\s+/g, '') : '';
      if (body.keep === true && stored.has_key) {
        stored.keep = true;
      } else if (KEY_RE.test(key)) {
        stored.key = key;
      } else {
        return new Response('Bad Request', { status: 400 });
      }
      await env.SESSIONS.put(session_id, JSON.stringify(stored), { expirationTtl: 600 });
      return new Response('OK', { status: 200 });
    }

    // ------------------------------------------------------------------
    // GET /poll-key/:session_id — Pi collects the key, once
    // ------------------------------------------------------------------
    if (pathname.startsWith('/poll-key/')) {
      const session_id = pathname.slice(10);
      const stored = SESSION_RE.test(session_id) && await env.SESSIONS.get(session_id, 'json');
      if (!stored || !stored.key_secret
          || request.headers.get('X-Key-Secret') !== stored.key_secret) {
        return new Response('Not Found', { status: 404 });
      }
      if (!stored.key && !stored.keep) {
        return new Response('Not Found', { status: 404 });
      }
      // Handed over once: nothing of it stays on the relay.
      await env.SESSIONS.delete(session_id);
      return new Response(JSON.stringify(stored.keep ? { keep: true } : { key: stored.key }), {
        status: 200,
        headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
      });
    }

    // ------------------------------------------------------------------
    // GET /poll/:session_id — Pi polls until code is present
    // ------------------------------------------------------------------
    if (pathname.startsWith('/poll/')) {
      const session_id = pathname.slice(6);
      const stored = await env.SESSIONS.get(session_id, 'json');
      if (!stored || !stored.code) {
        return new Response('Not Found', { status: 404 });
      }
      return new Response(JSON.stringify({ code: stored.code }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }

    // ------------------------------------------------------------------
    // GET /:session_id — User visits; redirect to Spotify authorize URL
    // ------------------------------------------------------------------
    if (pathname.length > 1) {
      const session_id = pathname.slice(1);
      const stored = await env.SESSIONS.get(session_id, 'json');
      if (!stored) {
        return new Response(
          'Session not found or expired. Please restart the setup on your device.',
          { status: 404 }
        );
      }
      if (!stored.authorize_url && stored.key_secret && SESSION_RE.test(session_id)) {
        return html(keyPage(session_id, { connected: false, hasKey: stored.has_key }));
      }
      if (stored.code && stored.key_secret && SESSION_RE.test(session_id)) {
        // Back on the page after logging in (a reload): carry on with the key.
        return html(keyPage(session_id, { connected: true, hasKey: stored.has_key }));
      }
      return Response.redirect(stored.authorize_url, 302);
    }

    return new Response('Not Found', { status: 404 });
  },
};
