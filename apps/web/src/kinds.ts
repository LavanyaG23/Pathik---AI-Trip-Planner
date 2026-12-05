import {
  BedDouble,
  Camera,
  Flag,
  Landmark,
  type LucideIcon,
  MapPin,
  ShoppingBag,
  Sparkles,
  Train,
  Utensils,
} from "lucide-react";
import type { StopType } from "./types";

export interface KindMeta {
  label: string;
  color: string;
  Icon: LucideIcon;
}

export const KINDS: Record<StopType, KindMeta> = {
  origin: { label: "Start", color: "#7dd3fc", Icon: Flag },
  destination: { label: "Destination", color: "#7dd3fc", Icon: MapPin },
  sight: { label: "Sights", color: "#a78bfa", Icon: Camera },
  temple: { label: "Temples", color: "#ffb347", Icon: Landmark },
  event: { label: "Events", color: "#ff5e7e", Icon: Sparkles },
  shopping: { label: "Shopping", color: "#5eead4", Icon: ShoppingBag },
  food: { label: "Food", color: "#fb923c", Icon: Utensils },
  stay: { label: "Stay", color: "#93c5fd", Icon: BedDouble },
  transit: { label: "Transit", color: "#94a3b8", Icon: Train },
};

export const INTEREST_OPTIONS: StopType[] = ["temple", "sight", "food", "event", "shopping"];

export function formatDuration(minutes: number): string {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h === 0) return `${m} min`;
  return m === 0 ? `${h} h` : `${h} h ${m} min`;
}

export function formatInr(value: number): string {
  return `₹${Math.round(value).toLocaleString("en-IN")}`;
}
