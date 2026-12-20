/**
 * Zero-dependency Web Mercator XYZ Tile Map Engine for Google Earth Engine (GEE).
 * Streams satellite tiles directly from Google Earth Engine map tile URLs
 * with smooth drag-pan, wheel/pinch-safe zoom, active zone markers, and point sampling.
 */

export interface GeeMarker {
  id: string;
  label: string;
  lat: number;
  lon: number;
  zoneCode: string;
  h3: string;
}

export interface GeeMapOptions {
  container: HTMLElement;
  initialLat: number;
  initialLon: number;
  initialZoom: number;
  markers: GeeMarker[];
  onPointSelect: (lat: number, lon: number, marker?: GeeMarker) => void;
  onViewChange?: (lat: number, lon: number, zoom: number) => void;
}

const TILE_SIZE = 256;
const MIN_ZOOM = 5;
const MAX_ZOOM = 14;
const ALLOWED_GEE_TILE_HOST = 'earthengine.googleapis.com';

function isAllowedGeeTileUrl(raw: string | null | undefined): raw is string {
  if (!raw || typeof raw !== 'string') return false;
  try {
    const probe = raw.replace(/\{[xyz]\}/g, '0');
    const parsed = new URL(probe);
    return parsed.protocol === 'https:' && parsed.hostname === ALLOWED_GEE_TILE_HOST;
  } catch {
    return false;
  }
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function latLonToWorldPx(lat: number, lon: number, zoom: number): { x: number; y: number } {
  const sinLat = Math.sin((clamp(lat, -85.0511, 85.0511) * Math.PI) / 180);
  const scale = TILE_SIZE * Math.pow(2, zoom);
  const x = ((lon + 180) / 360) * scale;
  const y = (0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI)) * scale;
  return { x, y };
}

