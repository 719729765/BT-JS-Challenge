(function () {
  'use strict';
  var data = window.BTJSC_SLIDER || {};
  var track = document.getElementById('track');
  var target = document.getElementById('target');
  var thumb = document.getElementById('thumb');
  var status = document.getElementById('status');
  if (!track || !target || !thumb || !data.token || !data.verify_url) {
    if (status) status.textContent = '滑块初始化失败，请刷新页面重试。';
    return;
  }
  var targetX = Number(data.target);
  var maxX = Math.max(0, track.clientWidth - thumb.offsetWidth);
  target.style.left = Math.max(0, Math.min(maxX, targetX)) + 'px';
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
  function addPoint(force) {
    if (!dragging) return;
    var t = Math.max(1, Math.round(performance.now() - startTime));
    var x = Math.round(currentX * 10) / 10;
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
    if (submitted) return;
    submitted = true;
    var elapsed = Math.round(performance.now() - startTime);
    addPoint(true);
    setStatus('正在验证操作……');
    fetch(data.verify_url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({token: data.token, distance: currentX, trace: trace, duration: elapsed})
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
    if (submitted || dragging) return;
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
    dragging = false;
    addPoint(true);
    var tolerance = 7;
    if (Math.abs(currentX - targetX) <= tolerance && trace.length >= 6) {
      verify();
    } else {
      reset(trace.length < 6 ? '拖动轨迹太短，请按住滑块并平稳拖动。' : '还没有对准标记位置，请再试一次。');
    }
  }
  thumb.addEventListener('pointerup', endDrag);
  thumb.addEventListener('pointercancel', function () { if (dragging) reset('操作已取消，请再次拖动。'); });
  thumb.addEventListener('lostpointercapture', function () { if (dragging) reset('操作已取消，请再次拖动。'); });
  window.addEventListener('resize', function () {
    if (dragging || submitted) return;
    maxX = Math.max(0, track.clientWidth - thumb.offsetWidth);
    target.style.left = Math.max(0, Math.min(maxX, targetX)) + 'px';
    setX(0);
  });
})();
