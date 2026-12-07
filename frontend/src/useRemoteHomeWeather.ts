import {useEffect, useState} from 'react';
import type {HomeWeatherMode} from './homeWeather';

let lastMode: HomeWeatherMode | null = null;
const WEATHER_CONFIG_URL = 'https://raw.githubusercontent.com/younis93/intersos-protection-analytics/main/home-weather.json';

export function useRemoteHomeWeather(enabled: boolean) {
  const [mode, setMode] = useState(lastMode);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let pending = false;
    async function refresh() {
      if (document.hidden || pending) return;
      pending = true;
      try {
        const separator = WEATHER_CONFIG_URL.includes('?') ? '&' : '?';
        const response = await fetch(`${WEATHER_CONFIG_URL}${separator}_=${Date.now()}`, {cache: 'no-store', signal: controller.signal});
        if (!response.ok) return;
        const value = (await response.json())?.mode;
        if (controller.signal.aborted || (value !== 'off' && value !== 'rain' && value !== 'snow')) return;
        lastMode = value === 'off' ? null : value;
        setMode(lastMode);
      } catch {
        // A network or validation failure leaves the last successful selection in place.
      } finally {
        pending = false;
      }
    }
    void refresh();
    const interval = window.setInterval(refresh, 60_000);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      controller.abort();
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [enabled]);
  return mode;
}
