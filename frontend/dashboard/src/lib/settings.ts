/** Operator preferences, kept in this browser (localStorage). */
import { useSyncExternalStore } from "react";

import type { Currency } from "@/lib/types";

export interface Settings {
  liveUpdates: boolean;
  defaultCurrency: Currency;
  /** Fallback polling for business data when the live feed is off, in seconds. */
  refreshSeconds: number;
}

export const DEFAULT_SETTINGS: Settings = {
  liveUpdates: true,
  defaultCurrency: "KRW",
  refreshSeconds: 30,
};

const STORAGE_KEY = "dftps.settings.v1";
const listeners = new Set<() => void>();

function load(): Settings {
  try {
    const raw = globalThis.localStorage?.getItem(STORAGE_KEY);
    return raw ? { ...DEFAULT_SETTINGS, ...(JSON.parse(raw) as Partial<Settings>) } : DEFAULT_SETTINGS;
  } catch {
    return DEFAULT_SETTINGS;
  }
}

let current = load();

export function getSettings(): Settings {
  return current;
}

export function updateSettings(patch: Partial<Settings>): void {
  current = { ...current, ...patch };
  try {
    globalThis.localStorage?.setItem(STORAGE_KEY, JSON.stringify(current));
  } catch {
    // Private mode or storage full: keep the preference for this session only.
  }
  for (const listener of listeners) listener();
}

export function resetSettings(): void {
  updateSettings(DEFAULT_SETTINGS);
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useSettings(): Settings {
  return useSyncExternalStore(subscribe, getSettings, getSettings);
}
