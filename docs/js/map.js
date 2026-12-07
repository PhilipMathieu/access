// MapLibre GL JS map of walking access to conserved land in Maine (refresh v2).
// Layer and style definitions are shared with the print page: js/access-layers.js.

if (typeof pmtiles === 'undefined') {
    console.error('PMTiles library not loaded. Ensure pmtiles.js is loaded before map.js');
}
if (typeof ACCESS === 'undefined') {
    console.error('access-layers.js not loaded. Ensure it is loaded before map.js');
}

const protocol = new pmtiles.Protocol();
maplibregl.addProtocol('pmtiles', protocol.tile);

const TILESETS = {
    hexes: './data/hexes.pmtiles',
    blocks: './data/blocks.pmtiles',
    tracts: './data/tracts.pmtiles',
    conserved: './data/conserved_lands.pmtiles',
};
const tilesets = {};
for (const [key, url] of Object.entries(TILESETS)) {
    tilesets[key] = new pmtiles.PMTiles(url);
    protocol.add(tilesets[key]);
}

// Map state (equity layer, metric, parks toggle, overlays); starts from ?query parameters.
const mapState = ACCESS.stateFromParams(new URLSearchParams(window.location.search));

const map = new maplibregl.Map({
    container: 'map',
    style: 'https://tiles.openfreemap.org/styles/positron',
    center: [-69.0, 44.5], // Maine
    zoom: 6.5,
    hash: true, // share the map position in the URL
    attributionControl: false,
});

map.addControl(new maplibregl.NavigationControl(), 'top-right');
map.addControl(new maplibregl.AttributionControl({
    compact: true,
    customAttribution: ACCESS.ATTRIBUTION.parks,
}), 'bottom-right');
map.addControl(new maplibregl.ScaleControl({ maxWidth: 100, unit: 'metric' }), 'bottom-right');

// Legend and layer controls
class LegendControl {
    constructor(state) {
        this._state = state;
        this._container = document.createElement('div');
        this._container.className = 'maplibregl-ctrl maplibregl-ctrl-group map-legend';
        this._container.id = 'map-legend';
        const isMobile = window.innerWidth <= 992;
        this._isCollapsed = isMobile;
        try {
            const saved = localStorage.getItem('legend-collapsed');
            if (saved === 'true') this._isCollapsed = true;
            else if (saved === 'false' && !isMobile) this._isCollapsed = false;
        } catch (e) {
            // localStorage not available
        }
    }

    onAdd(map) {
        this._map = map;
        this._render();
        return this._container;
    }

    _render() {
        const s = this._state;
        const collapsed = this._isCollapsed;
        const equityOptions = Object.entries(ACCESS.EQUITY)
            .map(([k, e]) => `<option value="${k}"${k === s.equity ? ' selected' : ''}>${e.label}</option>`).join('');
        const metricOptions = Object.entries(ACCESS.METRICS)
            .map(([k, m]) => `<option value="${k}"${k === s.metric ? ' selected' : ''}>${m.label}</option>`).join('');
        const check = (id, key, label, swatch) => `
            <label class="legend-check" for="${id}">
                <input type="checkbox" id="${id}" data-key="${key}"${s[key] ? ' checked' : ''}>
                ${swatch || ''}<span>${label}</span>
            </label>`;
        this._container.innerHTML = `
            <div class="legend-header">
                <h5>Map Legend</h5>
                <button class="legend-toggle-btn" id="legend-collapse-btn" aria-label="${collapsed ? 'Expand' : 'Collapse'} legend"
                    aria-expanded="${!collapsed}" title="${collapsed ? 'Expand' : 'Collapse'} legend">
                    <i class="fas fa-chevron-${collapsed ? 'down' : 'up'}"></i>
                </button>
            </div>
            <div class="legend-content${collapsed ? ' collapsed' : ''}">
                <div class="legend-section">
                    <label class="legend-label" for="metric-select">Colour hexagons by</label>
                    <select id="metric-select" class="legend-select">${metricOptions}</select>
                    <label class="legend-label" for="equity-select">Equity layer</label>
                    <select id="equity-select" class="legend-select">${equityOptions}</select>
                    ${check('toggle-parks', 'parks', 'Include public parks (PAD-US + OSM)')}
                </div>
                <div class="legend-section" id="legend-key">${ACCESS.keyHtml(s)}</div>
                <div class="legend-section">
                    ${check('toggle-tracts', 'tracts', 'Disadvantaged tracts',
                        '<span class="legend-color legend-hatch"></span>')}
                    ${check('toggle-conserved', 'conserved', 'Conserved lands',
                        '<span class="legend-color" style="background-color:#508142;opacity:0.6;"></span>')}
                    ${check('toggle-blocks', 'blocks', 'Census blocks (zoom 9+)',
                        '<span class="legend-color" style="background-color:#3182bd;"></span>')}
                </div>
                <div class="legend-section legend-note">
                    Hexagons: H3 res 8 below zoom ${ACCESS.HEX_SWITCH_ZOOM}, res 9 above.
                    Access counts conserved land only unless public parks are included.
                </div>
            </div>`;
        this._bind();
    }

