/* U-R-E. No dependencies. Live progress, the source dialog, the character count, the stage rail. */
(function () {
  'use strict';
  var SVGNS = 'http://www.w3.org/2000/svg';
  var root = document.documentElement;
  var theme = document.querySelector('.theme-switch');
  function updateThemeLabel() {
    var label = root.dataset.theme === 'light' ? 'Switch to dark theme' : 'Switch to light theme';
    theme.setAttribute('aria-label', label);
    theme.title = label;
  }
  theme.hidden = false;
  updateThemeLabel();
  theme.addEventListener('click', function () {
    root.dataset.theme = root.dataset.theme === 'light' ? 'dark' : 'light';
    try { localStorage.setItem('ure-theme', root.dataset.theme); } catch (error) { /* Session only. */ }
    updateThemeLabel();
  });

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = text;
    return n;
  }
  function mark(status, cls) {
    var s = document.createElementNS(SVGNS, 'svg');
    s.setAttribute('class', 'mark m-' + status + (cls ? ' ' + cls : ''));
    s.setAttribute('aria-hidden', 'true');
    s.setAttribute('focusable', 'false');
    var u = document.createElementNS(SVGNS, 'use');
    u.setAttribute('href', '#m-' + status);
    s.appendChild(u);
    return s;
  }
  var LABELS = { verified: 'Verified', partial: 'Partially verified', unverified: 'Unverified', inaccessible: 'Inaccessible', conflicting: 'Conflicting' };

  /* home: the count of characters typed into the question field */
  var q = document.getElementById('q');
  var qcount = document.getElementById('qcount');
  if (q && qcount) {
    var retry = document.querySelector('[data-retry]');
    var ready = Date.now() + (retry ? Number(retry.dataset.retry) * 1000 : 0);
    var go = q.form.querySelector('.go');
    function refreshLimit() {
      var seconds = Math.ceil((ready - Date.now()) / 1000);
      go.disabled = seconds > 0;
      if (retry) {
        retry.textContent = seconds > 0 ? 'You can start another search in ' + seconds + ' seconds.' : 'Ready to search again.';
        if (seconds <= 0) clearInterval(timer);
      }
    }
    if (retry) {
      retry.setAttribute('role', 'timer');
      var timer = setInterval(refreshLimit, 1000);
    }
    refreshLimit();
    window.addEventListener('pageshow', refreshLimit);
    q.form.addEventListener('submit', function (event) {
      if (go.disabled) event.preventDefault();
      else go.disabled = true;
    });
    var max = parseInt(q.getAttribute('maxlength'), 10) || 0;
    var count = function () { qcount.textContent = q.value.length + (max ? ' / ' + max : ''); };
    var examples = document.querySelector('.examples');
    examples.hidden = false;
    examples.addEventListener('click', function (event) {
      var button = event.target.closest('[data-example]');
      if (!button) return;
      q.value = button.dataset.example;
      count();
      q.focus();
    });
    q.addEventListener('input', count);
    window.addEventListener('pageshow', count);
    count();
  }

  document.addEventListener('click', function (e) {
    if (e.target.closest && e.target.closest('[data-print]')) window.print();
  });

  var filter = document.getElementById('provider-filter');
  if (filter) {
    document.getElementById('source-search').hidden = false;
    var groups = document.querySelectorAll('#providers details');
    var filtering = false;
    function filterProviders() {
      var words = filter.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
      var total = 0;
      groups.forEach(function (group) {
        var matches = 0;
        if (!filtering) group.dataset.wasOpen = String(group.open);
        group.querySelectorAll('dl > div').forEach(function (item) {
          var description = item.textContent.toLowerCase();
          item.hidden = !words.every(function (word) { return description.includes(word); });
          if (!item.hidden) matches++;
        });
        total += matches;
        group.hidden = !matches;
        group.open = words.length ? !!matches : group.dataset.wasOpen === 'true';
        group.querySelector('summary span').textContent = matches;
      });
      filtering = words.length > 0;
      document.getElementById('provider-count').textContent = filtering ?
        (total ? total + (total === 1 ? ' match' : ' matches') : 'No matches. Try a different topic or name.') : '';
    }
    filter.addEventListener('input', filterProviders);
    filterProviders();
  }

  /* live run */
  var live = document.querySelector('[data-page="live"]');
  if (live && live.getAttribute('data-status') !== 'error') {
    var run = live.getAttribute('data-run');
    var stageEl = document.getElementById('stage');
    var dirsEl = document.getElementById('dirs');
    var srcsEl = document.getElementById('srcs');
    var srcsEmpty = document.getElementById('srcs-empty');
    var logEl = document.getElementById('log');
    var rows = {};

    /* the stage rail: which of the six steps the run is on, filled from the stage events */
    var STEP_OF = { understanding: 0, planning: 1, expanding: 2, searching: 2, retrieving: 3, analyzing: 4, writing: 5 };
    var railItems = document.querySelectorAll('.rail li');
    var setRail = function (key) {
      var at = STEP_OF[key];
      if (at === undefined) return;
      Array.prototype.forEach.call(railItems, function (li, i) {
        li.classList.toggle('done', i < at);
        li.classList.toggle('now', i === at);
        if (i === at) li.setAttribute('aria-current', 'step');
        else li.removeAttribute('aria-current');
      });
    };

    var handlers = {
      stage: function (p) {
        stageEl.textContent = p.label;
        if (p.key) setRail(p.key);
        logEl.appendChild(el('li', 'head', p.label));
      },
      log: function (p) { logEl.appendChild(el('li', null, p.text)); },
      plan: function (p) {
        dirsEl.textContent = '';
        p.directions.forEach(function (d) {
          var li = el('li');
          li.appendChild(el('strong', null, d.label + '. '));
          li.appendChild(document.createTextNode('Searching for ' + d.queries.map(function (q) { return '"' + q + '"'; }).join(', ') + '.'));
          dirsEl.appendChild(li);
        });
      },
      source: function (p) {
        srcsEmpty.hidden = true;
        var li = el('li', 'srow');
        li.setAttribute('data-sid', p.sid);
        var sw = el('span', 'swap');
        sw.appendChild(mark('checking', 'from'));
        sw.appendChild(mark('checking', 'to'));
        li.appendChild(sw);
        li.appendChild(el('span', 'sid', p.sid));
        var st = el('span', 'st');
        st.appendChild(el('span', 't', p.title + (p.year ? ' (' + p.year + ')' : '')));
        st.appendChild(el('span', 'why', p.type + ', found by ' + p.provider));
        li.appendChild(st);
        var words = el('span', 'state words');
        words.appendChild(el('span', 'from', 'Checking'));
        words.appendChild(el('span', 'to', ''));
        li.appendChild(words);
        srcsEl.appendChild(li);
        rows[p.sid] = li;
      },
      update: function (p) {
        var li = rows[p.sid];
        if (!li) return;
        var to = li.querySelector('.swap .to');
        to.setAttribute('class', 'mark m-' + p.status + ' to');
        to.firstChild.setAttribute('href', '#m-' + p.status);
        li.querySelector('.words .to').textContent = LABELS[p.status] || p.status;
        li.querySelector('.why').textContent = p.reason;
        li.classList.add('done');
      },
      done: function () { window.location.reload(); },
      failed: function () { window.location.reload(); }
    };

    var init = document.getElementById('events-init');
    if (init) {
      JSON.parse(init.textContent).forEach(function (e) { if (handlers[e.kind]) handlers[e.kind](e.payload); });
    }
    if (live.hasAttribute('data-streamed')) {
      // Each template arrives in the original POST, before the final report redirect.
      var consume = function () {
        document.querySelectorAll('template[data-progress]').forEach(function (part) {
          JSON.parse(part.content.textContent).forEach(function (e) {
            if (e.kind !== 'done' && e.kind !== 'failed' && handlers[e.kind]) handlers[e.kind](e.payload);
          });
          part.remove();
        });
      };
      var observer = new MutationObserver(consume);
      observer.observe(document.body, { childList: true, subtree: true });
      consume();
      document.addEventListener('DOMContentLoaded', function () { observer.disconnect(); });
    } else if (typeof EventSource !== 'undefined') {
      var es = new EventSource('/r/' + run + '/events?after=' + (live.getAttribute('data-last') || '0'));
      Object.keys(handlers).forEach(function (kind) {
        es.addEventListener(kind, function (ev) {
          var p = {};
          try { p = JSON.parse(ev.data); } catch (err) { /* ignore a malformed event */ }
          handlers[kind](p);
        });
      });
      es.onerror = function () {
        if (es.readyState === 2) window.setTimeout(function () { window.location.reload(); }, 2000);
      };
    } else {
      window.setTimeout(function () { window.location.reload(); }, 4000);
    }
  }

  /* On small screens the section list folds away after a jump. */
  var toggle = document.querySelector('.index-toggle');
  if (toggle) {
    var sections = document.getElementById('sections');
    toggle.hidden = false;
    toggle.addEventListener('click', function () {
      toggle.setAttribute('aria-expanded', String(toggle.getAttribute('aria-expanded') !== 'true'));
    });
    sections.addEventListener('click', function (event) {
      if (event.target.closest('a')) toggle.setAttribute('aria-expanded', 'false');
    });
    var markSection = function () {
      sections.querySelectorAll('a').forEach(function (a) {
        if (a.hash === (location.hash || '#summary')) a.setAttribute('aria-current', 'location');
        else a.removeAttribute('aria-current');
      });
    };
    window.addEventListener('hashchange', markSection);
    markSection();
  }

  /* report: source dialog */
  var dlg = document.getElementById('srcdlg');
  var dataEl = document.getElementById('sources-data');
  if (dlg && dataEl && typeof dlg.showModal === 'function') {
    var data = JSON.parse(dataEl.textContent);
    var title = document.getElementById('dlg-title');
    var body = document.getElementById('dlg-body');
    var DOI = {
      confirmed: 'Crossref confirms this DOI for a work with the same title.',
      mismatch: 'The DOI record at Crossref has a different title.',
      not_found: 'Crossref does not know this DOI.',
      unchecked: 'Crossref could not be reached to check the DOI.'
    };
    var safeUrl = function (u) { return /^https?:\/\//i.test(u || ''); };

    var row = function (label, node) {
      var wrap = el('div');
      wrap.appendChild(el('dt', null, label));
      var dd = el('dd');
      if (typeof node === 'string') dd.textContent = node; else dd.appendChild(node);
      wrap.appendChild(dd);
      return wrap;
    };
    var link = function (href, text) {
      var a = el('a', 'mono', text);
      a.href = href;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      return a;
    };

    var openSource = function (sid) {
      var s = data[sid];
      if (!s) return;
      title.textContent = s.sid + '  ' + s.title;
      body.textContent = '';
      var stat = el('div', 'stat');
      stat.appendChild(mark(s.status));
      stat.appendChild(el('span', null, LABELS[s.status] || s.status));
      body.appendChild(stat);
      body.appendChild(el('p', null, s.reason));
      var dl = el('dl');
      dl.setAttribute('class', 'dl');
      if (s.status_before) dl.appendChild(row('Label before the comparison', LABELS[s.status_before] || s.status_before));
      dl.appendChild(row('Kind of source', s.type));
      if (s.authors && s.authors.length) dl.appendChild(row('Authors', s.authors.join(', ')));
      if (s.published) dl.appendChild(row('Publication date', s.published));
      else if (s.year) dl.appendChild(row('Year', String(s.year)));
      if (s.venue || s.publisher) dl.appendChild(row('Published in', [s.venue, s.publisher].filter(Boolean).join(', ')));
      dl.appendChild(row('What U-R-E read', s.retrieval));
      if (s.doi) {
        dl.appendChild(row('DOI', safeUrl('https://doi.org/' + s.doi) ? link('https://doi.org/' + s.doi, s.doi) : s.doi));
        if (DOI[s.doi_check]) dl.appendChild(row('DOI check', DOI[s.doi_check]));
      }
      if (safeUrl(s.url)) dl.appendChild(row('Original', link(s.url, s.url)));
      if (safeUrl(s.oa_url) && s.oa_url !== s.url) dl.appendChild(row('Open copy', link(s.oa_url, s.oa_url)));
      dl.appendChild(row('Found by', (s.found_by || [s.provider]).join(' and ')));
      dl.appendChild(row('Retrieved', (s.retrieved_at || '').slice(0, 10)));
      body.appendChild(dl);
      if (s.passages && s.passages.length) {
        var wrap = el('div');
        wrap.appendChild(el('dt', null, 'Passages used from this source'));
        s.passages.forEach(function (t) { wrap.appendChild(el('blockquote', null, t)); });
        body.appendChild(wrap);
      }
      if (s.context && s.context.length) {
        var context = el('div');
        context.appendChild(el('dt', null, 'Surrounding text supplied to the writer'));
        s.context.forEach(function (t) { context.appendChild(el('blockquote', null, t)); });
        body.appendChild(context);
      }
      if (s.observations && s.observations.length) {
        var annual = el('dl', 'dl');
        annual.appendChild(el('dt', null, 'Annual observations'));
        s.observations.forEach(function (v) { annual.appendChild(row(String(v.year), String(v.value))); });
        body.appendChild(annual);
      }
      dlg.showModal();
    };

    document.addEventListener('click', function (e) {
      var t = e.target.closest ? e.target.closest('[data-sid]') : null;
      if (t && data[t.getAttribute('data-sid')]) openSource(t.getAttribute('data-sid'));
      if (e.target.closest && e.target.closest('[data-close]')) dlg.close();
      if (e.target === dlg) dlg.close();
    });
  }
})();
