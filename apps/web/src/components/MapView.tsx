import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { useEffect, useRef } from "react";
import { KINDS } from "../kinds";
import type { Coordinate, ItineraryDay } from "../types";

interface Props {
  days: ItineraryDay[];
  activeDay: number;
  selectedStopId: string | null;
  onSelect: (stopId: string) => void;
}

const toLatLng = (c: Coordinate): L.LatLngTuple => [c.latitude, c.longitude];

export function MapView({ days, activeDay, selectedStopId, onSelect }: Props) {
  const container = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const layer = useRef<L.LayerGroup | null>(null);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;

  useEffect(() => {
    if (!container.current) return;
    const instance = L.map(container.current, { zoomControl: false }).setView([25.32, 83.01], 12);
    L.control.zoom({ position: "bottomright" }).addTo(instance);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "© OpenStreetMap contributors",
      maxZoom: 19,
      className: "dark-tiles",
    }).addTo(instance);
    layer.current = L.layerGroup().addTo(instance);
    map.current = instance;
    const observer = new ResizeObserver(() => instance.invalidateSize());
    observer.observe(container.current);
    return () => {
      observer.disconnect();
      instance.remove();
      map.current = null;
      layer.current = null;
    };
  }, []);

  useEffect(() => {
    const group = layer.current;
    const instance = map.current;
    if (!group || !instance) return;
    group.clearLayers();

    for (const day of days) {
      const active = activeDay === 0 || day.day_number === activeDay;
      for (const leg of day.legs) {
        L.polyline(leg.geometry.map(toLatLng), {
          color: active ? "#ffb347" : "#64748b",
          weight: active ? 4 : 2,
          opacity: active ? 0.9 : 0.35,
          dashArray: active ? undefined : "4 8",
        }).addTo(group);
      }
      day.stops.forEach((stop, index) => {
        const selected = stop.id === selectedStopId;
        const color = KINDS[stop.kind].color;
        const icon = L.divIcon({
          className: "",
          iconSize: [32, 32],
          iconAnchor: [16, 16],
          html: `<div class="pin ${active ? "" : "dim"} ${selected ? "sel" : ""}" style="--pin:${color}">${index + 1}</div>`,
        });
        L.marker(toLatLng(stop.coordinate), {
          icon,
          title: stop.name,
          zIndexOffset: selected ? 1000 : active ? 100 : 0,
        })
          .on("click", () => onSelectRef.current(stop.id))
          .addTo(group);
      });
    }
  }, [days, activeDay, selectedStopId]);

  useEffect(() => {
    const instance = map.current;
    if (!instance) return;
    const bounds = L.latLngBounds(
      days
        .filter((d) => activeDay === 0 || d.day_number === activeDay)
        .flatMap((d) => d.stops.map((s) => toLatLng(s.coordinate))),
    );
    if (bounds.isValid()) {
      instance.flyToBounds(bounds, { padding: [60, 60], maxZoom: 15, duration: 0.8 });
    }
  }, [days, activeDay]);

  return <div ref={container} className="map" role="region" aria-label="Trip map" />;
}
