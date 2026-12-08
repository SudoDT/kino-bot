/* KinoBot frontend — Telegram WebApp bootstrap, session, favourites, 2FA.
   Plain ES2017, no build step (shared hosting friendly). */
(function () {
  'use strict';

  var tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  var state = { user: null, role: 'guest', stepUp: 0, capabilities: {} };

  // ---------- Telegram bootstrap -------------------------------------------
  if (tg) {
    try {
      tg.ready();
      tg.expand();
      if (tg.setHeaderColor) { tg.setHeaderColor('#07070a'); }
      if (tg.setBackgroundColor) { tg.setBackgroundColor('#07070a'); }
    } catch (e) { /* older clients */ }
  }

  function metaValue(name) {
    var meta = document.querySelector('meta[name="' + name + '"]');
    return meta ? meta.getAttribute('content') : '';
  }

  function setMeta(name, value) {
    if (value === null || value === undefined) { return; }
    var meta = document.querySelector('meta[name="' + name + '"]');
    if (!meta) {
      meta = document.createElement('meta');
      meta.setAttribute('name', name);
      document.head.appendChild(meta);
    }
    meta.setAttribute('content', String(value));
  }

  function token(scope) {
    if (scope === 'admin') { return metaValue('csrf-admin'); }
    if (scope === 'stepup') { return metaValue('csrf-stepup'); }
    return metaValue('csrf');
  }

  function post(url, body) {
    return fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {})
    });
  }

  function applySession(data) {
    if (!data) { return null; }
    if (data.csrf) { setMeta('csrf', data.csrf); }
    if (data.csrf_admin) { setMeta('csrf-admin', data.csrf_admin); }
    if (typeof data.step_up === 'number') {
      setMeta('step-up', data.step_up);
      state.stepUp = data.step_up;
    }
    if (data.user) { state.user = data.user; }
    if (data.role) {
      state.role = data.role;
      document.body.setAttribute('data-role', data.role);
    }
    if (data.capabilities) { state.capabilities = data.capabilities; }
    document.dispatchEvent(new CustomEvent('kinobot:session', { detail: state }));
    return data;
  }

  // ---------- login with initData (the ONLY identity source) ---------------
  function authenticate() {
    if (!tg || !tg.initData) { return Promise.resolve(null); }
    return post('/auth/telegram', { initData: tg.initData })
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(applySession)
      .catch(function () { return null; });
  }

  /** Ask for a fresh initData payload (reopening the Mini App rotates it). */
  function refresh() {
    if (!tg || !tg.initData) { return Promise.resolve(null); }
    return post('/auth/refresh', { initData: tg.initData })
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(applySession)
      .catch(function () { return null; });
  }

  function logout() {
    return post('/auth/logout', { csrf: token('default') })
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (data) {
        state = { user: null, role: 'guest', stepUp: 0, capabilities: {} };
        document.body.setAttribute('data-role', 'guest');
        document.dispatchEvent(new CustomEvent('kinobot:session', { detail: state }));
        return data;
      })
      .catch(function () { return null; });
  }

  // ---------- step-up (password + TOTP) ------------------------------------
  function elevate(password, code) {
    return post('/security/step-up', {
      password: password,
      code: code || '',
      csrf: token('stepup')
    })
      .then(function (res) {
        return res.json().then(function (body) {
          return { ok: res.ok, status: res.status, data: body };
        });
      })
      .then(function (result) {
        if (result.ok && result.data && result.data.ok) {
          applySession(result.data);
          if (tg && tg.HapticFeedback) { tg.HapticFeedback.notificationOccurred('success'); }
        }
        return result;
      })
      .catch(function () { return { ok: false, data: { error: 'network' } }; });
  }

  function stepUpRemaining() { return state.stepUp || 0; }

  function requireStepUp() {
    if (stepUpRemaining() > 0) { return true; }
    if (tg && tg.showAlert) {
      tg.showAlert('Bu amal uchun qayta tasdiqlash kerak (parol + 2FA).');
    }
    return false;
  }

  window.KinoBot = {
    csrf: token,
    auth: authenticate,
    refresh: refresh,
    logout: logout,
    elevate: elevate,
    stepUp: stepUpRemaining,
    requireStepUp: requireStepUp,
    state: function () { return state; },
    can: function (capability) { return !!state.capabilities[capability]; }
  };

  // ---------- favourite toggle (session + CSRF scoped to "default") -------
  document.addEventListener('click', function (event) {
    var button = event.target.closest('[data-favorite]');
    if (!button) { return; }
    event.preventDefault();

    var movieId = button.getAttribute('data-favorite');
    button.disabled = true;

    authenticate()
      .then(function () {
        return post('/api/favorites/toggle', {
          movie_id: Number(movieId),
          csrf: token('default')
        });
      })
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (data) {
        if (!data || !data.ok) {
          if (tg && tg.showAlert) { tg.showAlert('Avval Telegram orqali kiring.'); }
          return;
        }
        var active = !!data.favorite;
        button.setAttribute('aria-pressed', active ? 'true' : 'false');
        var label = button.querySelector('[data-favorite-label]') || button;
        label.textContent = active ? 'Sevimlilarda' : 'Sevimlilarga';
        var svg = button.querySelector('svg');
        if (svg) { svg.setAttribute('fill', active ? 'currentColor' : 'none'); }
        if (tg && tg.HapticFeedback) { tg.HapticFeedback.notificationOccurred('success'); }
      })
      .catch(function () { /* silent: UX only */ })
      .finally(function () { button.disabled = false; });
  });

  // ---------- step-up form (admin panel) ----------------------------------
  document.addEventListener('submit', function (event) {
    var form = event.target.closest('form[data-stepup]');
    if (!form) { return; }
    event.preventDefault();

    var password = form.querySelector('[name="password"]');
    var code = form.querySelector('[name="code"]');
    var status = form.querySelector('[data-stepup-status]');

    elevate(password ? password.value : '', code ? code.value : '').then(function (result) {
      if (result.ok && result.data && result.data.ok) {
        if (status) { status.textContent = 'Tasdiqlandi ✔'; }
        window.location.reload();
        return;
      }
      var needsTotp = result.data && result.data.needs_totp;
      if (status) {
        status.textContent = needsTotp
          ? 'TOTP kodini kiriting'
          : 'Tasdiqlanmadi — qayta urinib ko\'ring';
      }
      if (password) { password.value = ''; }
      if (code) { code.value = ''; }
    });
  });

  // ---------- auto-login when opened inside Telegram -----------------------
  if (tg && tg.initData) {
    authenticate();
  } else {
    // Outside Telegram: prove whether an existing session is still alive.
    fetch('/auth/session', { credentials: 'same-origin' })
      .then(function (res) { return res.ok ? res.json() : null; })
      .then(function (data) {
        if (data && data.authenticated) {
          state.role = data.role || 'guest';
          state.stepUp = data.step_up || 0;
          document.body.setAttribute('data-role', state.role);
          document.dispatchEvent(new CustomEvent('kinobot:session', { detail: state }));
        }
      })
      .catch(function () { /* anonymous browsing is fine */ });
  }
})();