function worldPxToLatLon(x: number, y: number, zoom: number): { lat: number; lon: number } {
  const scale = TILE_SIZE * Math.pow(2, zoom);
  const lon = (x / scale) * 360 - 180;
  const n = Math.PI - (2 * Math.PI * y) / scale;
  const lat = (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
  return { lat: clamp(lat, -85, 85), lon: clamp(lon, -180, 180) };
}

export class GeeTileMap {
  private container: HTMLElement;
  private basePane: HTMLDivElement;
  private overlayPane: HTMLDivElement;
  private markerPane: HTMLDivElement;
  private pinEl: HTMLDivElement;

  private centerLat: number;
  private centerLon: number;
  private zoom: number;
  private selectedLat: number;
  private selectedLon: number;
  private activeMarkerId: string | null;
  private baseTileUrl: string | null = null;
  private overlayTileUrl: string | null = null;
  private overlayOpacity = 0.82;
  private markers: GeeMarker[];
  private onPointSelect: (lat: number, lon: number, marker?: GeeMarker) => void;
  private onViewChange?: (lat: number, lon: number, zoom: number) => void;

  private dragging = false;
  private moved = false;
  private dragStartX = 0;
  private dragStartY = 0;
  private dragStartCenterPx = { x: 0, y: 0 };

  constructor(opts: GeeMapOptions) {
    this.container = opts.container;
    this.centerLat = opts.initialLat;
    this.centerLon = opts.initialLon;
    this.selectedLat = opts.initialLat;
    this.selectedLon = opts.initialLon;
    this.zoom = clamp(opts.initialZoom, MIN_ZOOM, MAX_ZOOM);
    this.markers = opts.markers;
    this.activeMarkerId = opts.markers[0]?.id ?? null;
    this.onPointSelect = opts.onPointSelect;
    this.onViewChange = opts.onViewChange;

    this.container.innerHTML = '';
    if (window.getComputedStyle(this.container).position === 'static') {
      this.container.style.position = 'relative';
    }
    this.container.style.width = '100%';
    this.container.style.height = '100%';
    this.container.style.overflow = 'hidden';
    this.container.style.userSelect = 'none';
    this.container.style.touchAction = 'none';

    this.basePane = document.createElement('div');
    this.overlayPane = document.createElement('div');
    this.markerPane = document.createElement('div');
    for (const pane of [this.basePane, this.overlayPane, this.markerPane]) {
      pane.style.position = 'absolute';
      pane.style.inset = '0';
      pane.style.pointerEvents = 'none';
      this.container.appendChild(pane);
    }
    this.markerPane.style.pointerEvents = 'auto';

    this.pinEl = document.createElement('div');
    this.pinEl.className = 'gee-selected-pin';
    this.pinEl.setAttribute('aria-hidden', 'true');
    this.markerPane.appendChild(this.pinEl);

    this.bindInteractions();
    this.render();
  }

  public setTileLayers(baseUrl: string | null, overlayUrl: string | null): void {
    this.baseTileUrl = isAllowedGeeTileUrl(baseUrl) ? baseUrl : null;
    this.overlayTileUrl = isAllowedGeeTileUrl(overlayUrl) ? overlayUrl : null;
    this.render();
  }

  public setOverlayOpacity(opacity: number): void {
    this.overlayOpacity = clamp(opacity, 0.15, 1.0);
    this.overlayPane.style.opacity = String(this.overlayOpacity);
  }

  public setActiveMarker(markerId: string | null): void {
    this.activeMarkerId = markerId;
    this.renderMarkers();
  }

  public flyTo(lat: number, lon: number, zoom?: number, markerId?: string | null): void {
    this.centerLat = lat;
    this.centerLon = lon;
    this.selectedLat = lat;
    this.selectedLon = lon;
    if (markerId !== undefined) this.activeMarkerId = markerId;
    if (typeof zoom === 'number') {
      this.zoom = clamp(Math.round(zoom), MIN_ZOOM, MAX_ZOOM);
    }
    this.render();
  }

  public setZoom(delta: number): void {
    this.zoom = clamp(this.zoom + delta, MIN_ZOOM, MAX_ZOOM);
    this.render();
  }

  public recenterOnSelection(): void {
    this.centerLat = this.selectedLat;
    this.centerLon = this.selectedLon;
    this.render();
  }

  public getZoom(): number {
    return this.zoom;
  }

  private bindInteractions(): void {
    this.container.addEventListener('pointerdown', (ev: PointerEvent) => {
      const target = ev.target as HTMLElement | null;
      if (target?.closest('[data-gee-marker]')) return;
      this.dragging = true;
      this.moved = false;
      this.dragStartX = ev.clientX;
      this.dragStartY = ev.clientY;
      this.dragStartCenterPx = latLonToWorldPx(this.centerLat, this.centerLon, this.zoom);
      this.container.setPointerCapture(ev.pointerId);
      this.container.style.cursor = 'grabbing';
    });

    this.container.addEventListener('pointermove', (ev: PointerEvent) => {
      if (!this.dragging) return;
      const dx = ev.clientX - this.dragStartX;
      const dy = ev.clientY - this.dragStartY;
      if (Math.abs(dx) > 4 || Math.abs(dy) > 4) {
        this.moved = true;
      }
      const next = worldPxToLatLon(
        this.dragStartCenterPx.x - dx,
        this.dragStartCenterPx.y - dy,
        this.zoom,
      );
      this.centerLat = next.lat;
      this.centerLon = next.lon;
      this.render();
    });

    const endDrag = (ev: PointerEvent) => {
      if (!this.dragging) return;
      this.dragging = false;
      this.container.style.cursor = 'grab';
      try {
        this.container.releasePointerCapture(ev.pointerId);
      } catch {
        // ignore if already released
      }
      if (!this.moved) {
        const rect = this.container.getBoundingClientRect();
        const clickX = ev.clientX - rect.left;
        const clickY = ev.clientY - rect.top;
        const centerPx = latLonToWorldPx(this.centerLat, this.centerLon, this.zoom);
        const worldX = centerPx.x - rect.width / 2 + clickX;
        const worldY = centerPx.y - rect.height / 2 + clickY;
        const coords = worldPxToLatLon(worldX, worldY, this.zoom);
        this.selectedLat = coords.lat;
        this.selectedLon = coords.lon;
        this.activeMarkerId = null;
        this.renderMarkers();
        this.onPointSelect(coords.lat, coords.lon);
      }
    };

    this.container.addEventListener('pointerup', endDrag);
    this.container.addEventListener('pointercancel', endDrag);

    this.container.addEventListener(
      'wheel',
      (ev: WheelEvent) => {
        ev.preventDefault();
        const step = ev.deltaY < 0 ? 1 : -1;
        this.setZoom(step);
      },
      { passive: false },
    );

    const ro = new ResizeObserver(() => this.render());
    ro.observe(this.container);
  }

  private renderTileLayer(pane: HTMLDivElement, templateUrl: string | null, opacity: number): void {
    pane.style.opacity = String(opacity);
    if (!isAllowedGeeTileUrl(templateUrl)) {
      pane.innerHTML = '';
      return;
    }

    const width = this.container.clientWidth;
    const height = this.container.clientHeight;
    if (width < 10 || height < 10) return;

    const centerPx = latLonToWorldPx(this.centerLat, this.centerLon, this.zoom);
    const leftPx = centerPx.x - width / 2;
    const topPx = centerPx.y - height / 2;

    const minTileX = Math.floor(leftPx / TILE_SIZE);
    const maxTileX = Math.floor((leftPx + width) / TILE_SIZE);
    const minTileY = Math.floor(topPx / TILE_SIZE);
    const maxTileY = Math.floor((topPx + height) / TILE_SIZE);
    const maxIndex = Math.pow(2, this.zoom);

    const needed = new Set<string>();
    const existing = new Map<string, HTMLImageElement>();
    pane.querySelectorAll<HTMLImageElement>('img[data-tile-key]').forEach((img) => {
      const k = img.dataset.tileKey;
      if (k) existing.set(k, img);
    });

    for (let tx = minTileX; tx <= maxTileX; tx++) {
      for (let ty = minTileY; ty <= maxTileY; ty++) {
        if (ty < 0 || ty >= maxIndex) continue;
        const wrappedX = ((tx % maxIndex) + maxIndex) % maxIndex;
        const src = templateUrl
          .replace('{z}', String(this.zoom))
          .replace('{x}', String(wrappedX))
          .replace('{y}', String(ty));
        if (!isAllowedGeeTileUrl(src)) continue;
        const key = `${this.zoom}/${tx}/${ty}:${templateUrl}`;
        needed.add(key);

        let img = existing.get(key);
        if (!img) {
          img = document.createElement('img');
          img.dataset.tileKey = key;
          img.alt = '';
          img.decoding = 'async';
          img.draggable = false;
          img.style.position = 'absolute';
          img.style.width = `${TILE_SIZE}px`;
          img.style.height = `${TILE_SIZE}px`;
          img.style.maxWidth = 'none';
          img.src = src;
          pane.appendChild(img);
        }
        img.style.transform = `translate3d(${Math.round(tx * TILE_SIZE - leftPx)}px, ${Math.round(ty * TILE_SIZE - topPx)}px, 0)`;
      }
    }

    existing.forEach((img, key) => {
      if (!needed.has(key)) img.remove();
    });
  }

  private renderMarkers(): void {
    const width = this.container.clientWidth;
    const height = this.container.clientHeight;
    if (width < 10 || height < 10) return;

    const centerPx = latLonToWorldPx(this.centerLat, this.centerLon, this.zoom);
    const leftPx = centerPx.x - width / 2;
    const topPx = centerPx.y - height / 2;

    const selPx = latLonToWorldPx(this.selectedLat, this.selectedLon, this.zoom);
    this.pinEl.style.transform = `translate3d(${Math.round(selPx.x - leftPx)}px, ${Math.round(selPx.y - topPx)}px, 0)`;

    this.markerPane.querySelectorAll('[data-gee-marker]').forEach((el) => el.remove());
    for (const m of this.markers) {
      const mp = latLonToWorldPx(m.lat, m.lon, this.zoom);
      const sx = mp.x - leftPx;
      const sy = mp.y - topPx;
      if (sx < -60 || sx > width + 60 || sy < -30 || sy > height + 30) continue;

      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = m.id === this.activeMarkerId ? 'gee-zone-marker is-active' : 'gee-zone-marker';
      btn.dataset.geeMarker = m.id;
      btn.textContent = m.label;
      btn.style.transform = `translate3d(${Math.round(sx)}px, ${Math.round(sy)}px, 0)`;
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        this.flyTo(m.lat, m.lon, Math.max(this.zoom, 8), m.id);
        this.onPointSelect(m.lat, m.lon, m);
      });
      this.markerPane.appendChild(btn);
    }
  }

  public render(): void {
    this.renderTileLayer(this.basePane, this.baseTileUrl, 1.0);
    this.renderTileLayer(this.overlayPane, this.overlayTileUrl, this.overlayOpacity);
    this.renderMarkers();
    this.onViewChange?.(this.selectedLat, this.selectedLon, this.zoom);
  }
}
