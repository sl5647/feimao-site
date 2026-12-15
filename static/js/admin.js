/* admin console behaviour */
(function () {
  var titles = { overview: '概览', site: '站点外观', nav: '导航管理', presets: '预置线路', logs: '解析日志', security: '账号安全', users: '用户', invites: '邀请码' };

  var SUBTITLES = {
    overview: '站点运行概况与线路使用情况',
    site: '站点文案、显示项与对外地址',
    nav: '首页分区与入口链接，支持排序',
    presets: '解析用的预置线路与兜底接口',
    logs: '最近的解析记录与错误信息',
    users: '注册用户的登录情况与禁用管理',
    invites: '一码一号，生成后发给对方注册',
    security: '管理员账号与密码'
  };

  document.querySelectorAll('.nav-item').forEach(function (btn) {
    btn.addEventListener('click', function () {
      document.querySelectorAll('.nav-item').forEach(function (b) { b.classList.remove('on'); });
      document.querySelectorAll('.tab-panel').forEach(function (p) { p.classList.remove('on'); });
      btn.classList.add('on');
      document.getElementById('tab-' + btn.dataset.tab).classList.add('on');
      document.getElementById('pageTitle').textContent = titles[btn.dataset.tab] || '';
      var sub = document.getElementById('pageSub');
      if (sub) sub.textContent = SUBTITLES[btn.dataset.tab] || '';
      if (btn.dataset.tab === 'overview') loadOverview();
      if (btn.dataset.tab === 'logs') loadLogs();
      if (btn.dataset.tab === 'users') loadUsers();
      if (btn.dataset.tab === 'invites') loadInvites();
    });
  });


  /* ---------- overview shortcuts ---------- */
  document.addEventListener('click', function (e) {
    var jump = e.target.closest('[data-jump]');
    if (jump) {
      var btn = document.querySelector('.nav-item[data-tab="' + jump.dataset.jump + '"]');
      if (btn) btn.click();
      return;
    }
    if (e.target.closest('#qaRefresh')) loadOverview();
  });

  /* ---------- overview ---------- */
  function loadOverview() {
    FG.api('/admin/api/overview').then(function (d) {
      document.getElementById('ovPresets').textContent = d.stats.presets;
      document.getElementById('ovParses').textContent = d.stats.parses;
      document.getElementById('ovOk').textContent = d.stats.ok;
      document.getElementById('ovPackages').textContent = d.stats.packages;
      var ovc = document.getElementById('ovClicks');
      if (ovc) ovc.textContent = d.stats.clicks;
      var tb = document.querySelector('#topTable tbody');
      tb.innerHTML = d.top.map(function (p) {
        return '<tr><td>' + esc(p.name) + '</td><td class="mono dim ellip">' + esc(p.url) +
          '</td><td class="num mono">' + p.hits + '</td></tr>';
      }).join('') || '<tr><td colspan="3" class="dim">还没有数据</td></tr>';
    }).catch(function (e) { FG.toast(e.message, true); });
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  /* ---------- site settings ---------- */
  var siteForm = document.getElementById('siteForm');
  siteForm.addEventListener('submit', function (e) {
    e.preventDefault();
    var fd = new FormData(siteForm);
    var payload = {};
    fd.forEach(function (v, k) { payload[k] = v; });
    payload.allow_package = siteForm.querySelector('[name=allow_package]').checked ? '1' : '0';
    payload.notice_enabled = siteForm.querySelector('[name=notice_enabled]').checked ? '1' : '0';
    payload.show_footer = siteForm.querySelector('[name=show_footer]').checked ? '1' : '0';
    payload.ua_split = siteForm.querySelector('[name=ua_split]').checked ? '1' : '0';
    FG.api('/admin/api/settings', { method: 'POST', body: payload }).then(function () {
      FG.toast('设置已保存');
      document.getElementById('siteSaved').textContent = '已保存 ' + new Date().toLocaleTimeString();
    }).catch(function (err) { FG.toast(err.message, true); });
  });

  /* ---------- uploads ---------- */
  document.querySelectorAll('[data-upload]').forEach(function (btn) {
    var kind = btn.dataset.upload;
    var input = document.getElementById(kind + 'File');
    btn.addEventListener('click', function () { input.click(); });
    input.addEventListener('change', function () {
      if (!input.files.length) return;
      var fd = new FormData();
      fd.append('file', input.files[0]);
      fetch('/admin/api/upload?kind=' + kind, {
        method: 'POST',
        headers: { 'X-Requested-With': 'fetch' },
        body: fd
      }).then(function (r) { return r.json(); }).then(function (d) {
        if (!d.ok) throw new Error(d.error || '上传失败');
        var prev = document.getElementById(kind + 'Preview');
        prev.src = d.path + '?t=' + Date.now();
        prev.hidden = false;
        var empty = document.getElementById(kind + 'Empty');
        if (empty) empty.hidden = true;
        siteForm.querySelector('[name=' + (kind === 'qr' ? 'wechat_qr' : 'logo') + ']').value = d.path;
        FG.toast('图片已更新');
      }).catch(function (e) { FG.toast(e.message, true); });
    });
  });


  /* ---------- 导航管理 ---------- */
  function rowData(tr, fields) {
    var out = {};
    fields.forEach(function (f) {
      var el = tr.querySelector('[data-f="' + f + '"]');
      if (el) out[f] = el.value;
    });
    if (tr.dataset.id) out.id = tr.dataset.id;
    return out;
  }

  var saveCats = document.getElementById('saveCats');
  if (saveCats) saveCats.addEventListener('click', function () {
    var rows = [].slice.call(document.querySelectorAll('#navCatTable tbody tr'));
    var jobs = rows.map(function (tr) {
      var d = rowData(tr, ['name', 'descr', 'color', 'icon', 'mode', 'sort']);
      if (!d.name) return Promise.resolve();
      return FG.api('/admin/api/nav/cat', { method: 'POST', body: d });
    });
    Promise.all(jobs).then(function () {
      FG.toast('分区已保存');
      setTimeout(function () { location.reload(); }, 600);
    }).catch(function (e) { FG.toast(e.message || '保存失败', true); });
  });

  document.addEventListener('click', function (e) {
    var del = e.target.closest('[data-del-cat]');
    if (del) {
      if (!confirm('删除这个分区？分区下的链接也会一起删除。')) return;
      FG.api('/admin/api/nav/cat/delete', { method: 'POST', body: { id: del.dataset.delCat } })
        .then(function () { FG.toast('已删除'); setTimeout(function () { location.reload(); }, 500); });
    }
    var delLink = e.target.closest('[data-del-link]');
    if (delLink) {
      if (!confirm('删除这条链接？')) return;
      FG.api('/admin/api/nav/link/delete', { method: 'POST', body: { id: delLink.dataset.delLink } })
        .then(function () { FG.toast('已删除'); setTimeout(function () { location.reload(); }, 500); });
    }
  });

  var saveLinks = document.getElementById('saveLinks');
  if (saveLinks) saveLinks.addEventListener('click', function () {
    var rows = [].slice.call(document.querySelectorAll('#navLinkTable tbody tr'));
    var jobs = rows.map(function (tr) {
      var d = rowData(tr, ['sort', 'cat_id', 'title', 'descr', 'url', 'tag', 'icon']);
      if (!d.title) return Promise.resolve();
      return FG.api('/admin/api/nav/link', { method: 'POST', body: d });
    });
    Promise.all(jobs).then(function () {
      FG.toast('链接已保存');
      setTimeout(function () { location.reload(); }, 600);
    }).catch(function (e) { FG.toast(e.message || '保存失败', true); });
  });

  var addLink = document.getElementById('addLink');
  if (addLink) addLink.addEventListener('click', function () {
    var tb = document.querySelector('#navLinkTable tbody');
    var first = document.querySelector('#navLinkTable tbody tr');
    var sel = first ? first.querySelector('select').innerHTML : '';
    var tr = document.createElement('tr');
    tr.dataset.id = '';
    tr.innerHTML = '<td><select class="cell-input" data-f="cat_id">' + sel + '</select></td>' +
      '<td class="num"><input class="cell-input tiny" data-f="sort" type="number" placeholder="自动"></td>' +
      '<td><input class="cell-input" data-f="title" placeholder="标题"></td>' +
      '<td><input class="cell-input" data-f="descr" placeholder="描述"></td>' +
      '<td><input class="cell-input mono" data-f="url" placeholder="https://"></td>' +
      '<td><input class="cell-input tiny" data-f="tag" placeholder="标签"></td>' +
      '<td><input class="cell-input tiny" data-f="icon" placeholder="URL 或 emoji"></td><td></td>';
    tb.appendChild(tr);
    tr.querySelector('[data-f=title]').focus();
  });

  /* ---------- presets ---------- */
  document.getElementById('presetForm').addEventListener('submit', function (e) {
    e.preventDefault();
    var fd = new FormData(e.target);
    FG.api('/admin/api/presets', {
      method: 'POST',
      body: { name: fd.get('name'), url: fd.get('url') }
    }).then(function () { location.reload(); })
      .catch(function (err) { FG.toast(err.message, true); });
  });

  document.querySelectorAll('#presetTable tbody tr').forEach(function (tr) {
    var id = tr.dataset.id;
    tr.querySelectorAll('.cell-input').forEach(function (inp) {
      inp.addEventListener('change', function () {
        var payload = {};
        payload[inp.dataset.f] = inp.dataset.f === 'sort' ? parseInt(inp.value || '0', 10) : inp.value;
        FG.api('/admin/api/presets/' + id, { method: 'PUT', body: payload })
          .then(function () { FG.toast('已更新'); })
          .catch(function (e) { FG.toast(e.message, true); });
      });
    });
    var chk = tr.querySelector('input[type=checkbox]');
    chk.addEventListener('change', function () {
      FG.api('/admin/api/presets/' + id, { method: 'PUT', body: { enabled: chk.checked } })
        .catch(function (e) { FG.toast(e.message, true); });
    });
    tr.querySelector('[data-del]').addEventListener('click', function () {
      if (!confirm('删除这条线路？')) return;
      FG.api('/admin/api/presets/' + id, { method: 'DELETE' })
        .then(function () { tr.remove(); FG.toast('已删除'); })
        .catch(function (e) { FG.toast(e.message, true); });
    });
  });


  /* ---------- invites ---------- */
  function loadInvites() {
    FG.api('/admin/api/invites').then(function (d) {
      var tb = document.querySelector('#invTable tbody');
      if (!tb) return;
      document.getElementById('invTotal').textContent = d.stats.total;
      document.getElementById('invUsed').textContent = d.stats.used;
      document.getElementById('invFree').textContent = d.stats.free;
      if (!d.rows.length) {
        tb.innerHTML = '<tr><td colspan="6" class="muted">还没有邀请码，点上面的「生成」</td></tr>';
        return;
      }
      tb.innerHTML = '';
      d.rows.forEach(function (r) {
        var used = !!r.used_by;
        var tr = document.createElement('tr');
        tr.innerHTML =
          '<td><code class="inv-code">' + esc(r.code) + '</code></td>' +
          '<td class="muted">' + esc(r.note || '—') + '</td>' +
          '<td>' + (used ? '<span class="u-off">已使用</span>' : '<span class="u-on">未使用</span>') + '</td>' +
          '<td class="muted">' + (used ? esc(r.used_name || '已删除') : '—') + '</td>' +
          '<td class="muted">' + fmtTs(r.created_at) + '</td>' +
          '<td class="num">' +
            (used ? '' : '<button class="btn btn-sm" data-copy-inv="' + esc(r.code) + '">复制</button> ') +
            '<button class="btn btn-sm danger" data-del-inv="' + esc(r.code) + '">删除</button>' +
          '</td>';
        tb.appendChild(tr);
      });
    });
  }

  function copyPlain(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).then(function () { return true; }).catch(function () { return copyFallback(text); });
    }
    return Promise.resolve(copyFallback(text));
  }

  function copyFallback(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.style.cssText = 'position:fixed;top:-1000px;left:0;opacity:0';
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }

  document.addEventListener('click', function (e) {
    var mk = e.target.closest('#invMake');
    if (mk) {
      var count = parseInt(document.getElementById('invCount').value, 10) || 1;
      var note = document.getElementById('invNote').value;
      FG.api('/admin/api/invite', { method: 'POST', body: { count: count, note: note } })
        .then(function (d) {
          FG.toast('生成了 ' + d.codes.length + ' 个');
          document.getElementById('invNote').value = '';
          loadInvites();
        });
      return;
    }
    var cpy = e.target.closest('[data-copy-inv]');
    if (cpy) {
      copyPlain(cpy.dataset.copyInv).then(function (ok) {
        FG.toast(ok ? '已复制' : '复制失败', !ok);
      });
      return;
    }
    var del = e.target.closest('[data-del-inv]');
    if (del) {
      if (!confirm('删除这个邀请码？')) return;
      FG.api('/admin/api/invite/delete', { method: 'POST', body: { code: del.dataset.delInv } })
        .then(function () { loadInvites(); FG.toast('已删除'); });
    }
  });

  /* ---------- users ---------- */
  function fmtTs(ts) {
    if (!ts) return '—';
    var d = new Date(ts * 1000);
    var q = function (n) { return (n < 10 ? '0' : '') + n; };
    return (d.getMonth() + 1) + '-' + q(d.getDate()) + ' ' + q(d.getHours()) + ':' + q(d.getMinutes());
  }


  function loadUsers() {
    FG.api('/admin/api/users').then(function (d) {
      var tb = document.querySelector('#userTable tbody');
      if (!tb) return;
      var count = document.getElementById('userCount');
      if (count) count.textContent = d.rows.length;
      if (!d.rows.length) {
        tb.innerHTML = '<tr><td colspan="7" class="muted">还没有人注册</td></tr>';
        return;
      }
      tb.innerHTML = '';
      d.rows.forEach(function (u) {
        var tr = document.createElement('tr');
        tr.innerHTML =
          '<td class="num">' + u.id + '</td>' +
          '<td>' + esc(u.username) + '</td>' +
          '<td class="muted">' + fmtTs(u.created_at) + '</td>' +
          '<td class="muted">' + fmtTs(u.last_login) + '</td>' +
          '<td class="num">' + u.aggs + '</td>' +
          '<td>' + (u.disabled ? '<span class="u-off">已禁用</span>' : '<span class="u-on">正常</span>') + '</td>' +
          '<td class="num">' +
            '<button class="btn btn-sm" data-toggle-user="' + u.id + '" data-disabled="' + (u.disabled ? 1 : 0) + '">' +
              (u.disabled ? '启用' : '禁用') + '</button> ' +
            '<button class="btn btn-sm danger" data-del-user="' + u.id + '">删除</button>' +
          '</td>';
        tb.appendChild(tr);
      });
    });
  }

  /* ---------- user actions ---------- */
  document.addEventListener('click', function (e) {
    var tg = e.target.closest('[data-toggle-user]');
    if (tg) {
      FG.api('/admin/api/user', { method: 'POST', body: { id: tg.dataset.toggleUser, disabled: tg.dataset.disabled === '1' ? 0 : 1 } })
        .then(function () { loadUsers(); FG.toast('已更新'); });
      return;
    }
    var del = e.target.closest('[data-del-user]');
    if (del) {
      if (!confirm('删除这个用户？他生成的聚合接口也会一起删掉。')) return;
      FG.api('/admin/api/user/delete', { method: 'POST', body: { id: del.dataset.delUser } })
        .then(function () { loadUsers(); FG.toast('已删除'); });
    }
  });

  /* ---------- logs ---------- */
  function loadLogs() {
    FG.api('/admin/api/logs').then(function (d) {
      var tb = document.querySelector('#logTable tbody');
      tb.innerHTML = d.logs.map(function (l) {
        var t = new Date(l.ts * 1000).toLocaleString('zh-CN', { hour12: false });
        return '<tr><td class="mono dim">' + t + '</td><td>' + l.kind + '</td>' +
          '<td class="mono ellip" title="' + esc(l.note) + '">' + esc(l.target) + '</td>' +
          '<td><span class="badge ' + (l.status === 'ok' ? 'ok' : 'err') + '">' + l.status + '</span></td>' +
          '<td class="num mono">' + l.bytes + '</td><td class="num mono">' + l.ms + '</td></tr>';
      }).join('') || '<tr><td colspan="6" class="dim">还没有记录</td></tr>';
    }).catch(function (e) { FG.toast(e.message, true); });
  }
  var refresh = document.getElementById('refreshLogs');
  if (refresh) refresh.addEventListener('click', loadLogs);

  /* ---------- password ---------- */
  document.getElementById('pwForm').addEventListener('submit', function (e) {
    e.preventDefault();
    var fd = new FormData(e.target);
    FG.api('/admin/api/password', { method: 'POST', body: { old: fd.get('old'), new: fd.get('new') } })
      .then(function () { FG.toast('密码已更新，请用新密码重新登录'); setTimeout(function () { location.href = '/admin/login'; }, 1200); })
      .catch(function (err) { FG.toast(err.message, true); });
  });

  loadOverview();
})();
