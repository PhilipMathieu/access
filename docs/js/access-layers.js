// Shared layer definitions for the v2 access map (index.html and print.html).
//
// Tilesets (built by src/visualization/web_tiles.py; columns in DATA_DICTIONARY.md):
//   data/hexes.pmtiles            hex8 (zoom < 11) and hex9 (zoom >= 11), populated H3 hexes
//   data/blocks.pmtiles           blocks, populated 2020 census blocks clipped to land
//   data/tracts.pmtiles           cejst2_tracts (2010 tracts), eji_tracts (2020 tracts)
//   data/conserved_lands.pmtiles  conserved_lands, Maine Conserved Lands snapshot
//
// Headline (v2): access means conserved land within the walk time. The parks
// toggle (off by default) switches to the v2-padus-osm sensitivity run, which
// also counts PAD-US 4.1 open-access areas and OpenStreetMap parks.

/* exported ACCESS */
const ACCESS = (() => {
    const HEX_SWITCH_ZOOM = 11; // decision 7: res 8 statewide, res 9 from zoom 11

    const ATTRIBUTION = {
        hexes: 'Walk network &amp; parks &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a> (ODbL); ' +
            'blocks &amp; population: US Census Bureau TIGER/Line 2020, P.L. 94-171',
        parks: '<a href="https://doi.org/10.5066/P96WBCHS">PAD-US 4.1</a> (USGS, public domain)',
        conserved: 'Conserved lands: Maine GeoLibrary',
        tracts: 'CEJST 2.0; CDC/ATSDR EJI 2024',
    };

    // Equity layers: key -> hex share column, block flag, tract layer and filter.
    const EQUITY = {
        cejst2: {
            label: 'CEJST 2.0 (headline)',
            hex: 'dis_cejst2',
            block: 'DISADV_CEJST2',
            tractLayer: 'cejst2_tracts',
            tractFilter: ['==', ['get', 'SN_C'], 1],
        },
        eji: {
            label: 'EJI 2024, RPL_EJI > 0.6666',
            hex: 'dis_eji',
            block: 'DISADV_EJI',
            tractLayer: 'eji_tracts',
            tractFilter: ['==', ['get', 'DISADV_EJI'], 1],
        },
        eji_ser: {
            label: 'EJI 2024, RPL_SER > 0.6666',
            hex: 'dis_eji_ser',
            block: 'DISADV_EJI_SER',
            tractLayer: 'eji_tracts',
            tractFilter: ['==', ['get', 'DISADV_EJI_SER'], 1],
        },
        eji_q75: {
            label: 'EJI 2024, RPL_EJI ≥ 0.75',
            hex: 'dis_eji_q75',
            block: 'DISADV_EJI_Q75',
            tractLayer: 'eji_tracts',
            tractFilter: ['==', ['get', 'DISADV_EJI_Q75'], 1],
        },
    };

    const METRICS = {
        acc10: { label: 'Within a 10-minute walk', key: 'Residents within a 10-minute walk', minutes: 10 },
        acc60: { label: 'Within a 60-minute walk', key: 'Residents within a 60-minute walk', minutes: 60 },
        disadv: { label: 'In disadvantaged tracts', key: 'Residents in disadvantaged tracts', minutes: null },
    };

    // Five equal classes of a 0-1 share (ColorBrewer Blues / Oranges).
    const BREAKS = [0.2, 0.4, 0.6, 0.8];
    const BLUES = ['#deebf7', '#9ecae1', '#6baed6', '#3182bd', '#08519c'];
    const ORANGES = ['#fee6ce', '#fdbe85', '#fd8d3c', '#e6550d', '#a63603'];
    const NO_ACCESS_BLOCK = '#d9d9d9';
    const HATCH = '#d54400';

    const DEFAULT_STATE = {
        metric: 'acc10',
        equity: 'cejst2',
        parks: false,
        conserved: true,
        tracts: true,
        blocks: false,
    };

    function stateFromParams(params, base) {
        const s = Object.assign({}, base || DEFAULT_STATE);
        if (params.get('metric') in METRICS) s.metric = params.get('metric');
        if (params.get('equity') in EQUITY) s.equity = params.get('equity');
        if (params.has('parks')) s.parks = params.get('parks') === '1';
        for (const k of ['conserved', 'tracts', 'blocks']) {
            if (params.has(k)) s[k] = params.get(k) === '1';
        }
        return s;
    }

    function stateToParams(state, params) {
        params.set('metric', state.metric);
        params.set('equity', state.equity);
        for (const k of ['parks', 'conserved', 'tracts', 'blocks']) {
            params.set(k, state[k] ? '1' : '0');
        }
        return params;
    }

    function hexField(state) {
        if (state.metric === 'disadv') return EQUITY[state.equity].hex;
        return state.metric + (state.parks ? '_parks' : '');
    }

    function rampColors(state) {
        return state.metric === 'disadv' ? ORANGES : BLUES;
    }

    function stepExpression(field, colors) {
        return ['step', ['coalesce', ['get', field], 0],
            colors[0], BREAKS[0], colors[1], BREAKS[1], colors[2], BREAKS[2], colors[3], BREAKS[3], colors[4]];
    }

    function hexFill(state) {
        return stepExpression(hexField(state), rampColors(state));
    }

    function blockFill(state) {
        if (state.metric === 'disadv') {
            return ['case', ['==', ['get', EQUITY[state.equity].block], 1], ORANGES[3], ORANGES[0]];
        }
        const field = state.parks ? 'MIN_all_land_min100_padus_osm' : 'MIN_all_land_min100';
        const t = METRICS[state.metric].minutes;
        return ['case',
            ['all', ['has', field], ['<=', ['to-number', ['get', field], 999], t]], BLUES[3],
            NO_ACCESS_BLOCK];
    }

    function hatchImage(map, done) {
        if (map.hasImage('hatch-red')) { if (done) done(); return; }
        const svg = `<svg width="8" height="8" viewBox="0 0 8 8" xmlns="http://www.w3.org/2000/svg">
            <path d="M-1,1 L9,-7 M-1,9 L9,1" stroke="${HATCH}" stroke-width="1.5" stroke-opacity="0.8"/></svg>`;
        const img = new Image(8, 8);
        img.onload = () => {
            if (!map.hasImage('hatch-red')) map.addImage('hatch-red', img);
            if (done) done();
        };
        img.src = 'data:image/svg+xml;base64,' + btoa(svg);
    }

    function addSources(map) {
        const src = (id, file, attribution) => {
            if (!map.getSource(id)) {
                map.addSource(id, { type: 'vector', url: `pmtiles://./data/${file}`, attribution });
            }
        };
        src('hexes', 'hexes.pmtiles', ATTRIBUTION.hexes);
        src('blocks', 'blocks.pmtiles', ATTRIBUTION.hexes);
        src('tracts', 'tracts.pmtiles', ATTRIBUTION.tracts);
        src('conserved-lands', 'conserved_lands.pmtiles', ATTRIBUTION.conserved);
    }

    // Adds every layer (once) and applies the state. Safe to call again after a style change.
    function addLayers(map, state) {
        addSources(map);
        const add = (layer) => { if (!map.getLayer(layer.id)) map.addLayer(layer); };
        add({
            id: 'hex8-fill', type: 'fill', source: 'hexes', 'source-layer': 'hex8',
            maxzoom: HEX_SWITCH_ZOOM,
            paint: { 'fill-color': hexFill(state), 'fill-opacity': 0.8 },
        });
        add({
            id: 'hex9-fill', type: 'fill', source: 'hexes', 'source-layer': 'hex9',
            minzoom: HEX_SWITCH_ZOOM,
            paint: { 'fill-color': hexFill(state), 'fill-opacity': 0.75 },
        });
        add({
            id: 'hex9-outline', type: 'line', source: 'hexes', 'source-layer': 'hex9',
            minzoom: 13,
            paint: { 'line-color': '#ffffff', 'line-width': 0.4, 'line-opacity': 0.6 },
        });
        add({
            id: 'blocks-fill', type: 'fill', source: 'blocks', 'source-layer': 'blocks',
            minzoom: 9,
            layout: { visibility: state.blocks ? 'visible' : 'none' },
            paint: { 'fill-color': blockFill(state), 'fill-opacity': 0.75 },
        });
        add({
            id: 'blocks-outline', type: 'line', source: 'blocks', 'source-layer': 'blocks',
            minzoom: 12,
            layout: { visibility: state.blocks ? 'visible' : 'none' },
            paint: { 'line-color': '#ffffff', 'line-width': 0.5 },
        });
        add({
            id: 'conserved-lands-fill', type: 'fill', source: 'conserved-lands', 'source-layer': 'conserved_lands',
            paint: { 'fill-color': '#508142', 'fill-opacity': 0.4 },
        });
        add({
            id: 'conserved-lands-outline', type: 'line', source: 'conserved-lands', 'source-layer': 'conserved_lands',
            paint: { 'line-color': '#3b6330', 'line-width': 0.8, 'line-opacity': 0.8 },
        });
        hatchImage(map, () => {
            for (const lyr of ['cejst2_tracts', 'eji_tracts']) {
                add({
                    id: `${lyr}-hatch`, type: 'fill', source: 'tracts', 'source-layer': lyr,
                    filter: ['boolean', false],
                    paint: { 'fill-pattern': 'hatch-red', 'fill-opacity': ['interpolate', ['linear'], ['zoom'], 6, 0.35, 11, 0.6] },
                });
                add({
                    id: `${lyr}-outline`, type: 'line', source: 'tracts', 'source-layer': lyr,
                    filter: ['boolean', false],
                    paint: { 'line-color': HATCH, 'line-width': ['interpolate', ['linear'], ['zoom'], 6, 0.5, 12, 1.5], 'line-opacity': 0.8 },
                });
            }
            applyState(map, state);
        });
        applyState(map, state);
    }

    function setVis(map, id, on) {
        if (map.getLayer(id)) map.setLayoutProperty(id, 'visibility', on ? 'visible' : 'none');
    }

    function applyState(map, state) {
        for (const id of ['hex8-fill', 'hex9-fill']) {
            if (map.getLayer(id)) map.setPaintProperty(id, 'fill-color', hexFill(state));
        }
        if (map.getLayer('blocks-fill')) map.setPaintProperty('blocks-fill', 'fill-color', blockFill(state));
        setVis(map, 'blocks-fill', state.blocks);
        setVis(map, 'blocks-outline', state.blocks);
        setVis(map, 'conserved-lands-fill', state.conserved);
        setVis(map, 'conserved-lands-outline', state.conserved);
        const eq = EQUITY[state.equity];
        for (const lyr of ['cejst2_tracts', 'eji_tracts']) {
            const on = state.tracts && eq.tractLayer === lyr;
            for (const suffix of ['-hatch', '-outline']) {
                const id = lyr + suffix;
                if (!map.getLayer(id)) continue;
                map.setFilter(id, eq.tractLayer === lyr ? eq.tractFilter : ['boolean', false]);
                setVis(map, id, on);
            }
        }
    }

    function pct(x) {
        return (x === undefined || x === null) ? '—' : `${Math.round(100 * x)}%`;
    }

    function hexPopupHtml(p, state) {
        const parks = state.parks;
        const rows = [];
        rows.push(`<div class="popup-header"><strong>Hexagon</strong>
            <span class="popup-meta">${p.pop < 1 ? '&lt;1' : Math.round(p.pop).toLocaleString()} residents</span></div>`);
        rows.push('<div class="popup-row popup-subhead">Share of residents with conserved land within</div>');
        rows.push(`<div class="popup-row"><strong>10 min:</strong> ${pct(p.acc10)}${parks ? ` &middot; with parks ${pct(p.acc10_parks)}` : ''}</div>`);
        rows.push(`<div class="popup-row"><strong>60 min:</strong> ${pct(p.acc60)}${parks ? ` &middot; with parks ${pct(p.acc60_parks)}` : ''}</div>`);
        if (p.walk_min_mean !== undefined && p.walk_min_mean !== null) {
            rows.push(`<div class="popup-row"><strong>Mean walk:</strong> ${p.walk_min_mean} min (residents within 60 min)</div>`);
        }
        rows.push('<div class="popup-row popup-subhead">Residents in disadvantaged tracts</div>');
        for (const [k, e] of Object.entries(EQUITY)) {
            const label = k === state.equity ? `<strong>${e.label}</strong>` : e.label;
            rows.push(`<div class="popup-row">${label}: ${pct(p[e.hex])}</div>`);
        }
        rows.push('<div class="popup-row popup-note">Residents are spread over hexagons by block land area.</div>');
        return `<div class="popup-content compact">${rows.join('')}</div>`;
    }

    function minutes(x) {
        return (x === undefined || x === null) ? 'over 60 min' : `${x} min`;
    }

    function blockPopupHtml(p, state) {
        const rows = [];
        rows.push(`<div class="popup-header"><strong>Census block ${p.GEOID20}</strong>
            <span class="popup-meta">${(p.P1_001N || 0).toLocaleString()} residents</span></div>`);
        rows.push(`<div class="popup-row"><strong>Walk to conserved land:</strong> ${minutes(p.MIN_all_land_min100)}</div>`);
        rows.push(`<div class="popup-row">Public access allowed only: ${minutes(p.MIN_allowed_only_min100)}</div>`);
        if (state.parks) {
            rows.push(`<div class="popup-row"><strong>With public parks:</strong> ${minutes(p.MIN_all_land_min100_padus_osm)}</div>`);
        }
        const flagged = Object.values(EQUITY).filter((e) => p[e.block] === 1).map((e) => e.label);
        rows.push(`<div class="popup-row"><strong>Disadvantaged under:</strong> ${flagged.length ? flagged.join('; ') : 'none of the four layers'}</div>`);
        return `<div class="popup-content compact">${rows.join('')}</div>`;
    }

    function conservedPopupHtml(p) {
        const esc = (s) => String(s === undefined || s === null ? '—' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        return `<div class="popup-content compact">
            <div class="popup-header"><strong>${esc(p.PARCEL_NAME)}</strong></div>
            <div class="popup-row"><strong>Holder:</strong> ${esc(p.HOLD1_NAME)}</div>
            <div class="popup-row"><strong>Public access:</strong> ${esc(p.PUB_ACCESS)}</div>
            <div class="popup-row"><strong>Acres:</strong> ${esc(p.CALC_AC)}</div></div>`;
    }

    // Colour key for the current state (HTML).
    function keyHtml(state) {
        const colors = rampColors(state);
        const labels = ['0–20%', '20–40%', '40–60%', '60–80%', '80–100%'];
        let title = METRICS[state.metric].key;
        if (state.metric !== 'disadv') {
            title += state.parks ? ' of conserved land or a public park' : ' of conserved land';
        } else {
            title += ` (${EQUITY[state.equity].label})`;
        }
        let html = `<div class="legend-key-title">${title}</div><div class="legend-ramp">`;
        colors.forEach((c, i) => {
            html += `<div class="legend-item"><div class="legend-color" style="background-color:${c};"></div><span>${labels[i]}</span></div>`;
        });
        html += '</div>';
        return html;
    }

    return {
        HEX_SWITCH_ZOOM, ATTRIBUTION, EQUITY, METRICS, DEFAULT_STATE, HATCH,
        stateFromParams, stateToParams, addLayers, applyState, keyHtml,
        hexPopupHtml, blockPopupHtml, conservedPopupHtml,
    };
})();
