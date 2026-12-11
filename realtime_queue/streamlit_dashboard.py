"""Mount the unmodified dashboard assets inside an isolated Streamlit component."""
from pathlib import Path
import streamlit as st

WEB = Path(__file__).resolve().parent / 'web'
PAGE = (WEB / 'index.html').read_text(encoding='utf-8')
BODY = PAGE.split('<body>', 1)[1].split('</body>', 1)[0]
HTML = '<div class="queue-body">' + BODY + '</div>'
CSS = (WEB / 'style.css').read_text(encoding='utf-8').replace(':root', ':host').replace('body{', '.queue-body{')
# File-input handlers retain their input reference across asynchronous reads.
SCRIPT = (WEB / 'app.js').read_text(encoding='utf-8')

# Scope original document queries to this component. Keep all original playback,
# geometry, state persistence, CSV, and API logic rather than reimplementing it.
JS = r'''
const instances = new WeakMap();
export default function ({parentElement}) {
  if (instances.has(parentElement)) return instances.get(parentElement);
  const timers = new Set(), requests = new Set(), urls = new Set(), listeners = [];
  let disposed = false;
  const document = new Proxy(globalThis.document, {
    get(target, key) {
      if (key === 'getElementById') return id => parentElement.querySelector('#' + CSS.escape(id));
      if (key === 'querySelector') return selector => parentElement.querySelector(selector);
      if (key === 'querySelectorAll') return selector => parentElement.querySelectorAll(selector);
      if (key === 'addEventListener') return (name, handler, options) => {
        parentElement.addEventListener(name, handler, options); listeners.push([name, handler, options]);
      };
      const value = Reflect.get(target, key, target);
      return typeof value === 'function' ? value.bind(target) : value;
    }
  });
  const setTimeout = (callback, delay, ...args) => {
    if (disposed) return 0;
    const timer = globalThis.setTimeout(() => {timers.delete(timer); if (!disposed) callback(...args);}, delay);
    timers.add(timer); return timer;
  };
  const clearTimeout = timer => {timers.delete(timer); globalThis.clearTimeout(timer);};
  const fetch = (path, options={}) => {
    const controller = new AbortController(); requests.add(controller);
    return globalThis.fetch(path, {...options, signal:controller.signal}).finally(() => requests.delete(controller));
  };
  const URL = {
    createObjectURL(value) {const url=globalThis.URL.createObjectURL(value); urls.add(url); return url;},
    revokeObjectURL(url) {urls.delete(url); globalThis.URL.revokeObjectURL(url);}
  };
''' + SCRIPT + r'''
  const cleanup = () => {
    disposed=true; generation++;
    for(const timer of timers) globalThis.clearTimeout(timer);
    for(const controller of requests) controller.abort();
    for(const [name,handler,options] of listeners) parentElement.removeEventListener(name,handler,options);
    video.pause(); video.removeAttribute('src'); video.load();
    for(const url of urls) globalThis.URL.revokeObjectURL(url);
    instances.delete(parentElement);
  };
  instances.set(parentElement,cleanup);
  return cleanup;
}
'''

_DASHBOARD = st.components.v2.component('queue_original_dashboard', html=HTML, css=CSS, js=JS)


def dashboard():
    return _DASHBOARD(key='queue_original_dashboard', width='stretch', height='content')
