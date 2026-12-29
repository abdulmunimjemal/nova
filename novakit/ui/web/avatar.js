/* The avatar, drawn as SVG from novakit/ui/avatar/parts.json (served by /api/avatar). The app draws the same file with
   layers (macapp/Sources/NovaApp/Panel/Avatar*.swift). Colours arrive already worked out, so none are computed here. */
(() => {
  'use strict';

  let drawings = 0;

  const colours = (cat, picks) => Object.assign({}, ...cat.colour_slots.map((slot) => cat.colours[slot][picks[slot]]));

  // face: a name in parts.faces. opts: { halo, class, label }.
  function svg(cat, picks, face = 'neutral', opts = {}) {
    const P = cat.parts, roles = colours(cat, picks), id = `av${++drawings}`, defs = [], used = new Set();
    const f = P.faces[face] || P.faces.neutral;
    const slots = Object.fromEntries(P.slots.map((s) => [s.id, s]));
    const chosen = P.slots.filter((s) => s.options).map((s) => s.options[picks[s.id]] || s.options[s.default]);
    const hidden = new Set(chosen.flatMap((o) => o.hides || []));
    const option = (slot) => slots[slot].options[picks[slot]] || slots[slot].options[slots[slot].default];

    const paint = (value) => {
      if (!value) return 'none';
      if (value[0] === '#') return value;
      const g = P.gradients[value];
      if (!g) return roles[value] || 'none';
      if (!used.has(value)) {
        used.add(value);
        const stops = g.stops.map(([at, role, alpha]) =>
          `<stop offset="${at}" stop-color="${paint(role)}"${alpha === undefined ? '' : ` stop-opacity="${alpha}"`}/>`).join('');
        defs.push(g.type === 'radial'
          ? `<radialGradient id="${id}${value}" cx="${g.at[0]}" cy="${g.at[1]}" r="${g.r}">${stops}</radialGradient>`
          : `<linearGradient id="${id}${value}" x1="${g.from[0]}" y1="${g.from[1]}" x2="${g.to[0]}" y2="${g.to[1]}">${stops}</linearGradient>`);
      }
      return `url(#${id}${value})`;
    };
    const path = (s) => `<path d="${s.d}" fill="${paint(s.fill)}"`
      + (s.stroke ? ` stroke="${paint(s.stroke)}" stroke-width="${s.w}" stroke-linecap="round" stroke-linejoin="round"` : '')
      + (s.op === undefined ? '' : ` opacity="${s.op}"`) + (s.evenodd ? ' fill-rule="evenodd"' : '') + '/>';
    const shapes = (list) => (list || []).map(path).join('');
    const cubic = (p) => `M${p[0]} ${p[1]}C${p.slice(2, 8).join(' ')}`;
    const line = (d, stroke, width) => `<path d="${d}" fill="none" stroke="${paint(stroke)}" stroke-width="${width}" stroke-linecap="round"/>`;

    function eyes() {
      return P.eye.at.map(([x, y], i) => {
        let ball = '';
        if (f.open > 0) {
          defs.push(`<clipPath id="${id}eye${i}"><path d="${P.eye.white}"/></clipPath>`);
          ball = `<g transform="scale(${f.size} ${f.size * f.open})"><path d="${P.eye.white}" fill="#fffdfb"/>`
            + `<g clip-path="url(#${id}eye${i})"><g transform="translate(${f.look[0]} ${f.look[1]}) scale(${f.pupil})">${shapes(P.eye.iris)}</g></g></g>`;
        } else ball = shapes(P.eye.under);
        return `<g transform="translate(${x} ${y})"><g class="av-eye">${ball}${line(cubic(f.lid), P.lid.stroke, f.lidW)}</g></g>`;
      }).join('');
    }
    function mouth() {
      const m = f.mouth, style = P.mouth, mid = (m[0] + m[6]) / 2;
      const d = `${cubic(m)}C${m.slice(8, 14).join(' ')}Z`;
      const [rx, ry] = style.tongueSize;
      defs.push(`<clipPath id="${id}mouth"><path d="${d}"/></clipPath>`);
      return `<g transform="translate(0 ${option('beard').mouthDy || 0})"><path d="${d}" fill="${style.fill}"/>`
        + `<g clip-path="url(#${id}mouth)"><rect x="${mid - 40}" y="${f.teeth - 30}" width="80" height="30" fill="${style.teeth}"/>`
        + `<ellipse cx="${mid}" cy="${f.tongue}" rx="${rx}" ry="${ry}" fill="${style.tongue}"/></g>`
        + `<path d="${d}" fill="none" stroke="${paint(style.stroke)}" stroke-width="${style.w}" stroke-linejoin="round"/></g>`;
    }
    const live = () => P.cheeks.at.map(([x, y]) =>
      `<g transform="translate(${x} ${y})" opacity="${f.blush}">${path(P.cheeks.shape)}</g>`).join('') + mouth() + eyes();
    const brows = () => {
      const b = option('brows'), lift = option('glasses').browLift || 0;
      return [f.browL, f.browR].map((p) => line(cubic(p.map((v, i) => (i % 2 ? v + b.bend[(i - 1) / 2] - lift : v))),
        P.brow.stroke, b.w)).join('');
    };

    const turn = `translate(0 ${f.dy}) rotate(${f.tilt} ${P.neck[0]} ${P.neck[1]})`;
    const layers = P.layers.map((name) => {
      if (hidden.has(name)) return '';
      let inner = name === 'live' ? live() : name === 'brows' ? brows()
        : shapes(P.base[name]) + chosen.map((o) => shapes(o[name])).join('');
      if (!inner) return '';
      if (name !== 'bust') inner = `<g transform="${turn}">${inner}</g>`;
      return P.still.includes(name) ? `<g mask="url(#${id}fade)">${inner}</g>` : inner;
    }).join('');
    const extras = `<g transform="${turn}">${f.extras.map((e) => shapes(P.extras[e])).join('')}</g>`;
    const [vx, vy, vw, vh] = P.view, [from, to] = P.fade;
    defs.push(`<linearGradient id="${id}fg" gradientUnits="userSpaceOnUse" x1="0" y1="${from}" x2="0" y2="${to}">`
      + '<stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#000"/></linearGradient>'
      + `<mask id="${id}fade" maskUnits="userSpaceOnUse" x="${vx - 20}" y="${vy - 30}" width="${vw + 40}" height="${vh + 40}">`
      + `<rect x="${vx - 20}" y="${vy - 30}" width="${vw + 40}" height="${vh + 40}" fill="url(#${id}fg)"/></mask>`);
    let halo = '';
    if (opts.halo !== false) {
      const h = P.halo;
      defs.push(`<radialGradient id="${id}halo"><stop offset="0.45" stop-color="${h.colour}" stop-opacity="0.55"/>`
        + `<stop offset="1" stop-color="${h.colour}" stop-opacity="0"/></radialGradient>`);
      halo = `<ellipse cx="${h.centre[0]}" cy="${h.centre[1]}" rx="${h.radius[0]}" ry="${h.radius[1]}" fill="url(#${id}halo)"/>`;
    }
    const label = opts.label ? `role="img" aria-label="${opts.label}"` : 'aria-hidden="true"';
    return `<svg class="${opts.class || 'avatar'}" viewBox="${P.view.join(' ')}" ${label}><defs>${defs.join('')}</defs>`
      + `${halo}${layers}${extras}</svg>`;
  }

  // The drawing as an element.
  function node(cat, picks, face, opts) {
    const box = document.createElement('template');
    box.innerHTML = svg(cat, picks, face, opts);
    return box.content.firstElementChild;
  }

  window.NovaAvatar = { svg, node };
})();
