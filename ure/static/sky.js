/* Render the sky only when its size changes. CSS moves the finished layers. */
(function () {
  'use strict';
  const sky = document.querySelector('.sky');
  if (!sky) return;

  let seed;
  function random() {
    seed = (Math.imul(1664525, seed) + 1013904223) >>> 0;
    return seed / 4294967296;
  }

  function layer(name) {
    const canvas = sky.querySelector('.' + name);
    const scale = Math.min(window.devicePixelRatio || 1, 2, 3200 / canvas.clientWidth);
    canvas.width = Math.round(canvas.clientWidth * scale);
    canvas.height = Math.round(canvas.clientHeight * scale);
    const ctx = canvas.getContext('2d');
    ctx.scale(scale, scale);
    return ctx;
  }

  function star(ctx, x, y, r) {
    const halo = ctx.createRadialGradient(x, y, 0, x, y, r * 2);
    halo.addColorStop(0, '#e0dfff');
    halo.addColorStop(.12, '#b198ff80');
    halo.addColorStop(1, '#927aff00');
    ctx.fillStyle = halo;
    ctx.fillRect(x - 2*r, y - 2*r, 4*r, 4*r);
    ctx.beginPath();
    ctx.moveTo(x-r, y);
    ctx.quadraticCurveTo(x, y, x, y-r*1.3);
    ctx.quadraticCurveTo(x, y, x+r, y);
    ctx.quadraticCurveTo(x, y, x, y+r*1.3);
    ctx.quadraticCurveTo(x, y, x-r, y);
    ctx.fillStyle = '#f0eeff';
    ctx.fill();
  }

  function constellation(ctx, w, h) {
    ctx.fillStyle = '#dfdfff';
    for (let i = 0; i < w * h / 1750; i++) {
      const x = random() * w, y = random() * h;
      const size = .5 + Math.pow(random(), 3) * 1.6;
      ctx.globalAlpha = (.14 + random() * .72) * Math.min(1, Math.abs(x / w - .5) * 3 + .16);
      ctx.fillRect(x, y, size, size);
    }
    ctx.globalAlpha = .9;
    for (const [x, y, size] of [[.085,.29,4],[.218,.185,3],[.158,.62,6],[.8,.31,5],[.949,.48,3],[.866,.72,4],[.314,.82,3]]) {
      if (w > 740 || x < .1 || x > .9) star(ctx, x*w, y*h, size);
    }
  }

  // Draw a family of twisting curves on each side, viewed edge-on.
  function ribbon(ctx, dust, w, h, right) {
    const span = w * .52;
    const phase = right ? .75 : 0;
    const ink = right ? '133,142,255' : '168,112,255';
    const amplitude = Math.min(1, w / 1024);
    function height(t, z) {
      const crest = -83 * Math.cos(t*6.6 - .7 + phase) + 15;
      const fold = 105 * Math.sin(7.5*t + 1.7 + phase) * z;
      const curl = 55 * Math.sin(10*t + z*3.2 + phase);
      return h/2 + amplitude * (crest + fold + curl + (right ? -30 : 0));
    }
    for (const layer of [ctx, dust]) {
      layer.save();
      if (right) { layer.translate(w, 0); layer.scale(-1, 1); }
      layer.globalCompositeOperation = 'lighter';
    }
    // Diffuse light follows the main ridge.
    for (let i = 0; i < 46; i++) {
      const t = i/46, x = t*span, y = height(t, 0);
      const r = 145 * amplitude + 35;
      const light = ctx.createRadialGradient(x,y,0,x,y,r);
      light.addColorStop(0, 'rgba(' + ink + ',.09)');
      light.addColorStop(.45, 'rgba(92,54,250,.044)');
      light.addColorStop(1, 'rgba(50,32,190,0)');
      ctx.globalAlpha = Math.min(1, span/600) * (1-t);
      ctx.fillStyle = light;
      ctx.fillRect(x-r,y-r,2*r,2*r);
    }
    for (let j = -44; j <= 56; j++) {
      const z = j / 52;
      const edge = Math.exp(-Math.abs(z) * 11);
      ctx.beginPath();
      for (let x = 0; x <= span; x += 2) ctx.lineTo(x, height(x/span,z));
      ctx.lineWidth = .65;
      ctx.globalAlpha = .06 + .25*edge;
      ctx.strokeStyle = 'rgb(' + ink + ')';
      ctx.stroke();
      for (let x = random()*5; x < span; x += 4.5) {
        const t = x/span;
        const y = height(t, z);
        const r = .45 + random() * 1.15;
        ctx.globalAlpha = (.1 + random()*.65 + edge*.25) * (1-t);
        ctx.fillStyle = 'rgb(' + ink + ')';
        ctx.fillRect(x,y,r,r);
      }
    }
    for (let i = 0; i < span*11; i++) {
      const t = random(), x = t*span;
      const scatter = Math.pow(random(), 2) * (random()-.5) * 330;
      const y = height(t, (random()-.5)*.5) + scatter;
      const r = .4 + Math.pow(random(), 3) * 1.7;
      dust.globalAlpha = random() * (1-t);
      dust.fillStyle = '#b3a6ff';
      dust.fillRect(x,y,r,r);
    }
    ctx.restore();
    dust.restore();
  }

  function paint() {
    seed = 158;
    const w = sky.clientWidth;
    const stars = layer('stars');
    const waves = layer('waves');
    const dust = layer('dust');
    constellation(stars, w, stars.canvas.clientHeight);
    for (const right of [false, true]) ribbon(waves, dust, w, waves.canvas.clientHeight, right);
  }
  paint();
  let timer;
  window.addEventListener('resize', function () {
    clearTimeout(timer);
    timer = setTimeout(paint, 150);
  });
})();
