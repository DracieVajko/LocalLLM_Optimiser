/*
 * The look the user chose for the page: colours, sizes and corners.
 * Loaded in the head, so the page never shows the old look first.
 */
(() => {
  'use strict';
  const KEY = 'llm-optimiser-look';
  const ROOT = document.documentElement;
  const CHOICES = {
    colours: ['paper', 'ocean', 'forest', 'violet', 'sunset', 'contrast'],
    elements: ['normal', 'small', 'large'],
    corners: ['normal', 'small', 'large'],
    menu: ['normal', 'small', 'large'],
    blocks: ['equal', 'content'],
    models: ['2', 'list', '1', '3', '4']
  };
  function read() {
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(KEY)) || {}; } catch (_) { /* the original look */ }
    return Object.fromEntries(Object.entries(CHOICES).map(([name, values]) => [name, values.includes(saved[name]) ? saved[name] : values[0]]));
  }
  let look = read();
  const apply = () => Object.entries(look).forEach(([name, value]) => ROOT.setAttribute('data-' + name, value));
  apply();
  window.Look = {
    get: () => ({ ...look }),
    set(name, value) {
      if (!CHOICES[name] || !CHOICES[name].includes(value)) return;
      look = { ...look, [name]: value };
      apply();
      try { localStorage.setItem(KEY, JSON.stringify(look)); } catch (_) { /* only for this visit */ }
    },
    reset() {
      look = Object.fromEntries(Object.entries(CHOICES).map(([name, values]) => [name, values[0]]));
      apply();
      try { localStorage.removeItem(KEY); } catch (_) { /* only for this visit */ }
    }
  };
})();
