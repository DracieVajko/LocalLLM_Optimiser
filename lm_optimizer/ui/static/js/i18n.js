/*
 * UI language for the browser page.
 *
 * The page is written in English; this script replaces what is shown. The
 * dictionaries (static/i18n/<lang>.json) are shared with the native window.
 * A key may contain `{}` for a value, and a translation may name them `{0}`, `{1}`.
 * Code samples, model output and anything marked translate="no" stay as they are.
 */
(() => {
  'use strict';
  const KEY = 'llm-optimiser-language';
  const ATTRIBUTES = ['title', 'placeholder', 'aria-label', 'alt'];
  const SKIP = 'script, style, code, pre, textarea, iframe, [translate="no"]';
  const KNOWN = ['en', 'sk', 'cs', 'de', 'pl', 'hu', 'uk', 'es', 'fr'];

  function choice() {
    try {
      const saved = localStorage.getItem(KEY);
      if (saved === 'system') return 'system';
      if (KNOWN.includes(saved)) return saved;
      return 'system';
    } catch (_) { return 'system'; }
  }
  const system = String((navigator.languages && navigator.languages[0]) || navigator.language || '').toLowerCase();
  function systemLang() {
    for (const code of KNOWN) {
      if (code !== 'en' && new RegExp('^' + code + '\\b').test(system)) return code;
    }
    return 'en';
  }
  const lang = choice() === 'system' ? systemLang() : choice();
  document.documentElement.lang = lang;

  let words = {};
  let patterns = [];

  function fill(template, values) {
    let next = 0;
    return template.replace(/\{(\d*)\}/g, (_, index) => values[index === '' ? next++ : Number(index)] ?? '');
  }

  function build(dictionary) {
    words = dictionary;
    patterns = Object.keys(dictionary)
      .filter((key) => key.includes('{}'))
      // The most specific text first: more fixed letters win.
      .sort((a, b) => b.replace(/\{\}/g, '').length - a.replace(/\{\}/g, '').length)
      .map((key) => ({
        key,
        test: new RegExp('^' + key.split('{}').map((part) => part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('(.*?)') + '$')
      }));
  }

  function translate(text) {
    const plain = text.replace(/\s+/g, ' ').trim();
    if (!plain || !/[A-Za-z]{2}/.test(plain)) return text;
    let result = Object.prototype.hasOwnProperty.call(words, plain) ? words[plain] : null;
    if (result === null) {
      for (const { key, test } of patterns) {
        const match = test.exec(plain);
        if (!match) continue;
        const values = match.slice(1).map((value) => {
          const clean = value.trim();
          return Object.prototype.hasOwnProperty.call(words, clean) ? words[clean] : value;
        });
        result = fill(words[key], values);
        break;
      }
    }
    // "name · state · 4.5.0 → 4.5.1": translate each part on its own.
    if (result === null && / [·→] /.test(plain)) {
      result = plain.split(/( [·→] )/).map((part) => (/^ [·→] $/.test(part) ? part : translate(part))).join('');
    }
    if (result === null) return text;
    return /^\s*/.exec(text)[0] + result + /\s*$/.exec(text)[0];
  }

  // Remember what was written, so a text is never translated twice.
  const done = new WeakMap();
  function textNode(node) {
    if (done.get(node) === node.data) return;
    const parent = node.parentElement;
    if (!parent || parent.closest(SKIP)) return;
    const shown = translate(node.data);
    if (shown !== node.data) {
      // The value of an option without a value is its text: keep the original.
      if (parent.tagName === 'OPTION' && !parent.hasAttribute('value')) parent.setAttribute('value', node.data.trim());
      node.data = shown;
    }
    done.set(node, shown);
  }
  function attributes(element) {
    if (element.closest('[translate="no"]')) return;
    for (const name of ATTRIBUTES) {
      const value = element.getAttribute(name);
      if (!value) continue;
      const seen = done.get(element) || {};
      if (seen[name] === value) continue;
      const shown = translate(value);
      done.set(element, { ...seen, [name]: shown });
      if (shown !== value) element.setAttribute(name, shown);
    }
  }
  function walk(root) {
    if (root.nodeType === Node.TEXT_NODE) { textNode(root); return; }
    if (root.nodeType !== Node.ELEMENT_NODE) return;
    attributes(root);
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      if (walker.currentNode.nodeType === Node.TEXT_NODE) textNode(walker.currentNode);
      else attributes(walker.currentNode);
    }
  }

  function watch() {
    walk(document.documentElement);
    new MutationObserver((changes) => {
      for (const change of changes) {
        if (change.type === 'childList') change.addedNodes.forEach(walk);
        else if (change.type === 'characterData') textNode(change.target);
        else attributes(change.target);
      }
    }).observe(document.documentElement, {
      subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRIBUTES
    });
  }

  const ready = lang === 'en' ? Promise.resolve() : fetch('/static/i18n/' + lang + '.json')
    .then((answer) => (answer.ok ? answer.json() : Promise.reject(new Error('HTTP ' + answer.status))))
    .then((dictionary) => {
      build(dictionary);
      if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', watch);
      else watch();
    })
    .catch((error) => { document.documentElement.lang = 'en'; console.warn('The language file could not be read:', error); });

  window.I18N = {
    lang, choice, ready, translate,
    locale: choice() === 'system' ? undefined : lang,
    choose(value) {
      try { localStorage.setItem(KEY, value); } catch (_) { /* only for this visit */ }
      window.location.href = '/settings';
    }
  };
})();