    _changed() {
        ACCESS.applyState(this._map, this._state);
        const key = this._container.querySelector('#legend-key');
        if (key) key.innerHTML = ACCESS.keyHtml(this._state);
    }

    _bind() {
        const c = this._container;
        c.querySelector('#metric-select').addEventListener('change', (e) => {
            this._state.metric = e.target.value;
            this._changed();
        });
        c.querySelector('#equity-select').addEventListener('change', (e) => {
            this._state.equity = e.target.value;
            this._changed();
        });
        c.querySelectorAll('input[type=checkbox][data-key]').forEach((box) => {
            box.addEventListener('change', () => {
                this._state[box.dataset.key] = box.checked;
                this._changed();
            });
        });
        const btn = c.querySelector('#legend-collapse-btn');
        btn.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();
            this._isCollapsed = !this._isCollapsed;
            try {
                localStorage.setItem('legend-collapsed', String(this._isCollapsed));
            } catch (err) {
                // ignore
            }
            this._render();
        });
    }

    onRemove() {
        this._container.parentNode.removeChild(this._container);
        this._map = undefined;
    }
}

// Custom MapLibre Control for Search
class SearchControl {
    constructor() {
        this._container = document.createElement('div');
        this._container.className = 'maplibregl-ctrl search-control';
        this._container.id = 'search-control';
    }

    onAdd(map) {
        this._map = map;
        this._container.innerHTML = `
            <div class="search-box">
                <input type="text" id="search-input" placeholder="Search address or location..." aria-label="Search address or location">
                <button id="search-button" aria-label="Search"><i class="fas fa-search"></i></button>
                <button id="locate-button" aria-label="Use current location"><i class="fas fa-crosshairs"></i></button>
            </div>
            <div id="search-results" class="search-results"></div>
        `;
        
        // Wait for DOM to update, then setup search
        setTimeout(() => {
            this._setupSearch();
        }, 10);
        
        return this._container;
    }

    _setupSearch() {
        // Call the existing setupSearch function with the map instance
        if (typeof setupSearch === 'function') {
            setupSearch(this._map);
        }
    }

    onRemove() {
        this._container.parentNode.removeChild(this._container);
        this._map = undefined;
    }
}

// Add the legend and search controls, the layers and the popups once the style has loaded
let controlsAdded = false;

map.on('load', () => {
    if (!controlsAdded) {
        map.addControl(new SearchControl(), 'top-left');
        map.addControl(new LegendControl(mapState), 'bottom-left');
        controlsAdded = true;
    }
    ACCESS.addLayers(map, mapState);

    const popup = new maplibregl.Popup({ closeButton: true, closeOnClick: false, maxWidth: '320px' });
    const clickable = ['blocks-fill', 'hex9-fill', 'hex8-fill', 'conserved-lands-fill'];

    map.on('click', (e) => {
        const layers = clickable.filter((id) => map.getLayer(id) &&
            map.getLayoutProperty(id, 'visibility') !== 'none');
        const features = map.queryRenderedFeatures(e.point, { layers });
        if (!features.length) return;
        // A block (when shown) or a hexagon wins over the conserved land beneath it.
        const f = features.find((x) => x.layer.id !== 'conserved-lands-fill') || features[0];
        let html;
        if (f.layer.id === 'blocks-fill') html = ACCESS.blockPopupHtml(f.properties, mapState);
        else if (f.layer.id === 'conserved-lands-fill') html = ACCESS.conservedPopupHtml(f.properties);
        else html = ACCESS.hexPopupHtml(f.properties, mapState);
        popup.setLngLat(e.lngLat).setHTML(html).addTo(map);
    });

    for (const id of clickable) {
        map.on('mouseenter', id, () => { map.getCanvas().style.cursor = 'pointer'; });
        map.on('mouseleave', id, () => { map.getCanvas().style.cursor = ''; });
    }
    console.log('Map loaded');
});

