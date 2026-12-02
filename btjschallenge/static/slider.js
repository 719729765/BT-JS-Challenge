(function () {
  'use strict';
  var data = window.BTJSC_SLIDER || {};
  var track = document.getElementById('track');
  var target = document.getElementById('target');
  var thumb = document.getElementById('thumb');
  var status = document.getElementById('status');
  if (!track || !target || !thumb || !data.init_url) {
    if (status) status.textContent = '滑块初始化失败，请刷新页面重试。';
    return;
  }
  var targetX = 0;
  var targetValue = 0;
  var maxX = Math.max(0, track.clientWidth - thumb.offsetWidth);
  var initialized = false;
  var dragging = false;
  var startPointer = 0;
  var startTime = 0;
  var currentX = 0;
  var trace = [];
  var submitted = false;

  function setStatus(text) { if (status) status.textContent = text; }
  function setX(x) {
    currentX = Math.max(0, Math.min(maxX, x));
    thumb.style.left = currentX + 'px';
  }
  function virtualX(x) {
    return maxX > 0 ? (Math.max(0, Math.min(maxX, x)) / maxX) * 320 : 0;
  }
  function addPoint(force) {
    if (!dragging) return;
    var t = Math.max(1, Math.round(performance.now() - startTime));
    var x = Math.round(virtualX(currentX) * 10) / 10;
    var last = trace.length ? trace[trace.length - 1] : null;
    if (force || !last || Math.abs(last[0] - x) >= 0.5 || t - last[1] >= 18) {
      if (trace.length < 96) trace.push([x, t]);
      else if (force) trace[trace.length - 1] = [x, t];
    }
  }
  function reset(message) {
    dragging = false;
    setX(0);
    trace = [];
    thumb.style.transition = 'left .18s ease';
    window.setTimeout(function () { thumb.style.transition = ''; }, 220);
    setStatus(message || '位置不正确，请再次拖动滑块。');
  }
  function verify() {
    if (!initialized || submitted) return;
    submitted = true;
    var elapsed = Math.round(performance.now() - startTime);
    setStatus('正在验证操作……');
    fetch(data.verify_url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({token: data.token, distance: virtualX(currentX), trace: trace, duration: elapsed})
    }).then(function (response) {
      if (response.status === 204) {
        setStatus('验证成功，正在返回原页面……');
        window.location.replace(data.original || '/');
        return;
      }
      submitted = false;
      return response.text().then(function () { reset('验证未通过，请稍慢一些再试一次。'); });
    }).catch(function () {
      submitted = false;
      reset('网络验证失败，请检查连接后重试。');
    });
  }
  thumb.addEventListener('pointerdown', function (event) {
    if (!initialized || submitted || dragging) return;
    event.preventDefault();
    dragging = true;
    startPointer = event.clientX;
    startTime = performance.now();
    trace = [[0, 0]];
    try { thumb.setPointerCapture(event.pointerId); } catch (e) {}
    setStatus('继续拖动至标记位置');
  });
  thumb.addEventListener('pointermove', function (event) {
    if (!dragging) return;
    event.preventDefault();
    setX(event.clientX - startPointer);
    addPoint(false);
  });
  function endDrag(event) {
    if (!dragging) return;
    if (event && typeof event.clientX === 'number') setX(event.clientX - startPointer);
    // Record the pointer-up endpoint while dragging is still true; otherwise
    // addPoint() drops the final point and the server rejects the transcript.
    addPoint(true);
    dragging = false;
    var tolerance = Number(data.tolerance || 5);
    if (Math.abs(virtualX(currentX) - targetValue) <= tolerance && trace.length >= 6) {
      verify();
    } else {
      reset(trace.length < 6 ? '拖动轨迹太短，请按住滑块并平稳拖动。' : '还没有对准标记位置，请再试一次。');
    }
  }
  thumb.addEventListener('pointerup', endDrag);
  thumb.addEventListener('pointercancel', function () { if (dragging) reset('操作已取消，请再次拖动。'); });
  thumb.addEventListener('lostpointercapture', function () { if (dragging) reset('操作已取消，请再次拖动。'); });
  window.addEventListener('resize', function () {
    if (!initialized || dragging || submitted) return;
    maxX = Math.max(0, track.clientWidth - thumb.offsetWidth);
    targetX = maxX * targetValue / 320;
    target.style.left = targetX + 'px';
    setX(0);
  });

  function initialize() {
    var initUrl = data.init_url + '?_btjsc=' + encodeURIComponent(
      String(Date.now()) + '-' + String(Math.random()).slice(2)
    );
    fetch(initUrl, {
      method: 'POST',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: {'Content-Type': 'application/json', 'Cache-Control': 'no-cache', 'Pragma': 'no-cache'},
      body: '{}'
    }).then(function (response) {
      if (!response.ok) throw new Error('challenge init ' + response.status);
      return response.json();
    }).then(function (challenge) {
      data.token = challenge && challenge.token;
      data.target = challenge && challenge.target;
      data.tolerance = challenge && challenge.tolerance;
      data.verify_url = challenge && challenge.verify_url;
      data.original = window.location.pathname + window.location.search + window.location.hash;
      if (!data.token || !data.verify_url || !isFinite(Number(data.target))) {
        throw new Error('invalid challenge response');
      }
      targetValue = Number(data.target);
      maxX = Math.max(0, track.clientWidth - thumb.offsetWidth);
      targetX = maxX * targetValue / 320;
      target.style.left = targetX + 'px';
      initialized = true;
      setStatus('按住滑块并拖动');
    }).catch(function () {
      setStatus('获取新验证凭证失败，请刷新页面重试。');
    });
  }
  setStatus('正在获取验证凭证……');
  initialize();
})();
