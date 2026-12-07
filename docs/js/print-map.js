// Print page map. Layers and styles come from js/access-layers.js; the main map
// passes its position and layer state (metric, equity layer, parks toggle, overlays)
// in the query string.

if (typeof pmtiles === 'undefined') {
    console.error('PMTiles library not loaded. Ensure pmtiles.js is loaded before print-map.js');
}

const protocol = new pmtiles.Protocol();
maplibregl.addProtocol('pmtiles', protocol.tile);
for (const f of ['hexes', 'blocks', 'tracts', 'conserved_lands']) {
    protocol.add(new pmtiles.PMTiles(`./data/${f}.pmtiles`));
}

// Get map center and zoom from URL parameters (passed from main page)
const urlParams = new URLSearchParams(window.location.search);
const center = urlParams.get('center') ? 
    urlParams.get('center').split(',').map(Number) : 
    [-69.0, 44.5]; // Default to Maine center
const zoom = urlParams.get('zoom') ? 
    parseFloat(urlParams.get('zoom')) : 
    6.5; // Default zoom

// Initialize map
const printState = ACCESS.stateFromParams(urlParams);

const map = new maplibregl.Map({
    container: 'map',
    style: 'https://tiles.openfreemap.org/styles/positron',
    center: center,
    zoom: zoom,
    hash: false, // Don't use URL hash on print page
    preserveDrawingBuffer: true
});

// Add default MapLibre scale control after map is ready
map.on('style.load', () => {
    map.addControl(new maplibregl.ScaleControl({
        maxWidth: 100,
        unit: 'metric'
    }), 'bottom-left');
});

// Update print metadata
function updatePrintMetadata() {
    const now = new Date();
    const mapCenter = map.getCenter();
    const mapZoom = map.getZoom();

    // Update date in footer
    const printDateFooter = document.getElementById('print-date-footer');
    if (printDateFooter) {
        printDateFooter.textContent = now.toLocaleDateString('en-US', {
            year: 'numeric',
            month: 'short',
            day: 'numeric'
        });
    }

    // Update center coordinates
    const printCenter = document.getElementById('print-center');
    if (printCenter) {
        printCenter.textContent = `${mapCenter.lat.toFixed(3)}°N, ${Math.abs(mapCenter.lng).toFixed(3)}°W`;
    }

    // Update zoom level
    const printZoom = document.getElementById('print-zoom');
    if (printZoom) {
        printZoom.textContent = mapZoom.toFixed(1);
    }

    // Update scale
    updatePrintScale();
}

// Calculate scale bar
function updatePrintScale() {
    const y = map.getCenter().lat;
    const metersPerPixel = 40075017 * Math.abs(Math.cos(y * Math.PI / 180)) / Math.pow(2, map.getZoom() + 8);

    // Scale bar is 25mm on print (approximately 94 pixels at 96 DPI)
    const scaleBarWidthPixels = 94;
    const scaleBarMeters = metersPerPixel * scaleBarWidthPixels;

    // Convert to appropriate unit (km or miles)
    let scaleText;
    let scaleRatio;

    if (scaleBarMeters >= 1000) {
        const km = scaleBarMeters / 1000;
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
        scaleRatio = `1:${Math.round(roundedKm * 1000 / 0.025).toLocaleString()}`; // 25mm in meters
    } else {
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
        scaleRatio = `1:${Math.round(roundedM / 0.025).toLocaleString()}`;
    }

    // Update scale distance label
    const printScaleDistance = document.getElementById('print-scale-distance');
    if (printScaleDistance) {
        printScaleDistance.textContent = scaleText;
    }
}

// Legend key and layer description for the current state
function updatePrintLegend() {
    const key = document.getElementById('print-legend-key');
    if (key) key.innerHTML = ACCESS.keyHtml(printState);
    const eq = document.getElementById('print-legend-equity');
    if (eq) eq.textContent = `Disadvantaged tracts: ${ACCESS.EQUITY[printState.equity].label}`;
    const parks = document.getElementById('print-legend-parks');
    if (parks) {
        parks.textContent = printState.parks
            ? 'Access includes public parks (PAD-US 4.1 open-access areas and OpenStreetMap parks): sensitivity run, not the headline.'
            : 'Access counts conserved land only (v2 headline).';
    }
}

// Initialize map when loaded
map.on('load', () => {
    ACCESS.addLayers(map, printState);
    updatePrintLegend();
    updatePrintMetadata();

    map.on('moveend', () => {
        updatePrintMetadata();
    });

    setTimeout(() => {
        map.resize();
    }, 100);
});

window.addEventListener('resize', () => {
    map.resize();
});

window.addEventListener('beforeprint', () => {
    map.resize();
    updatePrintMetadata();
});