// Error handling
map.on('error', (e) => {
    console.error('Map error:', e && e.error ? e.error : e);
});

// Report tilesets that fail to load
const pmtilesErrors = [];
for (const [key, t] of Object.entries(tilesets)) {
    t.getHeader().catch((error) => {
        console.error(`Error loading ${key} PMTiles:`, error);
        pmtilesErrors.push(key);
        showPmtilesError();
    });
}

function showPmtilesError() {
    if (pmtilesErrors.length > 0 && !document.getElementById('pmtiles-error')) {
        const errorDiv = document.createElement('div');
        errorDiv.id = 'pmtiles-error';
        errorDiv.className = 'alert alert-warning';
        errorDiv.style.cssText = 'position: absolute; top: 80px; left: 20px; z-index: 1001; max-width: 300px;';
        errorDiv.innerHTML = `
            <h5>Data Loading Warning</h5>
            <p>The following data layers failed to load: ${pmtilesErrors.join(', ')}.</p>
            <p>Some map features may not be available.</p>
        `;
        document.getElementById('map').appendChild(errorDiv);
        setTimeout(() => {
            if (errorDiv.parentNode) errorDiv.parentNode.removeChild(errorDiv);
        }, 10000);
    }
}

// Re-add the hatch image if the style is replaced
map.on('styleimagemissing', (e) => {
    if (e.id !== 'hatch-red') console.warn('Missing image:', e.id);
});

// Search functionality (IMP-006)
function setupSearch(mapInstance) {
    // Use provided map instance or fall back to global map
    const mapToUse = mapInstance || map;
    const searchInput = document.getElementById('search-input');
    const searchButton = document.getElementById('search-button');
    const locateButton = document.getElementById('locate-button');
    const searchResults = document.getElementById('search-results');
    
    if (!searchInput || !searchButton || !locateButton || !searchResults) {
        console.warn('Search elements not found');
        return;
    }
    
    // Geocoding using Nominatim (OpenStreetMap's geocoding service)
    async function geocode(query) {
        try {
            const response = await fetch(
                `https://nominatim.openstreetmap.org/search?format=json&q=${encodeURIComponent(query)}&limit=5&bounded=1&viewbox=-71.0,43.0,-66.0,47.0`
            );
            const data = await response.json();
            return data;
        } catch (error) {
            console.error('Geocoding error:', error);
            return [];
        }
    }
    
    // Find nearest conserved land
    async function findNearestConservedLand(lng, lat) {
        // This would require querying the conserved lands layer
        // For now, we'll zoom to the location and show a message
        mapToUse.flyTo({
            center: [lng, lat],
            zoom: 14,
            duration: 1500
        });
        
        // Show a marker at the location
        if (mapToUse.getLayer('user-location')) {
            mapToUse.removeLayer('user-location');
            mapToUse.removeSource('user-location');
        }
        
        mapToUse.addSource('user-location', {
            type: 'geojson',
            data: {
                type: 'Feature',
                geometry: {
                    type: 'Point',
                    coordinates: [lng, lat]
                }
            }
        });
        
        mapToUse.addLayer({
            id: 'user-location',
            type: 'circle',
            source: 'user-location',
            paint: {
                'circle-radius': 8,
                'circle-color': '#4285F4',
                'circle-stroke-width': 2,
                'circle-stroke-color': '#ffffff'
            }
        });
        
        // Show popup with message
        new maplibregl.Popup()
            .setLngLat([lng, lat])
            .setHTML('<div class="popup-content"><h4>Your Location</h4><p>Use the map to explore conserved lands near you.</p></div>')
            .addTo(mapToUse);
    }
    
    // Search button handler
    searchButton.addEventListener('click', async () => {
        const query = searchInput.value.trim();
        if (!query) return;
        
        searchResults.innerHTML = '<p>Searching...</p>';
        const results = await geocode(query);
        
        if (results.length === 0) {
            searchResults.innerHTML = '<p>No results found. Try a different search term.</p>';
            return;
        }
        
        let html = '<ul class="search-results-list">';
        results.forEach((result, index) => {
            html += `<li class="search-result-item" data-lng="${result.lon}" data-lat="${result.lat}" data-display="${result.display_name}">
                <strong>${result.display_name}</strong>
            </li>`;
        });
        html += '</ul>';
        searchResults.innerHTML = html;
        
        // Add click handlers to results
        document.querySelectorAll('.search-result-item').forEach(item => {
            item.addEventListener('click', () => {
                const lng = parseFloat(item.dataset.lng);
                const lat = parseFloat(item.dataset.lat);
                const displayName = item.dataset.display;
                
                mapToUse.flyTo({
                    center: [lng, lat],
                    zoom: 14,
                    duration: 1500
                });
                
                new maplibregl.Popup()
                    .setLngLat([lng, lat])
                    .setHTML(`<div class="popup-content"><h4>${displayName}</h4></div>`)
                    .addTo(mapToUse);
                
                searchResults.innerHTML = '';
                searchInput.value = '';
            });
        });
    });
    
    // Enter key handler
    searchInput.addEventListener('keypress', (e) => {
        if (e.key === 'Enter') {
            searchButton.click();
        }
    });
    
    // Location button handler (FR-003)
    locateButton.addEventListener('click', () => {
        if (!navigator.geolocation) {
            alert('Geolocation is not supported by your browser.');
            return;
        }
        
        locateButton.disabled = true;
        locateButton.innerHTML = '<i class="fas fa-spinner fa-spin"></i>';
        
        navigator.geolocation.getCurrentPosition(
            (position) => {
                const lng = position.coords.longitude;
                const lat = position.coords.latitude;
                findNearestConservedLand(lng, lat);
                locateButton.disabled = false;
                locateButton.innerHTML = '<i class="fas fa-crosshairs"></i>';
            },
            (error) => {
                alert('Unable to retrieve your location. Please check your browser settings.');
                locateButton.disabled = false;
                locateButton.innerHTML = '<i class="fas fa-crosshairs"></i>';
            }
        );
    });
}

