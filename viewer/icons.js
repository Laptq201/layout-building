// The page's line icons, on a 24 px grid.
const D = {
  back: '<path d="M14.5 5.5 8 12l6.5 6.5"/>', forward: '<path d="M9.5 5.5 16 12l-6.5 6.5"/>', chevron: '<path d="M9.5 5.5 16 12l-6.5 6.5"/>',
  play: '<path d="M8 5.2v13.6a.8.8 0 0 0 1.2.7l10.6-6.8a.8.8 0 0 0 0-1.4L9.2 4.5a.8.8 0 0 0-1.2.7z" fill="currentColor" stroke="none"/>',
  pause: '<rect x="6.5" y="5" width="4" height="14" rx="1.2" fill="currentColor" stroke="none"/><rect x="13.5" y="5" width="4" height="14" rx="1.2" fill="currentColor" stroke="none"/>',
  camera: '<rect x="3" y="7" width="18" height="12.5" rx="2.5"/><path d="M8.5 7 10 4.5h4L15.5 7"/><circle cx="12" cy="13" r="3.4"/>',
  video: '<rect x="2.5" y="6.5" width="12.5" height="11" rx="2.5"/><path d="M15 11l6-3.500v9L15 13"/>',
  users: '<circle cx="9" cy="8" r="3.3"/><path d="M3 19.500c.4-3.6 2.7-5.5 6-5.500s5.6 1.9 6 5.5"/><path d="M15.5 5a3.2 3.2 0 0 1 0 6"/><path d="M17.5 14.300c2 .7 3.2 2.5 3.5 5.2"/>',
  gear: '<path d="M4 7h9M17.5 7H20M4 12h2.500M11 12h9M4 17h7M15.5 17H20"/><circle cx="15.2" cy="7" r="2.2"/><circle cx="8.8" cy="12" r="2.2"/><circle cx="13.2" cy="17" r="2.2"/>',
  home: '<path d="M4 10.5 12 4l8 6.500V19a1.5 1.5 0 0 1-1.5 1.500h-13A1.5 1.5 0 0 1 4 19z"/><path d="M9.5 20.500V14h5v6.5"/>',
  maximize: '<path d="M4 9V5.500A1.5 1.5 0 0 1 5.5 4H9M15 4h3.500A1.5 1.5 0 0 1 20 5.500V9M20 15v3.500a1.5 1.5 0 0 1-1.5 1.500H15M9 20H5.500A1.5 1.5 0 0 1 4 18.500V15"/>',
  minus: '<path d="M5.5 12h13"/>', plus: '<path d="M12 5.500v13M5.5 12h13"/>', x: '<path d="M6.5 6.500l11 11M17.5 6.500l-11 11"/>',
  panel: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M14.5 4.500v15"/>',
  plug: '<path d="M9 3.500V8M15 3.500V8M6.5 8h11v3.500a5.5 5.5 0 0 1-11 0zM12 17v3.5"/>',
  day: '<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6 7 7M17 17l1.4 1.400M5.6 18.4 7 17M17 7l1.4-1.4"/>',
  dusk: '<path d="M7.5 16a4.5 4.5 0 0 1 9 0M3 16h1.500M19.5 16H21M12 7V9M6 10l1.3 1.300M18 10l-1.3 1.300M3.5 20h17"/>',
  night: '<path d="M19.5 14.200A8 8 0 0 1 9.8 4.500a8 8 0 1 0 9.7 9.700z"/>',
};
export function icon(name) {
  const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('class', 'ic'); s.setAttribute('aria-hidden', 'true');
  for (const [k, v] of Object.entries({ fill: 'none', stroke: 'currentColor', 'stroke-width': 1.9, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' })) s.setAttribute(k, v);
  s.innerHTML = D[name] || ''; return s;
}
/** Puts a drawing in front of the text of every <x data-icon="name">. */
export function setup(root = document) {
  root.querySelectorAll('[data-icon]').forEach((host) => { const { icon: name } = host.dataset; delete host.dataset.icon; host.classList.add('has-ic'); host.prepend(icon(name)); });
}
