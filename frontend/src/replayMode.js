// Global state for ReplayTV Paper/Live mode filter
// NOT localStorage/sessionStorage — persists in module scope across component re-renders
export const replayMode = {
  value: 'ALL', // 'PAPER' | 'LIVE' | 'ALL'
  listeners: new Set(),

  set(newValue) {
    this.value = newValue;
    this.listeners.forEach(fn => fn(newValue));
  },

  get() {
    return this.value;
  },

  subscribe(fn) {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }
};