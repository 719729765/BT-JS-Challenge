(function () {
  'use strict';
  var data = window.BTJSC_DATA || {};
  var statusNode = document.getElementById('status');
  var progressNode = document.getElementById('progress');
  var started = 0;

  function rotr(x, n) { return (x >>> n) | (x << (32 - n)); }
  function sha256Hex(text) {
    var bytes = new TextEncoder().encode(text);
    var bitLen = bytes.length * 8;
    var paddedLen = Math.ceil((bytes.length + 9) / 64) * 64;
    var msg = new Uint8Array(paddedLen);
    msg.set(bytes);
    msg[bytes.length] = 0x80;
    var view = new DataView(msg.buffer);
    view.setUint32(paddedLen - 8, Math.floor(bitLen / 4294967296), false);
    view.setUint32(paddedLen - 4, bitLen >>> 0, false);
    var K = [
      0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
      0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
      0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
      0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
      0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
      0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
      0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
      0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
    ];
    var H = [0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19];
    var w = new Int32Array(64);
    for (var offset = 0; offset < paddedLen; offset += 64) {
      for (var i = 0; i < 16; i++) w[i] = view.getInt32(offset + i * 4, false);
      for (var j = 16; j < 64; j++) {
        var x = w[j - 15], y = w[j - 2];
        var s0 = rotr(x,7) ^ rotr(x,18) ^ (x >>> 3);
        var s1 = rotr(y,17) ^ rotr(y,19) ^ (y >>> 10);
        w[j] = (w[j - 16] + s0 + w[j - 7] + s1) | 0;
      }
      var a=H[0],b=H[1],c=H[2],d=H[3],e=H[4],f=H[5],g=H[6],h=H[7];
      for (var t = 0; t < 64; t++) {
        var S1 = rotr(e,6) ^ rotr(e,11) ^ rotr(e,25);
        var ch = (e & f) ^ (~e & g);
        var temp1 = (h + S1 + ch + K[t] + w[t]) | 0;
        var S0 = rotr(a,2) ^ rotr(a,13) ^ rotr(a,22);
        var maj = (a & b) ^ (a & c) ^ (b & c);
        var temp2 = (S0 + maj) | 0;
        h=g; g=f; f=e; e=(d+temp1)|0; d=c; c=b; b=a; a=(temp1+temp2)|0;
      }
      H[0]=(H[0]+a)|0; H[1]=(H[1]+b)|0; H[2]=(H[2]+c)|0; H[3]=(H[3]+d)|0;
      H[4]=(H[4]+e)|0; H[5]=(H[5]+f)|0; H[6]=(H[6]+g)|0; H[7]=(H[7]+h)|0;
    }
    return H.map(function (v) { return ('00000000' + (v >>> 0).toString(16)).slice(-8); }).join('');
  }
  function meetsDifficulty(hex, bits) {
    var whole = Math.floor(bits / 4), remain = bits % 4;
    for (var i = 0; i < whole; i++) if (hex.charAt(i) !== '0') return false;
    if (remain) return parseInt(hex.charAt(whole), 16) < (1 << (4 - remain));
    return true;
  }
  function setProgress(value) {
    if (progressNode) progressNode.style.width = Math.min(100, value) + '%';
  }
  function fail(message) {
    if (statusNode) statusNode.textContent = message;
  }
  function failMode(message) {
    fail(message || '当前选择的无感 JS 验证未能完成，请刷新页面重试。');
  }
  function run(challenge) {
    data.token = challenge && challenge.token;
    data.nonce = challenge && challenge.nonce;
    data.difficulty = challenge && challenge.difficulty;
    data.verify_url = challenge && challenge.verify_url;
    data.original = window.location.pathname + window.location.search + window.location.hash;
    var counter = 0;
    var max = 20000000;
    var difficulty = Math.max(8, Math.min(22, Number(data.difficulty || 17)));
    started = Date.now();
    if (!data.token || !data.nonce || !data.verify_url) {
      failMode('验证初始化失败，请刷新页面或联系网站管理员。');
      return;
    }
    function batch() {
      var end = Math.min(counter + 2500, max);
      for (; counter < end; counter++) {
        var hash = sha256Hex(data.nonce + ':' + counter);
        if (meetsDifficulty(hash, difficulty)) {
          if (statusNode) statusNode.textContent = '计算完成，正在提交验证结果……';
          fetch(data.verify_url, {
            method: 'POST',
            credentials: 'same-origin',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({token: data.token, counter: counter})
          }).then(function (response) {
            if (response.status === 204) {
              if (statusNode) statusNode.textContent = '验证成功，正在返回原页面……';
              setProgress(100);
              window.location.replace(data.original || '/');
              return;
            }
            failMode('无感 JS 验证未通过，请刷新页面重试。');
          }).catch(function () { failMode('无感 JS 验证连接失败，请刷新页面重试。'); });
          return;
        }
      }
      var ratio = counter / max;
      setProgress(Math.min(95, ratio * 100));
      var elapsed = Date.now() - started;
      if (elapsed > 25000 || counter >= max) {
        failMode('无感 JS 计算超时，请刷新页面重试。');
        return;
      }
      if (statusNode) statusNode.textContent = '正在完成浏览器检查…… ' + Math.floor(counter / 1000) + 'k';
      window.setTimeout(batch, 0);
    }
    batch();
  }
  function initialize() {
    if (!data.init_url) {
      failMode('验证初始化地址缺失，请刷新页面重试。');
      return;
    }
    // A unique query plus fetch cache:'no-store' prevents a page cache/CDN
    // from replaying an old signed challenge or an old Set-Cookie response.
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
    }).then(run).catch(function () {
      failMode('获取新验证凭证失败，请刷新页面重试。');
    });
  }
  if (window.crypto && window.TextEncoder) initialize();
  else failMode('当前浏览器不支持无感 JS 验证，请更换现代浏览器或联系网站管理员切换滑块模式。');
})();