// Custom MapLibre Control for Tool Buttons (IMP-006)
class ToolControl {
    constructor() {
        this._container = document.createElement('div');
        this._container.className = 'maplibregl-ctrl maplibregl-ctrl-group';
    }

    onAdd(map) {
        this._map = map;
        
        // Add print button
        const printButton = document.createElement('button');
        printButton.id = 'print-button';
        printButton.className = 'maplibregl-ctrl-icon';
        printButton.type = 'button';
        printButton.innerHTML = '<i class="fas fa-print"></i>';
        printButton.title = 'Print Map';
        printButton.setAttribute('aria-label', 'Print map');
        printButton.setAttribute('tabindex', '0');
        printButton.addEventListener('click', (e) => {
            e.preventDefault();
            e.stopPropagation();

            // Get current map state
            const center = this._map.getCenter();
            const zoom = this._map.getZoom();

            // Navigate to print page with map position and layer state in the URL
            const printUrl = new URL('print.html', window.location.href);
            printUrl.hash = '';
            printUrl.search = '';
            printUrl.searchParams.set('center', `${center.lng},${center.lat}`);
            printUrl.searchParams.set('zoom', zoom.toFixed(2));
            ACCESS.stateToParams(mapState, printUrl.searchParams);

            // Open print page in new window
            window.open(printUrl.toString(), '_blank');
        });
        
        // Handle map resize when print dialog opens/closes
        window.addEventListener('beforeprint', () => {
            // Resize map to match print container dimensions
            setTimeout(() => {
                this._map.resize();
            }, 10);
        });
        
        window.addEventListener('afterprint', () => {
            // Resize map back to normal viewport
            setTimeout(() => {
                this._map.resize();
            }, 10);
        });
        printButton.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                printButton.click();
            }
        });
        
        // Add button to container
        this._container.appendChild(printButton);
        
        return this._container;
    }

    onRemove() {
        this._container.parentNode.removeChild(this._container);
        this._map = undefined;
    }
}

// Initialize tool controls on map load
map.on('load', () => {
    map.addControl(new ToolControl(), 'top-right');
});

// Keyboard navigation support (FR-003 - Accessibility)
document.addEventListener('keydown', (e) => {
    // Escape key closes popup
    if (e.key === 'Escape') {
        const popups = document.querySelectorAll('.maplibregl-popup');
        popups.forEach(popup => {
            if (popup.parentNode) {
                popup.parentNode.removeChild(popup);
            }
        });
    }
    
    // Tab navigation for map controls
    if (e.key === 'Tab') {
        // Ensure focus is visible
        const focused = document.activeElement;
        if (focused && (focused.classList.contains('map-control-button') || 
            focused.id === 'search-input' || 
            focused.id === 'basemap-select')) {
            focused.style.outline = '2px solid #508142';
            focused.style.outlineOffset = '2px';
        }
    }
});

