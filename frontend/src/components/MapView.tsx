import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { CircleMarker, MapContainer, Marker, TileLayer, Tooltip, useMap } from 'react-leaflet';
import type { LatLng, Site } from '../api/types';

export type MapSite = Site & { lat: number; lng: number; n: number };

/** Without a position or a place to show: the middle of Indiana, zoomed out to the whole state. */
const INDIANA: LatLng = { lat: 39.9, lng: -86.28 };

function Fit({ you, sites, selected }: { you?: LatLng; sites: MapSite[]; selected?: string }) {
  const map = useMap();
  const key = sites.map((s) => s.id).join();
  useEffect(() => {
    const points = [...(you ? [you] : []), ...sites];
    if (points.length > 1) map.fitBounds(L.latLngBounds(points.map((p) => [p.lat, p.lng])), { padding: [24, 24], maxZoom: 15 });
    else if (points.length) map.setView(points[0], 14);
    else map.setView(INDIANA, 7);
  }, [map, key, you?.lat, you?.lng]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const s = sites.find((x) => x.id === selected);
    if (s) map.panTo([s.lat, s.lng]);
  }, [map, selected]); // eslint-disable-line react-hooks/exhaustive-deps
  return null;
}

function icon(site: MapSite, selected: boolean) {
  const size = selected ? 38 : 30;
  const cls = `fa-marker${selected ? ' is-selected' : ''}${site.fit === 'in_plan' ? ' is-plan' : ''}`;
  return L.divIcon({ html: `<span class="${cls}">${site.n}</span>`, className: 'fa-icon', iconSize: [size, size], iconAnchor: [size / 2, size / 2] });
}

/** `you`: where the person starts (the chat's starting point, or the phone's position); no dot when it isn't known. */
export function MapView({ you, sites, selected, onSelect }: { you?: LatLng; sites: MapSite[]; selected?: string; onSelect: (id: string) => void }) {
  const { t } = useTranslation();
  return (
    <div role="region" aria-label={t('map.mapLabel')} className="relative isolate z-0 h-[210px] overflow-hidden rounded-card border border-border">
      <MapContainer center={you ?? sites[0] ?? INDIANA} zoom={you || sites.length ? 14 : 7} scrollWheelZoom={false} className="h-full w-full">
        <TileLayer url="https://tile.openstreetmap.org/{z}/{x}/{y}.png" attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>' />
        {you && (
          <CircleMarker center={you} radius={8} pathOptions={{ color: '#fff', weight: 3, fillColor: '#1F6FEB', fillOpacity: 1 }}>
            <Tooltip>{t('map.you')}</Tooltip>
          </CircleMarker>
        )}
        {sites.map((s) => (
          <Marker key={s.id} position={[s.lat, s.lng]} icon={icon(s, s.id === selected)} title={`${s.n}. ${s.name}`} alt={`${s.n}. ${s.name}`}
            zIndexOffset={s.id === selected ? 1000 : 0} eventHandlers={{ click: () => onSelect(s.id) }} />
        ))}
        <Fit you={you} sites={sites} selected={selected} />
      </MapContainer>
    </div>
  );
}
