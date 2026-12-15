/* 接口解密 / 加密 */
(function () {
  var mode = 'decrypt';        // decrypt | encrypt
  var encType = 'text';        // text | image
  var lastJson = null;
  var lastUrl = '';
  var lastEnc = null;          // { text, image }
  var coverData = '';          // 上传的伪装图片 dataURL
  var busy = false;

  var $ = function (id) { return document.getElementById(id); };
  var urlInput = $('urlInput');
  var contentInput = $('contentInput');
  var loading = $('loading');
  var editBtn = $('editBtn');
  var errBox = $('errBox');
  var codeWrap = $('codeWrap');
  var codeOut = $('codeOut');
  var metaLine = $('metaLine');
  var imgWrap = $('imgWrap');
  var imgPreview = $('imgPreview');
  var copyBtn = $('copyBtn'), jarBtn = $('jarBtn'), pkgBtn = $('pkgBtn');
  var copyEncBtn = $('copyEncBtn'), dlEncBtn = $('dlEncBtn');
  var parseBtns = Array.prototype.slice.call(document.querySelectorAll('[data-parse]'));

  /* ---------------- JSON 高亮 ---------------- */
  function esc(s) {
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function highlight(json) {
    var out = '', i = 0, n = json.length;
    while (i < n) {
      var c = json[i];
      if (c === '"') {
        var j = i + 1, buf = '"';
        while (j < n) {
          if (json[j] === '\\') { buf += json[j] + (json[j + 1] || ''); j += 2; continue; }
          buf += json[j];
          if (json[j] === '"') { j++; break; }
          j++;
        }
        var k = j;
        while (k < n && /\s/.test(json[k])) k++;
        out += '<span class="' + (json[k] === ':' ? 'j-key' : 'j-str') + '">' + esc(buf) + '</span>';
        i = j;
      } else if (c === '-' || (c >= '0' && c <= '9')) {
        var m = json.slice(i).match(/^-?\d+(\.\d+)?([eE][+-]?\d+)?/);
        if (m) { out += '<span class="j-num">' + m[0] + '</span>'; i += m[0].length; }
        else { out += esc(c); i++; }
      } else if (json.startsWith('true', i) || json.startsWith('false', i)) {
        var w = json.startsWith('true', i) ? 'true' : 'false';
        out += '<span class="j-bool">' + w + '</span>'; i += w.length;
      } else if (json.startsWith('null', i)) {
        out += '<span class="j-null">null</span>'; i += 4;
      } else if ('{}[],:'.indexOf(c) !== -1) {
        out += '<span class="j-punc">' + esc(c) + '</span>'; i++;
      } else { out += esc(c); i++; }
    }
    return out;
  }

  /* ---------------- 状态 ---------------- */
  function setBusy(v) {
    busy = v;
    loading.hidden = !v;
    loading.lastElementChild.textContent = mode === 'encrypt' ? '加密中…' : '解密中…';
    parseBtns.forEach(function (b) {
      b.disabled = v;
      b.textContent = v ? b.dataset.label.replace('一键', '') + '中…' : b.dataset.label;
    });
  }

  function resetResult() {
    errBox.hidden = true;
    codeWrap.hidden = true;
    imgWrap.hidden = true;
    contentInput.hidden = false;
    editBtn.hidden = true;
    lastJson = null;
    lastEnc = null;
    [copyBtn, jarBtn, pkgBtn, copyEncBtn, dlEncBtn].forEach(function (b) { if (b) b.disabled = true; });
  }

  function showError(msg) {
    resetResult();
    errBox.hidden = false;
    $('errTitle').textContent = mode === 'encrypt' ? '加密失败' : '解密失败';
    $('errMsg').textContent = msg;
  }

  function showDecrypt(data) {
    lastJson = data.json;
    errBox.hidden = true;
    contentInput.hidden = true;
    codeWrap.hidden = false;
    imgWrap.hidden = true;
    editBtn.hidden = false;
    codeOut.classList.remove('wrap-text');
    codeOut.innerHTML = highlight(data.json);
    var bits = ['<b>' + data.meta.sites + '</b> 个站点', '<b>' + data.meta.lives + '</b> 个直播源'];
    if (data.meta.parses) bits.push('<b>' + data.meta.parses + '</b> 个解析');
    bits.push('<b>' + data.meta.ms + '</b> ms');
    bits.push('<b>' + (data.json.length / 1024).toFixed(1) + '</b> KB');
    bits.push(data.strategy);
    bits.push(data.source && data.source.type === 'url' ? '来自接口' : '来自粘贴内容');
    metaLine.innerHTML = bits.join(' · ');
    copyBtn.disabled = false;
    if (jarBtn) jarBtn.disabled = !String(data.meta.spider || '').toLowerCase().startsWith('http');
    if (pkgBtn) pkgBtn.disabled = !lastUrl;
  }

  function showEncrypt(data) {
    lastEnc = { text: data.text, image: data.image || '' };
    errBox.hidden = true;
    contentInput.hidden = true;
    editBtn.hidden = false;
    imgWrap.hidden = true;
    codeWrap.hidden = true;

    if (data.image) {
      imgWrap.hidden = false;
      imgPreview.src = data.image;
      metaLine.innerHTML = '<b>' + data.plain_bytes + '</b> B 压缩后 · <b>' +
        (data.cipher_bytes / 1024).toFixed(1) + '</b> KB 密文 · 图片 ' +
        (data.image_bytes / 1024).toFixed(1) + ' KB';
      codeWrap.hidden = false;
      codeOut.textContent = data.text;
    } else {
      codeWrap.hidden = false;
      codeOut.classList.add('wrap-text');
      codeOut.textContent = data.text;
      metaLine.innerHTML = '<b>' + data.plain_bytes + '</b> B 压缩后 · <b>' +
        (data.cipher_bytes / 1024).toFixed(1) + '</b> KB 密文 · ' + data.text.length + ' 字符';
    }
    copyEncBtn.disabled = false;
    dlEncBtn.disabled = false;
  }

  /* ---------------- 执行 ---------------- */
  function runDecrypt() {
    var url = (urlInput.value || '').trim();
    var content = (contentInput.value || '').trim();
    if (!url && !content) {
      FG.toast('请填写接口地址，或在内容区粘贴密文', true);
      urlInput.focus();
      return;
    }
    lastUrl = url;
    var sug = $('suggest');
    if (sug) sug.hidden = true;
    return FG.api('/api/parse', { method: 'POST', body: { url: url, content: content } })
      .then(showDecrypt)
      .catch(function (e) { showError(e.message); });
  }

  function runEncrypt() {
    var content = (contentInput.value || '').trim();
    if (!content) { FG.toast('先把配置 JSON 贴到下面', true); contentInput.focus(); return; }
    if (encType === 'image' && !coverData) { FG.toast('先选一张伪装图片', true); return; }
    return FG.api('/api/encrypt', {
      method: 'POST',
      body: { content: content, mode: encType, image: coverData }
    }).then(showEncrypt).catch(function (e) { showError(e.message); });
  }

  function run() {
    if (busy) return;
    setBusy(true);
    Promise.resolve(mode === 'encrypt' ? runEncrypt() : runDecrypt())
      .finally(function () { setBusy(false); });
  }

  parseBtns.forEach(function (b) { b.addEventListener('click', run); });

  document.addEventListener('keydown', function (e) {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); run(); }
  });

  /* ---------------- 模式切换 ---------------- */
  document.querySelectorAll('.mode-btn').forEach(function (b) {
    b.addEventListener('click', function () {
      document.querySelectorAll('.mode-btn').forEach(function (x) { x.classList.remove('on'); });
      b.classList.add('on');
      var carryJson = lastJson, carryEnc = lastEnc;
      mode = b.dataset.mode;
      $('decryptPane').hidden = mode !== 'decrypt';
      $('encryptPane').hidden = mode !== 'encrypt';
      $('decActions').hidden = mode !== 'decrypt';
      $('encActions').hidden = mode !== 'encrypt';
      var dh = $('decHint'), eh = $('encHint');
      if (dh) dh.hidden = mode !== 'decrypt';
      if (eh) eh.hidden = mode !== 'encrypt';
      resetResult();
      contentInput.value = '';
      if (mode === 'encrypt' && carryJson) contentInput.value = carryJson;
      if (mode === 'decrypt' && carryEnc) contentInput.value = carryEnc.text;
      contentInput.placeholder = mode === 'encrypt'
        ? '把配置 JSON 贴到这里，点「一键加密」。'
        : '解密后的配置会显示在这里。\n\n也可以直接粘贴密文，再点「一键解密」。';
      (mode === 'encrypt' ? contentInput : urlInput).focus();
    });
  });

  /* ---------------- 加密方式 ---------------- */
  if ($('encSeg')) {
    document.querySelectorAll('#encSeg .seg-btn').forEach(function (b) {
      b.addEventListener('click', function () {
        document.querySelectorAll('#encSeg .seg-btn').forEach(function (x) { x.classList.remove('on'); });
        b.classList.add('on');
        encType = b.dataset.enctype;
        $('pickImg').hidden = encType !== 'image';
      });
    });
    $('pickImg').addEventListener('click', function () { $('imgInput').click(); });
    $('imgInput').addEventListener('change', function () {
      var f = this.files && this.files[0];
      if (!f) return;
      var fr = new FileReader();
      fr.onload = function () {
        coverData = fr.result;
        $('pickImg').textContent = '已选择：' + f.name;
        FG.toast('图片已选择');
      };
      fr.readAsDataURL(f);
    });
  }

  /* ---------------- 常用线路下拉 ---------------- */
  var suggest = $('suggest');
  var items = suggest ? Array.prototype.slice.call(suggest.querySelectorAll('.suggest-item')) : [];
  function filterSuggest() {
    if (!suggest) return;
    var q = (urlInput.value || '').trim().toLowerCase();
    var shown = 0;
    items.forEach(function (it) {
      var hit = !q || it.dataset.url.toLowerCase().indexOf(q) >= 0 ||
        it.querySelector('.s-name').textContent.toLowerCase().indexOf(q) >= 0;
      it.hidden = !hit;
      if (hit) shown++;
    });
    suggest.hidden = shown === 0 || busy;
  }
  if (suggest) {
    urlInput.addEventListener('focus', filterSuggest);
    urlInput.addEventListener('input', filterSuggest);
    urlInput.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') suggest.hidden = true;
    });
    items.forEach(function (it) {
      it.addEventListener('mousedown', function (e) { e.preventDefault(); });
      it.addEventListener('click', function () {
        urlInput.value = it.dataset.url;
        suggest.hidden = true;
        urlInput.focus();
      });
    });
    document.addEventListener('mousedown', function (e) {
      if (!suggest.hidden && !suggest.contains(e.target) && e.target !== urlInput) suggest.hidden = true;
    });
  }

  /* ---------------- 重新编辑 ---------------- */
  editBtn.addEventListener('click', function () {
    errBox.hidden = true;
    codeWrap.hidden = true;
    imgWrap.hidden = true;
    contentInput.hidden = false;
    editBtn.hidden = true;
    contentInput.focus();
  });

  /* ---------------- 结果操作 ---------------- */
  function copyText(t) {
    FG.copy(t).then(function () { FG.toast('已复制'); })
      .catch(function () { FG.toast('复制失败，请手动选择', true); });
  }
  copyBtn.addEventListener('click', function () { if (lastJson) copyText(lastJson); });
  copyEncBtn.addEventListener('click', function () { if (lastEnc) copyText(lastEnc.text); });

  function download(name, href, revoke) {
    var a = document.createElement('a');
    a.href = href; a.download = name; a.click();
    if (revoke) setTimeout(function () { URL.revokeObjectURL(href); }, 6000);
  }

  dlEncBtn.addEventListener('click', function () {
    if (!lastEnc) return;
    if (lastEnc.image) download('config-' + Date.now() + '.png', lastEnc.image);
    else {
      var blob = new Blob([lastEnc.text], { type: 'text/plain;charset=utf-8' });
      download('config-' + Date.now() + '.txt', URL.createObjectURL(blob), true);
    }
  });

  if (jarBtn) {
    jarBtn.addEventListener('click', function () {
      if (!lastJson) { FG.toast('先解密一次', true); return; }
      var old = jarBtn.textContent;
      jarBtn.disabled = true; jarBtn.textContent = '下载中…';
      fetch('/api/jar', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'fetch' },
        body: JSON.stringify({ url: lastUrl, content: lastJson })
      }).then(function (r) {
        var ct = r.headers.get('content-type') || '';
        if (ct.indexOf('application/json') !== -1) {
          return r.json().then(function (d) { throw new Error(d.error || '下载失败'); });
        }
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.blob();
      }).then(function (blob) {
        download('spider-' + Date.now() + '.jar', URL.createObjectURL(blob), true);
        FG.toast('已开始下载');
      }).catch(function (e) { FG.toast(e.message, true); })
        .finally(function () { jarBtn.disabled = false; jarBtn.textContent = old; });
    });
  }

  if (pkgBtn) {
    pkgBtn.addEventListener('click', function () {
      if (!lastUrl) { FG.toast('本地包需要先填写接口地址', true); return; }
      var old = pkgBtn.textContent;
      pkgBtn.disabled = true; pkgBtn.textContent = '打包中…';
      fetch('/api/package', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'fetch' },
        body: JSON.stringify({ url: lastUrl })
      }).then(function (r) {
        var ct = r.headers.get('content-type') || '';
        if (ct.indexOf('application/json') !== -1) {
          return r.json().then(function (d) { throw new Error(d.error || '打包失败'); });
        }
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.blob();
      }).then(function (blob) {
        download('local-package-' + Date.now() + '.zip', URL.createObjectURL(blob), true);
        FG.toast('已开始下载');
      }).catch(function (e) { FG.toast(e.message, true); })
        .finally(function () { pkgBtn.disabled = false; pkgBtn.textContent = old; });
    });
  }
})();