// Remove focus outline on mouse click (but keep for keyboard)
document.addEventListener('mousedown', () => {
    document.body.classList.add('using-mouse');
});

document.addEventListener('keydown', () => {
    document.body.classList.remove('using-mouse');
});

// Screen reader announcements (FR-003 - Accessibility)
function announceToScreenReader(message) {
    const announcement = document.createElement('div');
    announcement.setAttribute('role', 'status');
    announcement.setAttribute('aria-live', 'polite');
    announcement.setAttribute('aria-atomic', 'true');
    announcement.className = 'sr-only';
    announcement.style.cssText = 'position: absolute; left: -10000px; width: 1px; height: 1px; overflow: hidden;';
    announcement.textContent = message;
    document.body.appendChild(announcement);
    
    setTimeout(() => {
        document.body.removeChild(announcement);
    }, 1000);
}

// Add ARIA labels to map controls
map.on('load', () => {
    const mapContainer = document.getElementById('map');
    if (mapContainer) {
        mapContainer.setAttribute('role', 'application');
        mapContainer.setAttribute('aria-label', 'Interactive map showing access to conserved lands in Maine');
    }
});

// Print metadata update function (IMP-009)
function updatePrintMetadata(mapInstance) {
    const mapToUse = mapInstance || map;

    // Update date in footer
    const printDateFooter = document.getElementById('print-date-footer');
    if (printDateFooter) {
        const now = new Date();
        const center = mapToUse.getCenter();
        const zoom = mapToUse.getZoom();
        printDateFooter.textContent = `${now.toLocaleDateString('en-US', {
            year: 'numeric',
            month: 'short',
            day: 'numeric'
        })} | ${center.lat.toFixed(3)}°N, ${Math.abs(center.lng).toFixed(3)}°W | Zoom: ${zoom.toFixed(1)}`;
    }

    // Calculate and update scale
    updatePrintScale(mapToUse);
}

// Calculate scale bar for print (IMP-009)
function updatePrintScale(mapInstance) {
    const mapToUse = mapInstance || map;

    // Get map bounds and calculate meters per pixel at center
    const y = mapToUse.getCenter().lat;
    const metersPerPixel = 40075017 * Math.abs(Math.cos(y * Math.PI / 180)) / Math.pow(2, mapToUse.getZoom() + 8);

    // Scale bar is 40mm on print (approximately 151 pixels at 96 DPI)
    const scaleBarWidthPixels = 151;
    const scaleBarMeters = metersPerPixel * scaleBarWidthPixels;

    // Convert to appropriate unit (km or miles)
    let scaleText;
    let scaleRatio;

    if (scaleBarMeters >= 1000) {
        const km = scaleBarMeters / 1000;
        // Round to nice number
        let roundedKm;
        if (km >= 10) {
            roundedKm = Math.round(km / 10) * 10;
        } else if (km >= 5) {
            roundedKm = 5;
        } else if (km >= 2) {
            roundedKm = 2;
        } else {
            roundedKm = 1;
        }
        scaleText = `0 — ${roundedKm} km`;
        scaleRatio = `1:${Math.round(roundedKm * 1000 / 0.04).toLocaleString()}`; // 40mm in meters
    } else {
        // Use meters
        let roundedM;
        if (scaleBarMeters >= 500) {
            roundedM = 500;
        } else if (scaleBarMeters >= 200) {
            roundedM = 200;
        } else if (scaleBarMeters >= 100) {
            roundedM = 100;
        } else {
            roundedM = 50;
        }
        scaleText = `0 — ${roundedM} m`;
        scaleRatio = `1:${Math.round(roundedM / 0.04).toLocaleString()}`;
    }

    // Update scale labels
    const printScaleLabel = document.getElementById('print-scale-label');
    if (printScaleLabel) {
        printScaleLabel.textContent = `Scale: ${scaleRatio}`;
    }

    const printScaleDistance = document.getElementById('print-scale-distance');
    if (printScaleDistance) {
        printScaleDistance.textContent = scaleText;
    }
}

// Update scale when map moves
map.on('moveend', () => {
    updatePrintScale(map);
});

// Initialize print metadata on load
map.on('load', () => {
    updatePrintMetadata(map);
});

