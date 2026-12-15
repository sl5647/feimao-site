/* 首页交互：进度条、左侧导航、3D 倾斜、滚动进场、搜索、复制 */
(function () {
  var doc = document.documentElement;
  var hdr = document.getElementById('hdrHome');
  var hero = document.getElementById('hero');
  var glow = document.getElementById('heroGlow');
  var bar = document.getElementById('progress');
  var q = document.getElementById('q');
  var tip = document.getElementById('emptyTip');
  var rail = document.getElementById('rail');
  var topBtn = document.getElementById('topBtn');
  var cats = [].slice.call(document.querySelectorAll('.cat'));
  var cards = [].slice.call(document.querySelectorAll('.card'));

  function onScroll() {
    var h = doc.scrollHeight - window.innerHeight;
    var p = h > 0 ? window.scrollY / h : 0;
    if (bar) bar.style.transform = 'scaleX(' + p.toFixed(4) + ')';
    if (hdr) hdr.classList.toggle('on', window.scrollY > 24);
    if (topBtn) topBtn.classList.toggle('on', window.scrollY > 420);
    updateRail();
  }
  window.addEventListener('scroll', onScroll, { passive: true });

  if (topBtn) topBtn.addEventListener('click', function () {
    window.scrollTo({ top: 0, behavior: 'smooth' });
  });

  if (hero && glow) {
    hero.addEventListener('mousemove', function (e) {
      var r = hero.getBoundingClientRect();
      glow.style.setProperty('--mx', (e.clientX - r.left) + 'px');
      glow.style.setProperty('--my', (e.clientY - r.top) + 'px');
    });
  }

  /* ---------- 滚动进场 ---------- */
  if ('IntersectionObserver' in window) {
    cards.forEach(function (c) { c.classList.add('reveal'); });
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (!en.isIntersecting) return;
        en.target.classList.add('in');
        io.unobserve(en.target);
      });
    }, { rootMargin: '0px 0px -40px 0px', threshold: 0.08 });
    cards.forEach(function (c) { io.observe(c); });
  }

  /* ---------- 数字滚动 ---------- */
  document.querySelectorAll('[data-count]').forEach(function (el) {
    var target = parseInt(el.dataset.count, 10) || 0;
    var start = performance.now(), dur = 900;
    function step(now) {
      var p = Math.min(1, (now - start) / dur);
      el.textContent = Math.round(target * (1 - Math.pow(1 - p, 3)));
      if (p < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  });

  /* ---------- 左侧导航 ---------- */
  var railItems = rail ? [].slice.call(rail.querySelectorAll('.rail-item[data-target]')) : [];
  function updateRail() {
    if (!railItems.length) return;
    var pos = window.scrollY + window.innerHeight * 0.32;
    var current = cats.length ? cats[0].id : '';
    cats.forEach(function (cat) { if (cat.offsetTop <= pos) current = cat.id; });
    if (window.scrollY < 200) current = cats.length ? cats[0].id : '';
    railItems.forEach(function (it) { it.classList.toggle('on', it.dataset.target === current); });
  }
  railItems.forEach(function (it) {
    it.addEventListener('click', function (e) {
      var el = document.getElementById(it.dataset.target);
      if (!el) return;
      e.preventDefault();
      railItems.forEach(function (x) { x.classList.toggle('on', x === it); });
      window.scrollTo({ top: el.offsetTop - 84, behavior: 'smooth' });
    });
  });

  /* ---------- 搜索 ---------- */
  function filter() {
    var kw = (q.value || '').trim().toLowerCase();
    var shown = 0;
    cats.forEach(function (cat) {
      var inner = [].slice.call(cat.querySelectorAll('.card'));
      var hit = 0;
      inner.forEach(function (card) {
        var ok = !kw || (card.dataset.text || '').toLowerCase().indexOf(kw) !== -1;
        card.classList.toggle('hide', !ok);
        if (ok) { hit++; card.classList.add('in'); }
      });
      cat.classList.toggle('hide', hit === 0);
      shown += hit;
    });
    if (tip) tip.hidden = !(kw && shown === 0);
  }
  if (q) {
    q.addEventListener('input', filter);
    document.addEventListener('keydown', function (e) {
      if (e.key === '/' && document.activeElement !== q) {
        e.preventDefault();
        q.focus();
      }
    });
  }

  /* ---------- 点击复制（只对 copy 模式的卡片生效） ---------- */
  function copyText(text, cb) {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(cb, function () { legacy(text, cb); });
    } else {
      legacy(text, cb);
    }
  }
  function legacy(text, cb) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); cb(); } catch (err) { /* ignore */ }
    ta.remove();
  }

  document.addEventListener('click', function (e) {
    var card = e.target.closest('.card-copy');
    if (card) {
      e.preventDefault();
      var url = card.dataset.copy || '';
      copyText(url, function () {
        bumpHit(card.dataset.id);
        card.classList.add('ok');
        setTimeout(function () { card.classList.remove('ok'); }, 1400);
        if (window.FG && window.FG.toast) window.FG.toast('已复制');
      });
    }
  });



  function bumpHit(id, cb) {
    if (!id) return;
    fetch('/api/hit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'fetch' },
      body: JSON.stringify({ id: id })
    }).then(function (r) { return r.json(); }).then(function (d) {
      if (d && d.ok && cb) cb(d.hits);
    }).catch(function () {});
  }

  /* ---------- 背景音乐：进页面自动尝试，被拦截则等首次交互 ---------- */
  var bgmBtn = document.getElementById('bgmBtn');
  if (bgmBtn) {
    var audio = new Audio('/bgm');
    audio.loop = true;
    audio.volume = 0.35;
    audio.preload = 'auto';
    audio.setAttribute('playsinline', '');
    audio.style.display = 'none';
    document.body.appendChild(audio);

    var PREF_KEY = 'fg-bgm';
    var hinted = false;

    function paint(on) {
      bgmBtn.classList.toggle('on', on);
      bgmBtn.classList.toggle('muted', !on);
    }

    function hint() {
      if (hinted) return;
      hinted = true;
      if (window.FG && window.FG.toast) window.FG.toast('点任意位置开启背景音乐');
    }

    audio.addEventListener('play', function () {
      paint(true);
      localStorage.setItem(PREF_KEY, '1');
    });
    audio.addEventListener('playing', function () { paint(true); });
    audio.addEventListener('pause', function () { paint(false); });

    function start() {
      return audio.play().then(function () { return true; }).catch(function () { return false; });
    }

    function stop() {
      audio.pause();
      paint(false);
      localStorage.setItem(PREF_KEY, '0');
    }

    function armAutoStart() {
      var events = ['pointerdown', 'keydown', 'touchstart', 'scroll', 'wheel'];
      function cleanup() {
        events.forEach(function (ev) { document.removeEventListener(ev, onEvt); });
      }
      function onEvt() {
        if (!audio.paused) { cleanup(); return; }
        if (localStorage.getItem(PREF_KEY) === '0') { cleanup(); return; }
        start().then(function (ok) { if (ok) cleanup(); });
      }
      events.forEach(function (ev) {
        document.addEventListener(ev, onEvt, { passive: true });
      });
      hint();
    }

    bgmBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      if (audio.paused) {
        start().then(function (ok) {
          if (!ok && window.FG && window.FG.toast) window.FG.toast('浏览器阻止了播放，再点一次');
        });
      } else {
        stop();
      }
    });

    paint(false);
    if (localStorage.getItem(PREF_KEY) !== '0') {
      var kicked = start();
      if (kicked && kicked.then) {
        kicked.then(function (ok) {
          if (!ok) armAutoStart();
        });
      } else {
        armAutoStart();
      }
    }
  }

  onScroll();


  /* ---------- 热门推荐：点击 + 计数 ---------- */
  document.querySelectorAll('.hot-card').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var url = btn.dataset.url || '';
      var mode = btn.dataset.mode;
      var id = btn.dataset.id;
      var bump = function () {
        bumpHit(id, function (hits) {
          var meta = btn.querySelector('.hot-meta');
          if (meta) meta.textContent = hits + ' 次';
        });
      };
      if (mode === 'copy') {
        copyText(url, function () {
          bump();
          if (window.FG && window.FG.toast) window.FG.toast('已复制');
        });
      } else {
        bump();
        window.open(url, '_blank', 'noopener');
      }
    });
  });

  /* ---------- 首页文案轮播 ---------- */
  var rotBox = document.getElementById('heroRot');
  if (rotBox) {
    var rotLines = [].slice.call(rotBox.querySelectorAll('.rot-line'));
    if (rotLines.length > 1) {
      var ri = 0;
      setInterval(function () {
        rotLines[ri].classList.remove('on');
        ri = (ri + 1) % rotLines.length;
        rotLines[ri].classList.add('on');
      }, 6500);
    }
  }


  /* ---------- 手机端：点按属性行显示档位 ---------- */
  document.querySelectorAll('.attr').forEach(function (attr) {
    attr.addEventListener('click', function () {
      attr.classList.add('on');
      clearTimeout(attr._t);
      attr._t = setTimeout(function () { attr.classList.remove('on'); }, 2600);
    });
  });


  /* 跳转卡片点击计数 */
  document.querySelectorAll('a.card[data-id]').forEach(function (a) {
    a.addEventListener('click', function () { bumpHit(a.dataset.id); });
  });

})();
