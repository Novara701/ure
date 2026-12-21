/* Apply the saved palette before the first paint, even on report pages. */
(function () {
  try {
    if (localStorage.getItem('ure-theme') === 'light') {
      document.documentElement.dataset.theme = 'light';
    }
  } catch (error) { /* Storage is optional. */ }
})();
