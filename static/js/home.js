/* 肥猫首页交互 · 冰菓资料室 */
(function () {
  var doc = document.documentElement;
  var hero = document.getElementById('hero');
  var hdr = document.getElementById('hdrHome');
  var video = document.getElementById('heroVideo');
  var bar = document.getElementById('progress');
  var q = document.getElementById('q');
  var tip = document.getElementById('emptyTip');
  var topBtn = document.getElementById('topBtn');
  var catNav = document.getElementById('catNav');
  var cats = [].slice.call(document.querySelectorAll('.cat'));
  var navLinks = [].slice.call(document.querySelectorAll('.nav-link[data-nav]'));
  var pills = catNav ? [].slice.call(catNav.querySelectorAll('.cat-pill[data-target]')) : [];
  var hotSection = document.getElementById('hot');
  var reduceMotion = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);

  /* ============ 滚动进度 / 顶栏 / 当前分区 ============ */
  function setActive(heroOn, hotOn, currentCat) {
    navLinks.forEach(function (a) {
      var k = a.dataset.nav;
      a.classList.toggle('is-active', (k === 'hero' && heroOn) || (k === 'hot' && hotOn) || (k === 'catalog' && !heroOn && !hotOn));
    });
    pills.forEach(function (p) {
      var t = p.dataset.target;
      p.classList.toggle('is-active', (heroOn || !currentCat ? t === 'hot' : t === currentCat));
    });
  }
  function updateActive() {
    var heroH = hero ? hero.offsetHeight : 0;
    var y = window.scrollY;
    var heroOn = y < Math.max(120, heroH - 140);
    var currentCat = '';
    cats.forEach(function (c) {
      if (c.getBoundingClientRect().top <= 170) currentCat = c.id;
    });
    var hotOn = false;
    if (!heroOn && !currentCat && hotSection) {
      hotOn = hotSection.getBoundingClientRect().top <= 210;
    }
    setActive(heroOn, hotOn, currentCat);
  }

  var ticking = false;
  function onScroll() {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(function () {
      ticking = false;
      var h = doc.scrollHeight - window.innerHeight;
      var p = h > 0 ? window.scrollY / h : 0;
      if (bar) bar.style.transform = 'scaleX(' + p.toFixed(4) + ')';
      if (hdr) hdr.classList.toggle('on', window.scrollY > 24);
      if (topBtn) topBtn.classList.toggle('on', window.scrollY > 420);
      updateActive();
    });
  }
  window.addEventListener('scroll', onScroll, { passive: true });
  window.addEventListener('resize', onScroll, { passive: true });

  if (topBtn) {
    topBtn.addEventListener('click', function () {
      window.scrollTo({ top: 0, behavior: reduceMotion ? 'auto' : 'smooth' });
    });
  }

  /* ============ 页内锚点平滑滚动 ============ */
  document.querySelectorAll('.page-home a[href^="#"]').forEach(function (a) {
    a.addEventListener('click', function (e) {
      var id = (a.getAttribute('href') || '').slice(1);
      if (!id) return;
      var el = document.getElementById(id);
      if (!el) return;
      e.preventDefault();
      var isPhone = window.matchMedia && window.matchMedia('(max-width: 760px)').matches;
      var offset = id.indexOf('cat-') === 0 ? 150 : (id === 'hot' ? 140 : (id === 'catalog' ? (isPhone ? 0 : 100) : 0));
      if (id === 'hero') {
        window.scrollTo({ top: 0, behavior: reduceMotion ? 'auto' : 'smooth' });
        return;
      }
      var top = el.getBoundingClientRect().top + window.scrollY - offset;
      window.scrollTo({ top: Math.max(0, top), behavior: reduceMotion ? 'auto' : 'smooth' });
      if (a.classList.contains('cat-pill')) {
        pills.forEach(function (p) { p.classList.toggle('is-active', p === a); });
      }
    });
  });

  /* ============ Hero 视频（冰菓） ============ */
  if (video) {
    var saveData = navigator.connection && navigator.connection.saveData;
    var small = window.matchMedia && window.matchMedia('(max-width: 980px)').matches;
    var allowVideo = !reduceMotion && !saveData && !small;
    if (!allowVideo) {
      video.pause();
      video.querySelectorAll('source').forEach(function (s) { s.removeAttribute('src'); s.remove(); });
      video.style.display = 'none';
    } else {
      var begin = function () {
        video.muted = true;
        var pr = video.play();
        if (pr && pr.catch) pr.catch(function () { /* 保留 poster */ });
      };
      video.addEventListener('playing', function () { video.classList.add('ready'); }, { once: true });
      video.addEventListener('error', function () { video.style.display = 'none'; }, { once: true });
      if (video.readyState >= 2) begin();
      else video.addEventListener('loadedmetadata', begin, { once: true });
    }
  }

  /* ============ 搜索 ============ */
  function filter() {
    var kw = (q.value || '').trim().toLowerCase();
    var shown = 0;
    cats.forEach(function (cat) {
      var inner = [].slice.call(cat.querySelectorAll('.card'));
      var hit = 0;
      inner.forEach(function (card) {
        var ok = !kw || (card.dataset.text || '').toLowerCase().indexOf(kw) !== -1;
        card.classList.toggle('hide', !ok);
        if (ok) hit++;
      });
      cat.classList.toggle('hide', hit === 0);
      shown += hit;
    });
    if (tip) tip.hidden = !(kw && shown === 0);
  }
  if (q) {
    q.addEventListener('input', filter);
    document.addEventListener('keydown', function (e) {
      var t = e.target;
      var typing = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
      if (e.key === '/' && !typing) {
        e.preventDefault();
        q.focus();
        q.select();
      } else if (e.key === 'Escape' && document.activeElement === q) {
        q.value = '';
        filter();
        q.blur();
      }
    });
  }

  /* ============ 复制与计数 ============ */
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

  document.addEventListener('click', function (e) {
    var card = e.target.closest('.card-copy');
    if (!card) return;
    e.preventDefault();
    var url = card.dataset.copy || '';
    copyText(url, function () {
      bumpHit(card.dataset.id);
      card.classList.add('ok');
      clearTimeout(card._okTimer);
      card._okTimer = setTimeout(function () { card.classList.remove('ok'); }, 1500);
      if (window.FG && window.FG.toast) window.FG.toast('已复制');
    });
  });

  document.querySelectorAll('a.card[data-id]').forEach(function (a) {
    a.addEventListener('click', function () { bumpHit(a.dataset.id); });
  });

  /* ============ 今日热门 ============ */
  document.querySelectorAll('.hot-card').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var url = btn.dataset.url || '';
      var mode = btn.dataset.mode;
      var id = btn.dataset.id;
      var bump = function () {
        bumpHit(id, function (hits) {
          var meta = btn.querySelector('.hot-meta');
          if (meta) meta.textContent = (hits || 0) + ' 次';
        });
      };
      if (mode === 'copy') {
        copyText(url, function () {
          bump();
          btn.classList.add('ok');
          clearTimeout(btn._okTimer);
          btn._okTimer = setTimeout(function () { btn.classList.remove('ok'); }, 1500);
          if (window.FG && window.FG.toast) window.FG.toast('已复制');
        });
      } else {
        bump();
        window.open(url, '_blank', 'noopener');
      }
    });
  });

  /* ============ 背景音乐 ============ */
  var bgmBtn = document.getElementById('bgmBtn');
  if (bgmBtn) {
    var bgmUrl = bgmBtn.getAttribute('data-bgm-src') || '/bgm';
    var audio = new Audio(bgmUrl);
    audio.loop = true;
    audio.volume = 0.3;
    audio.preload = 'auto';
    audio.setAttribute('playsinline', '');
    audio.style.display = 'none';
    document.body.appendChild(audio);
    var PREF_KEY = 'fg-bgm';
    function paint(on) {
      bgmBtn.classList.toggle('on', on);
      bgmBtn.classList.toggle('muted', !on);
    }
    audio.addEventListener('play', function () { paint(true); localStorage.setItem(PREF_KEY, '1'); });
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
      function onEvt(e) {
        if (e && e.target && e.target.closest && e.target.closest('#bgmBtn')) return;
        if (localStorage.getItem(PREF_KEY) === '0') { cleanup(); return; }
        if (!audio.paused) { cleanup(); return; }
        start().then(function (ok) { if (ok) cleanup(); });
      }
      events.forEach(function (ev) { document.addEventListener(ev, onEvt, { passive: true }); });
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
      start().then(function (ok) { if (!ok) armAutoStart(); });
    }
  }

  /* ============ 每日一句轮播 ============ */
  var rotBox = document.getElementById('heroRot');
  if (rotBox) {
    var rotLines = [].slice.call(rotBox.querySelectorAll('.rot-line'));
    if (rotLines.length > 1) {
      var ri = 0;
      setInterval(function () {
        if (document.hidden) return;
        rotLines[ri].classList.remove('on');
        ri = (ri + 1) % rotLines.length;
        rotLines[ri].classList.add('on');
      }, 6500);
    }
  }

  /* ============ 属性条点按/键盘显示档位 ============ */
  document.querySelectorAll('.attr').forEach(function (attr) {
    function flash() {
      attr.classList.add('on');
      clearTimeout(attr._t);
      attr._t = setTimeout(function () { attr.classList.remove('on'); }, 2600);
    }
    attr.addEventListener('click', flash);
    attr.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); flash(); }
    });
  });

  onScroll();
})();
