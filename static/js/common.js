/* shared: theme, toast, fetch helper */
(function () {
  var root = document.documentElement;

  window.FG = {
    theme: function (t) {
      root.setAttribute('data-theme', t);
      localStorage.setItem('fg-theme', t);
    },
    toast: function (msg, isErr) {
      var wrap = document.getElementById('toastWrap');
      if (!wrap) return;
      var el = document.createElement('div');
      el.className = 'toast' + (isErr ? ' err' : '');
      el.textContent = msg;
      wrap.appendChild(el);
      setTimeout(function () {
        el.style.transition = 'opacity .2s';
        el.style.opacity = '0';
        setTimeout(function () { el.remove(); }, 220);
      }, 2200);
    },
    api: function (url, opts) {
      opts = opts || {};
      opts.headers = Object.assign({ 'X-Requested-With': 'fetch' }, opts.headers || {});
      if (opts.body && typeof opts.body !== 'string' && !(opts.body instanceof FormData)) {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = JSON.stringify(opts.body);
      }
      return fetch(url, opts).then(function (r) {
        var ct = r.headers.get('content-type') || '';
        if (ct.indexOf('application/json') === -1) {
          if (!r.ok) throw new Error('HTTP ' + r.status);
          return r;
        }
        return r.json().then(function (data) {
          if (!r.ok || data.ok === false) throw new Error(data.error || ('HTTP ' + r.status));
          return data;
        });
      });
    },
    copy: function (text) {
      if (navigator.clipboard && window.isSecureContext) {
        return navigator.clipboard.writeText(text);
      }
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand('copy'); } catch (e) {}
      ta.remove();
      return Promise.resolve();
    }
  };

  document.addEventListener('DOMContentLoaded', function () {
    var btn = document.getElementById('themeBtn');
    if (btn) {
      btn.addEventListener('click', function () {
        FG.theme(root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark');
      });
    }
  });
})();
